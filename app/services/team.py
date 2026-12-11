"""Store teams: add people who already have an account, invite everyone else by email.

Invite links carry a random token; only its SHA-256 is stored, so a database leak can't be
turned into working links. Accepting always requires proving the invited email: either by
signing in to the account that owns it, or by creating that account from the link itself.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.tenancy import bypass_rls
from app.models import Invitation, InviteStatus, Membership, Role, Tenant, User
from app.services import email as mail

RESEND_COOLDOWN = timedelta(seconds=60)
ROLE_LABEL = {Role.owner: "owner", Role.manager: "manager", Role.staff: "staff"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invite_url(token: str) -> str:
    return f"{get_settings().dashboard_url.rstrip('/')}/invite/{token}"


def dashboard_url(path: str = "/") -> str:
    return f"{get_settings().dashboard_url.rstrip('/')}{path}"


def display_status(inv: Invitation) -> str:
    if inv.status == InviteStatus.pending and inv.expires_at <= now():
        return "expired"
    return inv.status.value


def _new_token(inv: Invitation) -> str:
    token = secrets.token_urlsafe(32)
    inv.token_hash = hash_token(token)
    inv.expires_at = now() + timedelta(days=get_settings().invite_days)
    return token


async def _send_invite(inv: Invitation, token: str, store: Tenant, inviter: User) -> tuple[bool, str | None]:
    subject, h, t = mail.invitation(store.name, inviter.full_name, ROLE_LABEL[inv.role], invite_url(token), get_settings().invite_days)
    ok, err = await mail.send(inv.email, subject, h, t)
    inv.last_sent_at = now()
    inv.send_count += 1
    inv.email_error = None if ok else (err or "Email failed")[:300]
    return ok, err


async def create_invitation(db: AsyncSession, store: Tenant, inviter: User, email: str, role: Role) -> tuple[Invitation, str, bool]:
    """Open a new invite (or reopen an expired one) and email it. Returns (invite, token, email_sent)."""
    existing = (await db.execute(
        select(Invitation).where(Invitation.email == email, Invitation.status == InviteStatus.pending)
    )).scalar_one_or_none()
    if existing and existing.expires_at > now():
        raise HTTPException(409, f"{email} already has an invitation waiting. Resend it from the list below.")
    inv = existing or Invitation(email=email, status=InviteStatus.pending, send_count=0)
    inv.role, inv.invited_by = role, inviter.id
    token = _new_token(inv)
    if existing is None:
        db.add(inv)
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError:  # two owners inviting the same person at the same moment
        raise HTTPException(409, f"{email} already has an invitation waiting.")
    ok, _ = await _send_invite(inv, token, store, inviter)
    await db.flush()
    return inv, token, ok


async def resend_invitation(db: AsyncSession, store: Tenant, inviter: User, inv: Invitation) -> tuple[str, bool]:
    if inv.status in (InviteStatus.accepted, InviteStatus.revoked):
        raise HTTPException(422, "This invitation is closed. Invite them again instead.")
    if inv.status == InviteStatus.pending and inv.last_sent_at and now() - inv.last_sent_at < RESEND_COOLDOWN:
        raise HTTPException(429, "Just sent. Give it a minute before sending again.")
    if inv.status == InviteStatus.declined:
        open_one = (await db.execute(select(Invitation.id).where(
            Invitation.email == inv.email, Invitation.status == InviteStatus.pending, Invitation.id != inv.id))).first()
        if open_one:
            raise HTTPException(409, "There's already an open invitation for this email.")
        inv.status, inv.responded_at = InviteStatus.pending, None
    inv.invited_by = inviter.id
    token = _new_token(inv)  # the old link stops working
    ok, _ = await _send_invite(inv, token, store, inviter)
    await db.flush()
    return token, ok


async def notify_added(store: Tenant, inviter: User, user: User, role: Role) -> bool:
    subject, h, t = mail.added_to_team(store.name, inviter.full_name, ROLE_LABEL[role], dashboard_url("/"))
    ok, _ = await mail.send(user.email, subject, h, t)
    return ok


# ---------------------------------------------------------------- accepting (no store context)
async def find_by_token(db: AsyncSession, token: str) -> tuple[Invitation, Tenant]:
    async with bypass_rls(db):
        row = (await db.execute(
            select(Invitation, Tenant).join(Tenant, Tenant.id == Invitation.tenant_id)
            .where(Invitation.token_hash == hash_token(token))
        )).first()
    if not row:
        raise HTTPException(404, "This invitation link isn't valid. It may have been replaced by a newer one.")
    return row[0], row[1]


def ensure_open(inv: Invitation) -> None:
    st = display_status(inv)
    if st == "expired":
        raise HTTPException(410, "This invitation has expired. Ask the store owner to send a new one.")
    if st == "revoked":
        raise HTTPException(410, "This invitation was cancelled by the store.")
    if st == "declined":
        raise HTTPException(410, "This invitation was declined.")
    if st == "accepted":
        raise HTTPException(409, "This invitation has already been accepted.")


async def accept(db: AsyncSession, inv: Invitation, store: Tenant, user: User) -> None:
    """Join the store. Only the account that owns the invited email may accept."""
    ensure_open(inv)
    if user.email.lower() != inv.email:
        raise HTTPException(403, f"This invitation was sent to {inv.email}. Sign in with that email to accept it.")
    async with bypass_rls(db):
        has = (await db.execute(select(Membership.id).where(
            Membership.tenant_id == inv.tenant_id, Membership.user_id == user.id))).first()
        if not has:
            db.add(Membership(tenant_id=inv.tenant_id, user_id=user.id, role=inv.role))
        inv.status, inv.accepted_by, inv.responded_at = InviteStatus.accepted, user.id, now()
        await db.flush()
        inviter = await db.get(User, inv.invited_by) if inv.invited_by else None
    if inviter:
        subject, h, t = mail.invite_accepted(store.name, user.full_name, ROLE_LABEL[inv.role], dashboard_url(f"/store/{store.id}/team"))
        await mail.send(inviter.email, subject, h, t)


async def decline(db: AsyncSession, inv: Invitation) -> None:
    ensure_open(inv)
    async with bypass_rls(db):
        inv.status, inv.responded_at = InviteStatus.declined, now()
        await db.flush()


async def open_invites_for(db: AsyncSession, email: str) -> list[tuple[Invitation, Tenant, str | None]]:
    """Open invites addressed to this email, for people who signed up without using the link."""
    async with bypass_rls(db):
        rows = (await db.execute(
            select(Invitation, Tenant, User.full_name)
            .join(Tenant, Tenant.id == Invitation.tenant_id)
            .outerjoin(User, User.id == Invitation.invited_by)
            .where(Invitation.email == email.lower(), Invitation.status == InviteStatus.pending, Invitation.expires_at > now())
            .order_by(Invitation.created_at.desc())
        )).all()
    return [(i, t, n) for i, t, n in rows]


async def invite_by_id(db: AsyncSession, invite_id: UUID) -> tuple[Invitation, Tenant]:
    async with bypass_rls(db):
        row = (await db.execute(
            select(Invitation, Tenant).join(Tenant, Tenant.id == Invitation.tenant_id).where(Invitation.id == invite_id)
        )).first()
    if not row:
        raise HTTPException(404, "Invitation not found")
    return row[0], row[1]


async def close_open_invite(db: AsyncSession, email: str, user: User) -> None:
    """Someone with an open invite was added directly: the invite is fulfilled."""
    inv = (await db.execute(select(Invitation).where(
        Invitation.email == email, Invitation.status == InviteStatus.pending))).scalar_one_or_none()
    if inv:
        inv.status, inv.accepted_by, inv.responded_at = InviteStatus.accepted, user.id, now()
