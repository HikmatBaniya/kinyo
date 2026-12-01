from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OrderItem, OrderStatus, PageView

TZ = "Asia/Kathmandu"
REAL = Order.status != OrderStatus.cancelled


def _day(col):
    return func.date_trunc("day", func.timezone(TZ, col))


async def _totals(db: AsyncSession, start: datetime, end: datetime) -> dict:
    o = (await db.execute(
        select(func.count(), func.coalesce(func.sum(Order.total), 0))
        .where(REAL, Order.created_at >= start, Order.created_at < end)
    )).one()
    visitors = await db.scalar(
        select(func.count(distinct(PageView.visitor_id))).where(PageView.created_at >= start, PageView.created_at < end)
    )
    return {"orders": o[0], "sales": Decimal(o[1]), "visitors": visitors or 0}


def _delta(now: float, before: float) -> float | None:
    return None if before == 0 else round((now - before) / before * 100, 1)


async def build(db: AsyncSession, days: int) -> dict:
    end = datetime.now(timezone.utc) + timedelta(minutes=1)
    start = end - timedelta(days=days)
    prev = await _totals(db, start - timedelta(days=days), start)
    cur = await _totals(db, start, end)

    od, vd = _day(Order.created_at), _day(PageView.created_at)
    sales_rows = {
        r[0].date(): (r[1], Decimal(r[2]))
        for r in (await db.execute(
            select(od, func.count(), func.sum(Order.total))
            .where(REAL, Order.created_at >= start).group_by(od)
        )).all()
    }
    visit_rows = {
        r[0].date(): r[1]
        for r in (await db.execute(
            select(vd, func.count(distinct(PageView.visitor_id)))
            .where(PageView.created_at >= start).group_by(vd)
        )).all()
    }
    today = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=5, minutes=45))).date()
    series = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        n, amt = sales_rows.get(d, (0, Decimal(0)))
        series.append({"date": d.isoformat(), "orders": n, "sales": float(amt), "visitors": visit_rows.get(d, 0)})

    status = {
        r[0].value: r[1]
        for r in (await db.execute(select(Order.status, func.count()).where(Order.created_at >= start).group_by(Order.status))).all()
    }
    collected = await db.scalar(
        select(func.coalesce(func.sum(Order.total), 0)).where(Order.status == OrderStatus.delivered, Order.created_at >= start)
    )
    top_products = [
        {"title": r[0], "units": int(r[1]), "revenue": float(r[2])}
        for r in (await db.execute(
            select(OrderItem.product_title, func.sum(OrderItem.quantity), func.sum(OrderItem.line_total))
            .join(Order, Order.id == OrderItem.order_id)
            .where(REAL, Order.created_at >= start)
            .group_by(OrderItem.product_title).order_by(func.sum(OrderItem.line_total).desc()).limit(6)
        )).all()
    ]
    cities = [
        {"city": r[0].title(), "orders": r[1], "sales": float(r[2])}
        for r in (await db.execute(
            select(func.lower(Order.city), func.count(), func.sum(Order.total))
            .where(REAL, Order.created_at >= start)
            .group_by(func.lower(Order.city)).order_by(func.sum(Order.total).desc()).limit(6)
        )).all()
    ]
    top_pages = [
        {"path": r[0], "visitors": r[1]}
        for r in (await db.execute(
            select(PageView.path, func.count(distinct(PageView.visitor_id)))
            .where(PageView.created_at >= start, PageView.path.like("/products/%"))
            .group_by(PageView.path).order_by(func.count(distinct(PageView.visitor_id)).desc()).limit(6)
        )).all()
    ]
    orders, sales, visitors = cur["orders"], float(cur["sales"]), cur["visitors"]
    return {
        "days": days,
        "sales": sales, "orders": orders, "visitors": visitors,
        "avg_order": round(sales / orders, 2) if orders else 0,
        "conversion": round(min(orders / visitors * 100, 100), 1) if visitors else None,
        "collected": float(collected or 0),
        "delta": {"sales": _delta(sales, float(prev["sales"])), "orders": _delta(orders, prev["orders"]), "visitors": _delta(visitors, prev["visitors"])},
        "series": series, "status": status, "top_products": top_products, "top_cities": cities, "top_pages": top_pages,
    }
