"""Subscription plans: which features a store has and how far it can grow.

The catalogue below is fixed in code because each entry needs a check somewhere in the API.
Plans (in the database) only switch these on and set numbers for them.
"""
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, store_context
from app.core.database import get_db
from app.models import Invitation, InviteStatus, Membership, Plan, Product, ProductStatus, Tenant

FEATURES: dict[str, dict] = {
    "analytics_full": {"label": "Full analytics", "description": "Older analytics (90 days, last month, this year) and sales by province, district and city on a map of Nepal."},
    "exports": {"label": "Excel exports", "description": "Download orders, customers and analytics as spreadsheets."},
    "custom_design": {"label": "Advanced design", "description": "Fine-tune fonts, corners, spacing and section styles beyond the template."},
    "collections": {"label": "Categories", "description": "Create categories to group products and let customers filter by them."},
    "free_shipping": {"label": "Free shipping rule", "description": "Offer free shipping above an order amount."},
    "site_editor": {"label": "Site editor", "description": "Rearrange, restyle, add and hide the sections of your storefront in a visual editor."},
}
LIMITS: dict[str, dict] = {
    "products": {"label": "Products", "description": "Products that are not archived."},
    "staff": {"label": "Team members", "description": "People on the team, owner and open invitations included."},
}


@dataclass
class Effective:
    plan: Plan
    expired: bool  # the assigned plan ran out; `plan` is now the default plan
    features: dict[str, bool]
    limits: dict[str, int | None]

    def has(self, feature: str) -> bool:
        return self.features.get(feature, False)


async def default_plan(db: AsyncSession) -> Plan:
    p = (await db.execute(select(Plan).where(Plan.is_default.is_(True)))).scalar_one_or_none()
    if p is None:  # never left without a plan; a superadmin can always mark one as default
        p = (await db.execute(select(Plan).order_by(Plan.sort, Plan.price_monthly).limit(1))).scalar_one_or_none()
    if p is None:
        raise HTTPException(500, "No plans are set up")
    return p


async def effective(db: AsyncSession, tenant: Tenant) -> Effective:
    plan = await db.get(Plan, tenant.plan_id) if tenant.plan_id else None
    expired = bool(plan and tenant.plan_expires_at and tenant.plan_expires_at <= datetime.now(timezone.utc))
    if plan is None or expired:
        plan = await default_plan(db)
    features = {k: bool((plan.features or {}).get(k)) for k in FEATURES}
    for k, v in (tenant.feature_overrides or {}).items():
        if k in FEATURES:
            features[k] = bool(v)
    limits = {k: (plan.limits or {}).get(k) for k in LIMITS}
    return Effective(plan, expired, features, limits)


async def usage(db: AsyncSession, tenant: Tenant) -> dict[str, int]:
    """Current counts for each limit. Runs in the store's tenant scope."""
    products = await db.scalar(select(func.count()).select_from(Product).where(
        Product.tenant_id == tenant.id, Product.status != ProductStatus.archived)) or 0
    members = await db.scalar(select(func.count()).select_from(Membership).where(Membership.tenant_id == tenant.id)) or 0
    invites = await db.scalar(select(func.count()).select_from(Invitation).where(
        Invitation.tenant_id == tenant.id, Invitation.status == InviteStatus.pending,
        Invitation.expires_at > datetime.now(timezone.utc))) or 0
    return {"products": products, "staff": members + invites}


def upgrade_error(message: str, **extra) -> HTTPException:
    """402 with a code the dashboard recognises, so it can show an upgrade prompt instead of a plain error."""
    return HTTPException(402, {"code": "upgrade_required", "message": message, **extra})


async def ensure_feature(db: AsyncSession, tenant: Tenant, feature: str) -> None:
    eff = await effective(db, tenant)
    if not eff.has(feature):
        raise upgrade_error(f"{FEATURES[feature]['label']} is not part of the {eff.plan.name} plan.", feature=feature)


def require_feature(feature: str):
    """Route dependency: the store's plan must include `feature`."""
    async def dep(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)) -> StoreContext:
        await ensure_feature(db, ctx.tenant, feature)
        return ctx
    return dep


async def ensure_room(db: AsyncSession, tenant: Tenant, limit: str, adding: int = 1) -> None:
    eff = await effective(db, tenant)
    cap = eff.limits.get(limit)
    if cap is None:
        return
    used = (await usage(db, tenant))[limit]
    if used + adding > cap:
        label = LIMITS[limit]["label"].lower()
        raise upgrade_error(f"The {eff.plan.name} plan allows {cap} {label}. You have {used}.", limit=limit, cap=cap, used=used)


async def summary(db: AsyncSession, tenant: Tenant) -> dict:
    """What the dashboard needs: the plan, what it includes, and how much of each limit is used."""
    eff = await effective(db, tenant)
    return {
        "plan": {"id": str(eff.plan.id), "code": eff.plan.code, "name": eff.plan.name, "price_monthly": float(eff.plan.price_monthly)},
        "expires_at": tenant.plan_expires_at.isoformat() if tenant.plan_expires_at and not eff.expired else None,
        "expired": eff.expired,
        "features": eff.features, "limits": eff.limits, "usage": await usage(db, tenant),
        "overrides": tenant.feature_overrides or {},
    }


def catalogue() -> dict:
    return {"features": FEATURES, "limits": LIMITS}
