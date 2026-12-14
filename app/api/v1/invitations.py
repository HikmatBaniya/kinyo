"""Answering a team invitation: from the emailed link, or from the dashboard after signing up."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.core.database import get_db
from app.core.ratelimit import enforce
from app.core.security import create_access_token, hash_password
from app.core.tenancy import bypass_rls
from app.models import User
from app.schemas import InviteAcceptedOut, InvitePublicOut, InviteRegisterIn, MyInviteOut
from app.services import team

router = APIRouter(tags=["invitations"])


@router.get("/invitations/{token}", response_model=InvitePublicOut)
async def view(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    await enforce(request, "invite-view", 60, 600)
    inv, store = await team.find_by_token(db, token)
    async with bypass_rls(db):
        exists = (await db.execute(select(User.id).where(User.email == inv.email))).first() is not None
        inviter = await db.get(User, inv.invited_by) if inv.invited_by else None
    return InvitePublicOut(store_name=store.name, inviter_name=inviter.full_name if inviter else None, email=inv.email,
                           role=inv.role, status=team.display_status(inv), expires_at=inv.expires_at, account_exists=exists)


@router.post("/invitations/{token}/accept", response_model=InviteAcceptedOut)
async def accept(token: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    inv, store = await team.find_by_token(db, token)
    await team.accept(db, inv, store, user)
    await db.commit()
    return InviteAcceptedOut(store_id=store.id)


@router.post("/invitations/{token}/register", response_model=InviteAcceptedOut, status_code=201)
async def register_and_accept(token: str, body: InviteRegisterIn, request: Request, db: AsyncSession = Depends(get_db)):
    """New to Kinyo: the link proves the email, so create the account and join in one step."""
    await enforce(request, "register", 5, 3600)
    inv, store = await team.find_by_token(db, token)
    team.ensure_open(inv)
    async with bypass_rls(db):
        if (await db.execute(select(User.id).where(User.email == inv.email))).first():
            raise HTTPException(409, "An account already uses this email. Sign in to accept.")
        user = User(email=inv.email, full_name=body.full_name.strip(), password_hash=hash_password(body.password))
        db.add(user)
        await db.flush()
    await team.accept(db, inv, store, user)
    await db.commit()
    return InviteAcceptedOut(store_id=store.id, access_token=create_access_token(user.id, user.token_version))


@router.post("/invitations/{token}/decline", status_code=204)
async def decline(token: str, db: AsyncSession = Depends(get_db)):
    inv, _ = await team.find_by_token(db, token)
    await team.decline(db, inv)


@router.get("/me/invitations", response_model=list[MyInviteOut])
async def mine(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rows = await team.open_invites_for(db, user.email)
    return [MyInviteOut(id=i.id, store_name=t.name, inviter_name=n, role=i.role, expires_at=i.expires_at) for i, t, n in rows]


@router.post("/me/invitations/{invite_id}/accept", response_model=InviteAcceptedOut)
async def accept_mine(invite_id: UUID, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    inv, store = await team.invite_by_id(db, invite_id)
    await team.accept(db, inv, store, user)  # checks the email matches this account
    await db.commit()
    return InviteAcceptedOut(store_id=store.id)


@router.post("/me/invitations/{invite_id}/decline", status_code=204)
async def decline_mine(invite_id: UUID, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    inv, _ = await team.invite_by_id(db, invite_id)
    if inv.email != user.email.lower():
        raise HTTPException(404, "Invitation not found")
    await team.decline(db, inv)
