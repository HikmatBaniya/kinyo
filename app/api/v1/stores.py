from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, current_user, platform_admin, require_roles, store_context
from app.core.database import get_db
from app.core.security import hash_password
from app.core.tenancy import bypass_rls
from app.models import Domain, Membership, Role, StoreStatus, Tenant, User
from app.schemas import (
    DomainCreate, DomainOut, MemberInvite, MemberOut, MyStoreOut, StoreCreate, StoreOut, ThemeUpdate,
)
from app.services import tenants as svc

router = APIRouter(tags=["stores"])
OWNER = require_roles(Role.owner)


@router.post("/stores", response_model=StoreOut, status_code=201)
async def create_store(body: StoreCreate, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await svc.create_store(db, user.id, body.name, body.slug)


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


@router.patch("/store/theme", response_model=StoreOut)
async def update_theme(body: ThemeUpdate, ctx: StoreContext = Depends(OWNER)):
    ctx.tenant.theme = body.theme
    return ctx.tenant


# domains
@router.get("/store/domains", response_model=list[DomainOut])
async def list_domains(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(Domain).order_by(Domain.created_at))).scalars().all()


@router.post("/store/domains", response_model=DomainOut, status_code=201)
async def add_domain(body: DomainCreate, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    return await svc.add_domain(db, ctx.tenant.id, body.host)


@router.post("/store/domains/{domain_id}/verify", response_model=DomainOut)
async def verify_domain(domain_id: UUID, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    d = await db.get(Domain, domain_id)
    if not d:
        raise HTTPException(404, "Domain not found")
    if not await svc.verify_domain(db, d):
        raise HTTPException(422, f"TXT record _kinyo-verify.{d.host} = {d.verification_token} not found")
    return d


@router.delete("/store/domains/{domain_id}", status_code=204)
async def delete_domain(domain_id: UUID, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    d = await db.get(Domain, domain_id)
    if not d:
        raise HTTPException(404, "Domain not found")
    await db.delete(d)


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
