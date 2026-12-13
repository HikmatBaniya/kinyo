from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import decode_access_token
from app.core.tenancy import bypass_rls, set_tenant
from app.models import Membership, Role, Tenant, User
from app.services import tenants as tenant_service

bearer = HTTPBearer(auto_error=False)


async def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: AsyncSession = Depends(get_db)
) -> User:
    claims = decode_access_token(creds.credentials) if creds else None
    user = await db.get(User, claims[0]) if claims else None
    if not user or not user.is_active or claims[1] != user.token_version:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return user


async def platform_admin(user: User = Depends(current_user)) -> User:
    if not user.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Platform administrator only")
    return user


@dataclass
class StoreContext:
    user: User
    tenant: Tenant
    role: Role


async def store_context(
    x_store_id: UUID = Header(..., description="Tenant the dashboard is acting on"),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> StoreContext:
    """Dashboard request: tenant comes from the user's membership, never from client trust alone."""
    async with bypass_rls(db):
        m = (
            await db.execute(
                select(Membership).where(Membership.user_id == user.id, Membership.tenant_id == x_store_id)
            )
        ).scalar_one_or_none()
        tenant = await db.get(Tenant, x_store_id) if m else None
    if not m or not tenant:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No access to this store")
    await set_tenant(db, tenant.id)
    return StoreContext(user=user, tenant=tenant, role=m.role)


def require_roles(*roles: Role):
    async def dep(ctx: StoreContext = Depends(store_context)) -> StoreContext:
        if ctx.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        return ctx

    return dep


async def storefront_tenant(
    request: Request,
    x_store_host: str | None = Header(None),
    x_store_slug: str | None = Header(None),
    db: AsyncSession = Depends(get_db),
) -> Tenant:
    """Public storefront request: Section 3.4.1 tenant resolution (by Host, or by slug in path mode)."""
    if get_settings().routing_mode == "path" and x_store_slug:
        # The next operation sets the resolved tenant immediately, so keep the
        # bypass transaction-local setting until set_tenant replaces it.
        async with bypass_rls(db, restore=False):
            res = await tenant_service.resolve_slug(db, x_store_slug)
    else:
        host = x_store_host or request.headers.get("host", "")
        async with bypass_rls(db, restore=False):
            res = await tenant_service.resolve_host(db, host)
    if res.kind != "storefront" or res.tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Store not found")
    await set_tenant(db, res.tenant.id)
    return res.tenant
