import re
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.tenancy import bypass_rls, set_tenant
from app.models import Membership, Role, StoreStatus, Tenant

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$")
RESERVED = {"app", "www", "api", "admin", "mail", "static", "assets", "kinyo"}


@dataclass
class Resolution:
    kind: str  # dashboard | marketing | storefront | not_found
    tenant: Tenant | None = None


def normalise_host(host: str) -> str:
    return host.strip().lower().rsplit(":", 1)[0] if ":" in host else host.strip().lower()


async def resolve_host(db: AsyncSession, raw_host: str) -> Resolution:
    """Tenant resolution algorithm (proposal 3.4.1). Caller must hold bypass_rls."""
    s = get_settings()
    host = normalise_host(raw_host)
    if host == s.platform_app_host:
        return Resolution("dashboard")
    if host == s.platform_root_domain:
        return Resolution("marketing")
    tenant = None
    if host.endswith(s.platform_storefront_suffix):
        slug = host[: -len(s.platform_storefront_suffix)].split(".")[0]
        tenant = (await db.execute(select(Tenant).where(Tenant.slug == slug))).scalar_one_or_none()
    if tenant is None or tenant.status != StoreStatus.active:
        return Resolution("not_found")
    return Resolution("storefront", tenant)


async def resolve_slug(db: AsyncSession, slug: str) -> Resolution:
    """Path mode: /s/<slug>. Same rules as host resolution: unknown or inactive stores are not served."""
    tenant = (await db.execute(select(Tenant).where(Tenant.slug == slug.strip().lower()))).scalar_one_or_none()
    if tenant is None or tenant.status != StoreStatus.active:
        return Resolution("not_found")
    return Resolution("storefront", tenant)


async def slug_status(db: AsyncSession, slug: str) -> tuple[bool, str | None, str | None]:
    """Same rules as create_store. Returns (available, reason, suggestion)."""
    slug = slug.lower()
    if not SLUG_RE.match(slug):
        return False, "Use 3-40 characters: a-z, 0-9 and hyphens, starting and ending with a letter or number", None
    from app.services import platform
    blocked = RESERVED | await platform.reserved(db)
    if slug in blocked:
        return False, "This address is reserved", None
    candidates = [f"{slug[:36]}-{n}" for n in range(2, 50)]
    available_candidates = [candidate for candidate in candidates if SLUG_RE.match(candidate) and candidate not in blocked]
    existing = set((await db.scalars(select(Tenant.slug).where(Tenant.slug.in_([slug, *available_candidates])))).all())
    if slug not in existing:
        return True, None, None
    suggestion = next((candidate for candidate in available_candidates if candidate not in existing), None)
    return False, "This address is already taken", suggestion


async def create_store(db: AsyncSession, owner_id: UUID, name: str, slug: str) -> Tenant:
    from app.services import platform
    slug = slug.lower()
    if not SLUG_RE.match(slug) or slug in RESERVED or slug in await platform.reserved(db):
        raise HTTPException(422, "Slug must be 3-40 chars of a-z, 0-9 and hyphen, and not reserved")
    if (await db.execute(select(Tenant.id).where(Tenant.slug == slug))).first():
        raise HTTPException(409, "Slug already taken")
    status = StoreStatus.active if await platform.auto_approve(db) else StoreStatus.pending
    tenant = Tenant(name=name, slug=slug, status=status)
    db.add(tenant)
    await db.flush()
    await set_tenant(db, tenant.id)
    db.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=Role.owner))
    await db.flush()
    return tenant
