"""Platform-wide numbers for the superadmin console: every store at once, so callers must run inside bypass_rls."""
from datetime import timedelta

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import distinct_on

from app.models import Order, OrderStatus, PageView, Product, ProductStatus, StoreStatus, Tenant, User
from app.services.analytics import REAL, _bucket, _delta, _utc, today


async def _period(db: AsyncSession, start, end) -> dict:
    n, amt = (await db.execute(
        select(func.count(), func.coalesce(func.sum(Order.total), 0)).where(REAL, Order.created_at >= start, Order.created_at < end)
    )).one()
    stores = await db.scalar(select(func.count()).select_from(Tenant).where(Tenant.created_at >= start, Tenant.created_at < end)) or 0
    sellers = await db.scalar(select(func.count()).select_from(User).where(
        User.is_platform_admin.is_(False), User.created_at >= start, User.created_at < end)) or 0
    sales = float(amt)
    return {"orders": n, "sales": sales, "avg_order": round(sales / n, 2) if n else 0, "new_stores": stores, "new_sellers": sellers}


async def build(db: AsyncSession, days: int = 30) -> dict:
    last = today()
    first = last - timedelta(days=days - 1)
    start, end = _utc(first), _utc(last + timedelta(days=1))
    pstart = _utc(first - timedelta(days=days))

    cur, prev = await _period(db, start, end), await _period(db, pstart, start)
    change = {k: _delta(cur[k], prev[k]) for k in cur}

    # all time
    n, amt = (await db.execute(select(func.count(), func.coalesce(func.sum(Order.total), 0)).where(REAL))).one()
    collected = await db.scalar(select(func.coalesce(func.sum(Order.total), 0)).where(Order.status == OrderStatus.delivered)) or 0
    by_status = dict((await db.execute(select(Tenant.status, func.count()).group_by(Tenant.status))).all())
    sellers = await db.scalar(select(func.count()).select_from(User).where(User.is_platform_admin.is_(False))) or 0
    products = await db.scalar(select(func.count()).select_from(Product).where(Product.status == ProductStatus.published)) or 0

    # daily series for the chart
    ob, vb = _bucket(Order.created_at, "day"), _bucket(PageView.created_at, "day")
    sales = {r[0].date(): (r[1], float(r[2])) for r in (await db.execute(
        select(ob, func.count(), func.sum(Order.total)).where(REAL, Order.created_at >= start, Order.created_at < end).group_by(ob))).all()}
    visits = {r[0].date(): r[1] for r in (await db.execute(
        select(vb, func.count(distinct(PageView.visitor_id))).where(PageView.created_at >= start, PageView.created_at < end).group_by(vb))).all()}
    series, d = [], first
    while d <= last:
        c, s = sales.get(d, (0, 0.0))
        series.append({"date": d.isoformat(), "orders": c, "sales": s, "visitors": visits.get(d, 0)})
        d += timedelta(days=1)

    # stores ranked by sales in the period
    amt_col = func.coalesce(func.sum(Order.total), 0)
    top = (await db.execute(
        select(Tenant.id, Tenant.name, Tenant.slug, Tenant.status, func.count(Order.id), amt_col)
        .join(Order, (Order.tenant_id == Tenant.id) & REAL & (Order.created_at >= start) & (Order.created_at < end))
        .group_by(Tenant.id).order_by(amt_col.desc()).limit(5)
    )).all()
    recent = (await db.execute(select(Tenant).order_by(Tenant.created_at.desc()).limit(5))).scalars().all()

    return {
        "days": days, "from": first.isoformat(), "to": last.isoformat(),
        "period": cur, "change": change,
        "all_time": {"orders": n, "sales": float(amt), "collected": float(collected), "sellers": sellers, "products": products},
        "stores": {s.value: by_status.get(s, 0) for s in StoreStatus} | {"total": sum(by_status.values())},
        "series": series,
        "top_stores": [{"id": str(r[0]), "name": r[1], "slug": r[2], "status": r[3].value, "orders": r[4], "sales": float(r[5])} for r in top],
        "recent_stores": [{"id": str(t.id), "name": t.name, "slug": t.slug, "status": t.status.value, "created_at": t.created_at.isoformat()} for t in recent],
    }


async def store_table(db: AsyncSession) -> list[dict]:
    """Every store with owner, size and sales figures, for the admin stores table. Run inside bypass_rls."""
    from app.models import Membership, Role
    since = _utc(today() - timedelta(days=29))
    orders = (
        select(Order.tenant_id.label("t"), func.count().label("n"), func.sum(Order.total).label("amt"),
               func.max(Order.created_at).label("last"),
               func.coalesce(func.sum(Order.total).filter(Order.created_at >= since), 0).label("amt30"))
        .where(REAL).group_by(Order.tenant_id).subquery()
    )
    products = (
        select(Product.tenant_id.label("t"), func.count().label("all"),
               func.count().filter(Product.status == ProductStatus.published).label("live"))
        .group_by(Product.tenant_id).subquery()
    )
    team = select(Membership.tenant_id.label("t"), func.count().label("n")).group_by(Membership.tenant_id).subquery()
    # first owner by join date
    owner = (
        select(Membership.tenant_id.label("t"), User.full_name.label("name"), User.email.label("email"))
        .join(User, User.id == Membership.user_id).where(Membership.role == Role.owner)
        .ext(distinct_on(Membership.tenant_id)).order_by(Membership.tenant_id, Membership.created_at).subquery()
    )
    from app.models import Plan
    from app.services.plans import default_plan
    default = await default_plan(db)
    plan_names = dict((await db.execute(select(Plan.id, Plan.name))).all())
    rows = (await db.execute(
        select(Tenant, owner.c.name, owner.c.email, team.c.n, products.c.all, products.c.live,
               orders.c.n, orders.c.amt, orders.c.amt30, orders.c.last)
        .outerjoin(owner, owner.c.t == Tenant.id).outerjoin(team, team.c.t == Tenant.id)
        .outerjoin(products, products.c.t == Tenant.id).outerjoin(orders, orders.c.t == Tenant.id)
        .order_by(Tenant.created_at.desc())
    )).all()
    return [{
        "id": str(t.id), "name": t.name, "slug": t.slug, "status": t.status.value, "logo_url": t.logo_url,
        "created_at": t.created_at.isoformat(), "owner_name": on, "owner_email": oe, "members": m or 0,
        "products": pa or 0, "products_live": pl or 0, "orders": n or 0, "sales": float(amt or 0),
        "sales_30d": float(a30 or 0), "last_order_at": last.isoformat() if last else None,
        "plan": plan_names.get(t.plan_id, default.name) if t.plan_id else default.name,
        "plan_expires_at": t.plan_expires_at.isoformat() if t.plan_expires_at else None,
    } for t, on, oe, m, pa, pl, n, amt, a30, last in rows]


async def store_detail(db: AsyncSession, tenant: Tenant, days: int) -> dict:
    """One store seen by the admin. Call after set_tenant(db, tenant.id): everything below is that store's data."""
    from app.models import Membership
    from app.services import analytics
    from app.services.analytics import OPEN, PHONE

    n, amt = (await db.execute(select(func.count(), func.coalesce(func.sum(Order.total), 0)).where(REAL))).one()
    collected = await db.scalar(select(func.coalesce(func.sum(Order.total), 0)).where(Order.status == OrderStatus.delivered)) or 0
    open_orders = await db.scalar(select(func.count()).select_from(Order).where(Order.status.in_(OPEN))) or 0
    customers = await db.scalar(select(func.count(distinct(PHONE))).where(REAL)) or 0
    prods = dict((await db.execute(select(Product.status, func.count()).group_by(Product.status))).all())
    team = (await db.execute(
        select(User.full_name, User.email, Membership.role, Membership.created_at)
        .join(User, User.id == Membership.user_id).order_by(Membership.created_at)
    )).all()
    recent = (await db.execute(select(Order).order_by(Order.created_at.desc()).limit(8))).scalars().all()
    a = await analytics.build(db, days)

    return {
        "store": {"id": str(tenant.id), "name": tenant.name, "slug": tenant.slug, "status": tenant.status.value,
                  "currency": tenant.currency, "logo_url": tenant.logo_url, "created_at": tenant.created_at.isoformat(),
                  "shipping_fee": float(tenant.shipping_fee), "free_shipping_over": float(tenant.free_shipping_over) if tenant.free_shipping_over is not None else None},
        "all_time": {"orders": n, "sales": float(amt), "collected": float(collected), "open_orders": open_orders, "customers": customers,
                     "products": sum(prods.values()), "products_live": prods.get(ProductStatus.published, 0)},
        "period": {k: a[k] for k in ("days", "from", "to", "sales", "orders", "visitors", "avg_order", "conversion", "delta", "series", "top_products")},
        "team": [{"full_name": f, "email": e, "role": r.value, "joined_at": j.isoformat()} for f, e, r, j in team],
        "recent_orders": [{"id": str(o.id), "number": o.number, "customer_name": o.customer_name, "city": o.city, "total": float(o.total),
                           "status": o.status.value, "created_at": o.created_at.isoformat()} for o in recent],
    }
