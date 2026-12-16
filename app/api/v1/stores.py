from datetime import datetime, timedelta, timezone
import hmac
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, current_user, platform_admin, require_roles, store_context
from app.core.database import get_db
from app.core.config import get_settings
from app.core.security import encrypt_payment_secret, hash_password
from app.core.tenancy import bypass_rls, set_tenant
from app.models import Invitation, InviteStatus, Membership, Plan, Role, StoreStatus, Tenant, User
from app.schemas import (
    AddMemberOut, AdminUserPatch, DesignOverrides, PlanIn, PlanPatch, PlatformSettingsIn, StorePlanIn, InvitationOut, StoreDeleteIn, MemberInvite, MemberOut, MemberRoleIn, MyStoreOut, StoreCreate, StoreOut, StoreSettings, PaymentSettingsOut, DiscordChannelsOut, DiscordWebhookIn, DiscordReportScheduleIn, DiscordChannel,
)
from app.services import media
from app.services import redis_cache
from app.services import plans
from app.services import platform
from app.services import platform_stats
from app.services import team as team_svc
from app.services import billing_reminders
from app.services import discord as discord_svc
from app.services import discord_reports
from app.services import tenants as svc

router = APIRouter(tags=["stores"])
internal = APIRouter(prefix="/internal", tags=["internal"])
OWNER = require_roles(Role.owner)
NEPAL_TIME = timezone(timedelta(hours=5, minutes=45))


@internal.get("/billing-reminders")
async def run_billing_reminders(authorization: str | None = Header(default=None), db: AsyncSession = Depends(get_db)):
    """Daily scheduler entry point. Requires Authorization: Bearer <CRON_SECRET>."""
    secret = get_settings().cron_secret
    if not secret:
        raise HTTPException(503, "Scheduled billing reminders are not configured")
    if not authorization or not hmac.compare_digest(authorization, f"Bearer {secret}"):
        raise HTTPException(401, "Invalid scheduler credentials")
    reminders = await billing_reminders.send_due(db)
    reports = await discord_reports.send_due(db)
    return {"billing_reminders": reminders, "discord_reports": reports}


@router.post("/stores", response_model=StoreOut, status_code=201)
async def create_store(body: StoreCreate, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await svc.create_store(db, user.id, body.name, body.slug)


@router.get("/stores/slug-available")
async def slug_available(slug: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Live check for the create-store form; the same rules create_store enforces."""
    ok, reason, suggestion = await svc.slug_status(db, slug)
    return {"slug": slug.lower(), "available": ok, "reason": reason, "suggestion": suggestion}


@router.get("/stores/mine", response_model=list[MyStoreOut])
async def my_stores(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    async with bypass_rls(db):
        rows = (
            await db.execute(
                select(Tenant, Membership.role)
                .join(Membership, Membership.tenant_id == Tenant.id)
                .where(Membership.user_id == user.id)
                .order_by(Tenant.created_at)
            )
        ).all()
    return [MyStoreOut(**StoreOut.model_validate(t).model_dump(), role=r) for t, r in rows]


@router.get("/store/plan")
async def store_plan(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """The store's plan, what it includes and how much of each limit is used."""
    return await plans.summary(db, ctx.tenant)


@router.get("/store/plans")
async def store_plans(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """Plans a seller can compare on the billing page: the ones the superadmin made available."""
    rows = (await db.execute(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort, Plan.price_monthly))).scalars().all()
    return {"catalogue": plans.catalogue(), "plans": [
        {k: v for k, v in _plan_out(p).items() if k not in ("stores", "is_active", "sort")} for p in rows]}


@router.get("/store", response_model=StoreOut)
async def get_store(ctx: StoreContext = Depends(store_context)):
    return ctx.tenant


@router.get("/store/payment-settings", response_model=PaymentSettingsOut)
async def payment_settings(ctx: StoreContext = Depends(store_context)):
    """Return setup status only; never return the tenant's secret credential."""
    return PaymentSettingsOut(khalti_enabled=ctx.tenant.khalti_enabled,
        payment_mode=ctx.tenant.payment_mode,
        khalti_public_key=ctx.tenant.khalti_public_key,
        has_khalti_secret=bool(ctx.tenant.khalti_secret_encrypted))


@router.get("/store/discord-settings", response_model=DiscordChannelsOut)
async def discord_settings(ctx: StoreContext = Depends(store_context)):
    channels = ctx.tenant.discord_channels or {}
    report_config = channels.get("reports") or {}
    return DiscordChannelsOut(
        channels={channel: bool(discord_svc.encrypted_webhook(ctx.tenant, channel)) for channel in discord_svc.CHANNELS},
        daily_reports=bool(report_config.get("daily", True)),
        weekly_reports=bool(report_config.get("weekly", False)),
    )


@router.put("/store/discord/channels/{channel}")
async def save_discord_channel(channel: DiscordChannel, body: DiscordWebhookIn, ctx: StoreContext = Depends(OWNER)):
    if not isinstance(body.webhook_url, str):
        raise HTTPException(422, "Enter a valid HTTPS Discord webhook URL")
    webhook_url = body.webhook_url.strip()
    if len(webhook_url) > 500 or not discord_svc.valid_webhook_url(webhook_url):
        raise HTTPException(422, "Enter a valid HTTPS Discord webhook URL")
    try:
        encrypted = encrypt_payment_secret(webhook_url)
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    channels = dict(ctx.tenant.discord_channels or {})
    channels[channel] = {"webhook_encrypted": encrypted}
    if channel == "reports":
        previous = dict((ctx.tenant.discord_channels or {}).get("reports") or {})
        today = datetime.now(timezone.utc).astimezone(NEPAL_TIME).date().isoformat()
        channels[channel].update(daily=body.daily_reports, weekly=body.weekly_reports)
        daily_from = previous.get("daily_from")
        weekly_from = previous.get("weekly_from")
        if body.daily_reports and (not previous.get("daily", True) or not daily_from):
            daily_from = today
        if body.weekly_reports and (not previous.get("weekly", False) or not weekly_from):
            weekly_from = today
        channels[channel]["daily_from"] = daily_from
        channels[channel]["weekly_from"] = weekly_from
    ctx.tenant.discord_channels = channels
    return {"configured": True}


@router.patch("/store/discord/reports/schedule")
async def save_discord_report_schedule(body: DiscordReportScheduleIn, ctx: StoreContext = Depends(OWNER)):
    channels = dict(ctx.tenant.discord_channels or {})
    report_config = dict(channels.get("reports") or {})
    if not report_config.get("webhook_encrypted"):
        raise HTTPException(409, "Connect a Reports webhook before choosing a schedule")
    today = datetime.now(timezone.utc).astimezone(NEPAL_TIME).date().isoformat()
    if body.daily and (not report_config.get("daily", True) or not report_config.get("daily_from")):
        report_config["daily_from"] = today
    if body.weekly and (not report_config.get("weekly", False) or not report_config.get("weekly_from")):
        report_config["weekly_from"] = today
    report_config.update(daily=body.daily, weekly=body.weekly)
    channels["reports"] = report_config
    ctx.tenant.discord_channels = channels
    return {"daily": body.daily, "weekly": body.weekly}


@router.post("/store/discord/channels/{channel}/test")
async def test_discord_channel(channel: DiscordChannel, ctx: StoreContext = Depends(OWNER)):
    webhook_url = discord_svc.encrypted_webhook(ctx.tenant, channel)
    if not webhook_url:
        raise HTTPException(404, "Connect a Discord webhook for this channel first")
    if not await discord_svc.send_test(webhook_url, ctx.tenant.name, channel):
        raise HTTPException(502, "Discord did not accept the test message. Check the webhook URL and try again.")
    return {"sent": True}


@router.delete("/store/discord/channels/{channel}")
async def remove_discord_channel(channel: DiscordChannel, ctx: StoreContext = Depends(OWNER)):
    channels = dict(ctx.tenant.discord_channels or {})
    channels.pop(channel, None)
    ctx.tenant.discord_channels = channels
    return {"configured": False}


@router.patch("/store/settings", response_model=StoreOut)
async def update_settings(body: StoreSettings, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    data = body.model_dump(exclude_unset=True)
    if "khalti_secret_key" in data:
        secret = data.pop("khalti_secret_key")
        if secret:
            try:
                ctx.tenant.khalti_secret_encrypted = encrypt_payment_secret(secret.strip())
            except ValueError as exc:
                raise HTTPException(503, str(exc)) from exc
        elif body.khalti_enabled:
            raise HTTPException(422, "Enter the Khalti secret key to enable online payments")
    if body.khalti_enabled is True and not (data.get("khalti_public_key") or ctx.tenant.khalti_public_key):
        raise HTTPException(422, "Enter a Khalti public key before enabling online payments")
    if body.khalti_enabled is True and not (body.khalti_secret_key or ctx.tenant.khalti_secret_encrypted):
        raise HTTPException(422, "Enter both Khalti keys before enabling online payments")
    if body.khalti_enabled is False:
        data["khalti_enabled"] = False
    if body.khalti_public_key is not None:
        data["khalti_public_key"] = body.khalti_public_key.strip() or None
    if body.payment_mode in ("khalti", "both"):
        configured = body.khalti_enabled is True or (ctx.tenant.khalti_enabled and body.khalti_enabled is not False)
        has_secret = bool(body.khalti_secret_key or ctx.tenant.khalti_secret_encrypted)
        has_public = bool((data.get("khalti_public_key") if "khalti_public_key" in data else ctx.tenant.khalti_public_key))
        if not configured or not has_secret or not has_public:
            raise HTTPException(422, "Connect Khalti with both keys before offering it at checkout")
    # premium settings: only checked when they actually change
    if data.get("free_shipping_over") is not None and data["free_shipping_over"] != ctx.tenant.free_shipping_over:
        await plans.ensure_feature(db, ctx.tenant, "free_shipping")
    if body.theme is not None:
        new, plain = body.theme.design.model_dump(), DesignOverrides().model_dump()
        saved = DesignOverrides.model_validate((ctx.tenant.theme or {}).get("design") or {}).model_dump()
        # keeping the saved design, or going back to the template's own, is always allowed
        if new not in (plain, saved):
            await plans.ensure_feature(db, ctx.tenant, "custom_design")
    if body.theme is not None:
        data["theme"] = body.theme.model_dump()  # save the whole theme, defaults included
    if data.get("logo_url"):
        media.check_own_media(ctx.tenant.id, [data["logo_url"]])
    if data.get("theme") and data["theme"].get("banner_url"):
        media.check_own_media(ctx.tenant.id, [data["theme"]["banner_url"]])
    for k, v in data.items():
        setattr(ctx.tenant, k, v)
    redis_cache.defer_invalidation(db, ctx.tenant.id, "site")
    return ctx.tenant


@router.delete("/store", status_code=204)
async def delete_store(body: StoreDeleteIn, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    """Permanently deletes the store with its products, orders, customers, team and invitations."""
    if body.confirm.strip().lower() != ctx.tenant.slug:
        raise HTTPException(422, f"Type {ctx.tenant.slug} to confirm")
    tenant_id = ctx.tenant.id
    redis_cache.defer_invalidation(db, tenant_id, "site")
    redis_cache.defer_invalidation(db, tenant_id, "catalog")
    async with bypass_rls(db):
        await db.execute(delete(Tenant).where(Tenant.id == tenant_id))  # child rows go with it (ON DELETE CASCADE)
    await db.commit()
    await media.delete_store_media(tenant_id)


# team
ROLE_ORDER = {Role.owner: 0, Role.manager: 1, Role.staff: 2}


def _out(m: Membership, u: User) -> MemberOut:
    return MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=m.role, joined_at=m.created_at)


async def _member(db: AsyncSession, user_id: UUID) -> tuple[Membership, User]:
    row = (await db.execute(select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.user_id == user_id))).first()
    if not row:
        raise HTTPException(404, "That person isn't on this team")
    return row[0], row[1]


@router.get("/store/members", response_model=list[MemberOut])
async def list_members(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """Everyone on the team can see who else is on it; only the owner can change it."""
    rows = (await db.execute(select(Membership, User).join(User, User.id == Membership.user_id))).all()
    rows.sort(key=lambda r: (ROLE_ORDER[r[0].role], r[0].created_at))
    return [_out(m, u) for m, u in rows]


@router.post("/store/members", response_model=AddMemberOut, status_code=201)
async def add_member(body: MemberInvite, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    """Has a Kinyo account: added straight away (and told by email). No account: invited by email."""
    if body.role == Role.owner:
        raise HTTPException(422, "A store has one owner. Add them as a manager, then transfer ownership.")
    await plans.ensure_room(db, ctx.tenant, "staff")
    email = body.email.lower()
    async with bypass_rls(db):  # users are platform-wide; memberships below stay tenant-scoped
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user:
        if (await db.execute(select(Membership.id).where(Membership.user_id == user.id))).first():
            raise HTTPException(409, f"{user.full_name} is already on this team")
        m = Membership(tenant_id=ctx.tenant.id, user_id=user.id, role=body.role)
        db.add(m)
        await team_svc.close_open_invite(db, email, user)
        await db.flush()
        await db.refresh(m)
        sent = await team_svc.notify_added(ctx.tenant, ctx.user, user, body.role)
        return AddMemberOut(kind="added", member=_out(m, user), email_sent=sent)
    inv, token, sent = await team_svc.create_invitation(db, ctx.tenant, ctx.user, email, body.role)
    return AddMemberOut(kind="invited", invitation=_inv_out(inv, ctx.user.full_name, token), email_sent=sent)


def _inv_out(inv: Invitation, inviter: str | None, token: str | None = None) -> InvitationOut:
    return InvitationOut(
        id=inv.id, email=inv.email, role=inv.role, status=team_svc.display_status(inv), created_at=inv.created_at,
        expires_at=inv.expires_at, last_sent_at=inv.last_sent_at, send_count=inv.send_count, email_error=inv.email_error,
        invited_by_name=inviter, link=team_svc.invite_url(token) if token else None,
    )


@router.get("/store/invitations", response_model=list[InvitationOut])
async def list_invitations(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """Open and expired invites, plus ones declined in the last 30 days."""
    recent = team_svc.now() - timedelta(days=30)
    rows = (await db.execute(
        select(Invitation)
        .where(or_(Invitation.status == InviteStatus.pending,
                   and_(Invitation.status == InviteStatus.declined, Invitation.responded_at > recent)))
        .order_by(Invitation.created_at.desc())
    )).scalars().all()
    ids = {i.invited_by for i in rows if i.invited_by}
    async with bypass_rls(db):
        names = dict((await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all()) if ids else {}
    return [_inv_out(i, names.get(i.invited_by)) for i in rows]


async def _invitation(db: AsyncSession, invite_id: UUID) -> Invitation:
    inv = (await db.execute(select(Invitation).where(Invitation.id == invite_id))).scalar_one_or_none()
    if not inv:
        raise HTTPException(404, "Invitation not found")
    return inv


@router.post("/store/invitations/{invite_id}/resend", response_model=InvitationOut)
async def resend_invitation(invite_id: UUID, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    inv = await _invitation(db, invite_id)
    token, _ = await team_svc.resend_invitation(db, ctx.tenant, ctx.user, inv)
    return _inv_out(inv, ctx.user.full_name, token)


@router.delete("/store/invitations/{invite_id}", status_code=204)
async def revoke_invitation(invite_id: UUID, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    inv = await _invitation(db, invite_id)
    if inv.status == InviteStatus.accepted:
        raise HTTPException(422, "Already accepted. Remove them from the team instead.")
    inv.status, inv.responded_at = InviteStatus.revoked, team_svc.now()
    await db.flush()


@router.patch("/store/members/{user_id}", response_model=MemberOut)
async def change_role(user_id: UUID, body: MemberRoleIn, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    if body.role == Role.owner:
        raise HTTPException(422, "Use transfer ownership to make someone the owner")
    m, u = await _member(db, user_id)
    if m.role == Role.owner:
        raise HTTPException(422, "Transfer ownership to someone else before changing your own role")
    m.role = body.role
    await db.flush()
    return _out(m, u)


@router.post("/store/members/{user_id}/transfer-ownership", response_model=list[MemberOut])
async def transfer_ownership(user_id: UUID, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    """The chosen member becomes the owner; the current owner stays on as a manager."""
    if user_id == ctx.user.id:
        raise HTTPException(422, "You already own this store")
    target, _ = await _member(db, user_id)
    me, _ = await _member(db, ctx.user.id)
    target.role, me.role = Role.owner, Role.manager
    await db.flush()
    return await list_members(ctx, db)


@router.delete("/store/members/{user_id}", status_code=204)
async def remove_member(user_id: UUID, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """The owner can remove anyone else; any other member can remove themselves (leave)."""
    leaving = user_id == ctx.user.id
    if not leaving and ctx.role != Role.owner:
        raise HTTPException(403, "Only the owner can remove people")
    m, _ = await _member(db, user_id)
    if m.role == Role.owner:
        raise HTTPException(422, "The owner can't leave. Transfer ownership first.")
    await db.delete(m)
    await db.flush()


# platform administration
admin = APIRouter(prefix="/admin", tags=["admin"])


@admin.get("/overview")
async def admin_overview(days: int = 30, _: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    """Sales, stores and sellers across the whole platform."""
    if days not in (7, 30, 90, 365):
        raise HTTPException(422, "days must be 7, 30, 90 or 365")
    async with bypass_rls(db):
        return await platform_stats.build(db, days)


@admin.get("/stores/table")
async def admin_store_table(_: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    """Every store with its owner, size and sales, for the admin stores table."""
    async with bypass_rls(db):
        return await platform_stats.store_table(db)


@admin.get("/stores/{store_id}/detail")
async def admin_store_detail(store_id: UUID, days: int = 30, _: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    """One store's stats, team and recent orders, read-only."""
    if days not in (7, 30, 90, 365):
        raise HTTPException(422, "days must be 7, 30, 90 or 365")
    t = await db.get(Tenant, store_id)
    if not t:
        raise HTTPException(404, "Store not found")
    await set_tenant(db, t.id)  # scope every query below to this one store
    return await platform_stats.store_detail(db, t, days) | {"plan": await plans.summary(db, t)}


@admin.get("/stores", response_model=list[StoreOut])
async def admin_list(
    status: StoreStatus | None = None, _: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)
):
    q = select(Tenant).order_by(Tenant.created_at.desc())
    if status:
        q = q.where(Tenant.status == status)
    return (await db.execute(q)).scalars().all()


async def _set_status(db: AsyncSession, store_id: UUID, new: StoreStatus, actor: User, action: str) -> Tenant:
    t = await db.get(Tenant, store_id)
    if not t:
        raise HTTPException(404, "Store not found")
    if t.status != new:
        await platform.log(db, actor, f"store.{action}", "store", t.id, t.name, before=t.status.value)
    t.status = new
    return t


@admin.post("/stores/{store_id}/approve", response_model=StoreOut)
async def approve(store_id: UUID, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    return await _set_status(db, store_id, StoreStatus.active, me, "approve")


@admin.post("/stores/{store_id}/suspend", response_model=StoreOut)
async def suspend(store_id: UUID, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    return await _set_status(db, store_id, StoreStatus.suspended, me, "suspend")


@admin.post("/stores/{store_id}/reinstate", response_model=StoreOut)
async def reinstate(store_id: UUID, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    return await _set_status(db, store_id, StoreStatus.active, me, "reinstate")


# plans
def _plan_out(p: Plan, stores: int = 0) -> dict:
    return {"id": str(p.id), "code": p.code, "name": p.name, "description": p.description, "price_monthly": float(p.price_monthly),
            "limits": p.limits or {}, "features": p.features or {}, "is_default": p.is_default, "is_active": p.is_active,
            "sort": p.sort, "stores": stores}


def _check_keys(limits: dict | None, features: dict | None) -> None:
    bad = [k for k in (limits or {}) if k not in plans.LIMITS] + [k for k in (features or {}) if k not in plans.FEATURES]
    if bad:
        raise HTTPException(422, f"Unknown limit or feature: {', '.join(bad)}")
    if any(v is not None and v < 0 for v in (limits or {}).values()):
        raise HTTPException(422, "Limits cannot be negative")


async def _make_default(db: AsyncSession, p: Plan) -> None:
    await db.execute(update(Plan).where(Plan.id != p.id).values(is_default=False))
    await db.flush()
    p.is_default, p.is_active = True, True


@admin.get("/plans")
async def admin_plans(_: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    """Every plan with how many stores are on it, plus the catalogue of features and limits a plan can set."""
    default = await plans.default_plan(db)
    counts = dict((await db.execute(select(Tenant.plan_id, func.count()).group_by(Tenant.plan_id))).all())
    rows = (await db.execute(select(Plan).order_by(Plan.sort, Plan.price_monthly))).scalars().all()
    # stores with no plan of their own are on the default plan
    return {"catalogue": plans.catalogue(),
            "plans": [_plan_out(p, counts.get(p.id, 0) + (counts.get(None, 0) if p.id == default.id else 0)) for p in rows]}


@admin.post("/plans", status_code=201)
async def admin_create_plan(body: PlanIn, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    _check_keys(body.limits, body.features)
    if (await db.execute(select(Plan.id).where(Plan.code == body.code))).first():
        raise HTTPException(409, "A plan with this code already exists")
    p = Plan(**body.model_dump(exclude={"is_default"}))
    db.add(p)
    await db.flush()
    if body.is_default:
        await _make_default(db, p)
    await platform.log(db, me, "plan.create", "plan", p.id, p.name, price=float(p.price_monthly))
    return _plan_out(p)


@admin.patch("/plans/{plan_id}")
async def admin_update_plan(plan_id: UUID, body: PlanPatch, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    p = await db.get(Plan, plan_id)
    if not p:
        raise HTTPException(404, "Plan not found")
    data = body.model_dump(exclude_unset=True)
    _check_keys(data.get("limits"), data.get("features"))
    if data.get("is_default") is False and p.is_default:
        raise HTTPException(422, "Mark another plan as the default instead")
    if data.get("is_active") is False and (p.is_default or data.get("is_default")):
        raise HTTPException(422, "The default plan cannot be hidden")
    for k, v in data.items():
        if k != "is_default":
            setattr(p, k, v)
    if data.get("is_default"):
        await _make_default(db, p)
    await platform.log(db, me, "plan.update", "plan", p.id, p.name, changed=sorted(data))
    return _plan_out(p)


@admin.put("/stores/{store_id}/plan")
async def admin_set_store_plan(store_id: UUID, body: StorePlanIn, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    """Move a store to a plan, optionally until a date, with per-store feature exceptions."""
    t = await db.get(Tenant, store_id)
    if not t:
        raise HTTPException(404, "Store not found")
    if body.plan_id and not await db.get(Plan, body.plan_id):
        raise HTTPException(404, "Plan not found")
    _check_keys(None, body.feature_overrides)
    t.plan_id, t.plan_expires_at, t.feature_overrides = body.plan_id, body.expires_at, body.feature_overrides
    await db.flush()
    redis_cache.defer_invalidation(db, t.id, "site")  # the site editor may have come or gone
    name = (await plans.effective(db, t)).plan.name
    await platform.log(db, me, "store.plan", "store", t.id, t.name, plan=name,
                       expires_at=body.expires_at.isoformat() if body.expires_at else None, overrides=body.feature_overrides)
    await set_tenant(db, t.id)  # usage counts below are this store's
    return await plans.summary(db, t)


# users
@admin.get("/users")
async def admin_users(q: str = "", me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    """Everyone with a Kinyo account and the stores they belong to (newest first, at most 500)."""
    stmt = select(User).order_by(User.created_at.desc()).limit(500)
    if q.strip():
        term = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(User.email).like(term), func.lower(User.full_name).like(term)))
    users = (await db.execute(stmt)).scalars().all()
    async with bypass_rls(db):
        rows = (await db.execute(
            select(Membership.user_id, Tenant.id, Tenant.name, Membership.role)
            .join(Tenant, Tenant.id == Membership.tenant_id).where(Membership.user_id.in_([u.id for u in users]))
        )).all() if users else []
    stores: dict = {}
    for uid, tid, name, role in rows:
        stores.setdefault(uid, []).append({"id": str(tid), "name": name, "role": role.value})
    return [{"id": str(u.id), "email": u.email, "full_name": u.full_name, "is_active": u.is_active,
             "is_platform_admin": u.is_platform_admin, "created_at": u.created_at.isoformat(),
             "sign_in": "google" if u.google_sub and not u.password_hash else "password+google" if u.google_sub else "password",
             "stores": stores.get(u.id, []), "is_me": u.id == me.id} for u in users]


@admin.patch("/users/{user_id}")
async def admin_update_user(user_id: UUID, body: AdminUserPatch, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    """Deactivate or reactivate an account, or make someone a platform admin. Not on your own account."""
    u = await db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    if u.id == me.id:
        raise HTTPException(422, "You can't change your own account here")
    for field, (on, off) in {"is_active": ("user.activate", "user.deactivate"),
                             "is_platform_admin": ("user.make_admin", "user.remove_admin")}.items():
        v = getattr(body, field)
        if v is not None and v != getattr(u, field):
            setattr(u, field, v)
            await platform.log(db, me, on if v else off, "user", u.id, f"{u.full_name} <{u.email}>")
    return {"id": str(u.id), "is_active": u.is_active, "is_platform_admin": u.is_platform_admin}


# platform settings
@admin.get("/settings")
async def admin_settings(_: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    return platform.settings_out(await platform.settings(db))


@admin.put("/settings")
async def admin_save_settings(body: PlatformSettingsIn, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    s = await platform.settings(db)
    before = platform.settings_out(s)
    data = body.model_dump()
    data["reserved_slugs"] = sorted({x.strip().lower() for x in body.reserved_slugs if x.strip()})
    for k, v in data.items():
        setattr(s, k, v)
    changed = sorted(k for k, v in platform.settings_out(s).items() if before[k] != v)
    if changed:
        await platform.log(db, me, "settings.update", "settings", None, "Platform settings", changed=changed)
    return platform.settings_out(s)


@admin.get("/activity")
async def admin_activity(
    target_id: str | None = None, kind: str | None = None, limit: int = 50, before: datetime | None = None,
    _: User = Depends(platform_admin), db: AsyncSession = Depends(get_db),
):
    """The activity log, newest first. Page with `before` = the last row's created_at."""
    return await platform.activity(db, target_id, kind, min(max(limit, 1), 200), before)


# shown to every signed-in seller
@router.get("/announcement")
async def announcement(_: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    s = await platform.settings(db)
    return {"text": s.announcement, "tone": s.announcement_tone} if s.announcement.strip() else None
