import asyncio
import re
import secrets
from dataclasses import dataclass
from uuid import UUID

import dns.resolver
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.tenancy import bypass_rls, set_tenant
from app.models import Domain, Membership, Role, StoreStatus, Tenant

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$")
RESERVED = {"app", "www", "api", "admin", "mail", "static", "assets", "kinyo"}
HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}$")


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
    else:
        d = (
            await db.execute(select(Domain).where(Domain.host == host, Domain.verified.is_(True)))
        ).scalar_one_or_none()
        if d:
            tenant = await db.get(Tenant, d.tenant_id)
    if tenant is None or tenant.status != StoreStatus.active:
        return Resolution("not_found")
    return Resolution("storefront", tenant)


async def create_store(db: AsyncSession, owner_id: UUID, name: str, slug: str) -> Tenant:
    slug = slug.lower()
    if not SLUG_RE.match(slug) or slug in RESERVED:
        raise HTTPException(422, "Slug must be 3-40 chars of a-z, 0-9 and hyphen, and not reserved")
    if (await db.execute(select(Tenant.id).where(Tenant.slug == slug))).first():
        raise HTTPException(409, "Slug already taken")
    tenant = Tenant(name=name, slug=slug)
    db.add(tenant)
    await db.flush()
    await set_tenant(db, tenant.id)
    db.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=Role.owner))
    await db.flush()
    return tenant


async def add_domain(db: AsyncSession, tenant_id: UUID, host: str) -> Domain:
    host = normalise_host(host)
    s = get_settings()
    if not HOST_RE.match(host) or host.endswith(s.platform_storefront_suffix):
        raise HTTPException(422, "Invalid custom domain")
    async with bypass_rls(db):
        if (await db.execute(select(Domain.id).where(Domain.host == host))).first():
            raise HTTPException(409, "Domain already mapped")
    d = Domain(tenant_id=tenant_id, host=host, verification_token=secrets.token_urlsafe(24))
    db.add(d)
    await db.flush()
    return d


def _txt_matches(host: str, token: str) -> bool:
    try:
        answers = dns.resolver.resolve(f"_kinyo-verify.{host}", "TXT", lifetime=5)
    except Exception:
        return False
    return any(token in b.decode() for r in answers for b in r.strings)


async def verify_domain(db: AsyncSession, d: Domain) -> bool:
    ok = await asyncio.to_thread(_txt_matches, d.host, d.verification_token)
    if ok:
        d.verified = True
        await db.flush()
    return ok
