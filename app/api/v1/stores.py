from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, current_user, platform_admin, require_roles, store_context
from app.core.database import get_db
from app.core.security import hash_password
from app.core.tenancy import bypass_rls
from app.models import Membership, Role, StoreStatus, Tenant, User
from app.schemas import (
    MemberInvite, MemberOut, MyStoreOut, StoreCreate, StoreOut, StoreSettings,
)
from app.services import media
from app.services import tenants as svc

router = APIRouter(tags=["stores"])
OWNER = require_roles(Role.owner)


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


@router.get("/store", response_model=StoreOut)
async def get_store(ctx: StoreContext = Depends(store_context)):
    return ctx.tenant


@router.patch("/store/settings", response_model=StoreOut)
async def update_settings(body: StoreSettings, ctx: StoreContext = Depends(OWNER)):
    data = body.model_dump(exclude_unset=True)
    if data.get("logo_url"):
        media.check_own_media(ctx.tenant.id, [data["logo_url"]])
    for k, v in data.items():
        setattr(ctx.tenant, k, v)
    return ctx.tenant


# staff
@router.get("/store/members", response_model=list[MemberOut])
async def list_members(ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(select(Membership, User).join(User, User.id == Membership.user_id))
    ).all()
    return [MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=m.role) for m, u in rows]


@router.post("/store/members", response_model=MemberOut, status_code=201)
async def invite_member(body: MemberInvite, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    if body.role == Role.owner:
        raise HTTPException(422, "Cannot invite another owner")
    user = (await db.execute(select(User).where(User.email == body.email.lower()))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "No registered user with that email; ask them to register first")
    if (await db.execute(select(Membership.id).where(Membership.user_id == user.id))).first():
        raise HTTPException(409, "Already a member")
    db.add(Membership(tenant_id=ctx.tenant.id, user_id=user.id, role=body.role))
    await db.flush()
    return MemberOut(user_id=user.id, email=user.email, full_name=user.full_name, role=body.role)


# platform administration
admin = APIRouter(prefix="/admin", tags=["admin"])


@admin.get("/stores", response_model=list[StoreOut])
async def admin_list(
    status: StoreStatus | None = None, _: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)
):
    q = select(Tenant).order_by(Tenant.created_at.desc())
    if status:
        q = q.where(Tenant.status == status)
    return (await db.execute(q)).scalars().all()


async def _set_status(db: AsyncSession, store_id: UUID, new: StoreStatus) -> Tenant:
    t = await db.get(Tenant, store_id)
    if not t:
        raise HTTPException(404, "Store not found")
    t.status = new
    return t


@admin.post("/stores/{store_id}/approve", response_model=StoreOut)
async def approve(store_id: UUID, _: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    return await _set_status(db, store_id, StoreStatus.active)


@admin.post("/stores/{store_id}/suspend", response_model=StoreOut)
async def suspend(store_id: UUID, _: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    return await _set_status(db, store_id, StoreStatus.suspended)


@admin.post("/stores/{store_id}/reinstate", response_model=StoreOut)
async def reinstate(store_id: UUID, _: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    return await _set_status(db, store_id, StoreStatus.active)
