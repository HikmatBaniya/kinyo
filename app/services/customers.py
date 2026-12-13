"""Customers, derived from orders: one per phone number (digits only), the way a cash-on-delivery seller knows them."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import BytesIO

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by, array_agg
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OrderItem, OrderStatus
from app.services.orders import BS, OPEN, _like

KEY = func.regexp_replace(Order.phone, r"\D", "", "g")
LIVE = Order.status != OrderStatus.cancelled
INACTIVE_DAYS, NEW_DAYS = 60, 30


def _latest(col):
    return array_agg(aggregate_order_by(col, Order.created_at.desc()))[1]


def aggregate():
    """One row per customer. Name, email, city and address come from their latest order."""
    return select(
        KEY.label("key"),
        _latest(Order.customer_name).label("name"),
        _latest(Order.phone).label("phone"),
        _latest(Order.email).label("email"),
        _latest(Order.city).label("city"),
        _latest(Order.address).label("address"),
        func.count().label("orders"),
        func.count().filter(LIVE).label("live_orders"),
        func.count().filter(Order.status.in_(OPEN)).label("open_orders"),
        func.coalesce(func.sum(Order.total).filter(LIVE), 0).label("spent"),
        func.coalesce(func.sum(Order.total).filter(Order.status.in_(OPEN)), 0).label("to_collect"),
        func.min(Order.created_at).label("first_order"),
        func.max(Order.created_at).label("last_order"),
    ).group_by(KEY)


SEGMENTS = ("repeat", "new", "open", "inactive", "one_time")


def segment_clause(c, seg: str | None, now: datetime):
    return {
        "repeat": c.c.live_orders >= 2,
        "one_time": c.c.live_orders <= 1,
        "new": c.c.first_order >= now - timedelta(days=NEW_DAYS),
        "open": c.c.open_orders > 0,
        "inactive": c.c.last_order < now - timedelta(days=INACTIVE_DAYS),
    }.get(seg or "")


def conditions(c, *, q=None, city=None, min_spent=None, max_spent=None, segment=None, now=None):
    now = now or datetime.now(UTC)
    conds = []
    for t in [t for t in (q or "").split() if t][:6]:
        like = _like(t)
        digits = "".join(ch for ch in t if ch.isdigit())
        parts = [c.c.name.ilike(like, escape=BS), c.c.email.ilike(like, escape=BS), c.c.city.ilike(like, escape=BS), c.c.address.ilike(like, escape=BS)]
        if digits:
            parts.append(c.c.key.contains(digits))
        conds.append(or_(*parts))
    if city:
        conds.append(func.lower(c.c.city) == city.strip().lower())
    if min_spent is not None:
        conds.append(c.c.spent >= min_spent)
    if max_spent is not None:
        conds.append(c.c.spent <= max_spent)
    if (s := segment_clause(c, segment, now)) is not None:
        conds.append(s)
    return conds


def sort_by(c, sort: str):
    return {
        "recent": (c.c.last_order.desc(),),
        "spent": (c.c.spent.desc(), c.c.last_order.desc()),
        "orders": (c.c.live_orders.desc(), c.c.spent.desc()),
        "name": (func.lower(c.c.name).asc(),),
        "newest": (c.c.first_order.desc(),),
    }.get(sort, (c.c.last_order.desc(),))


async def page(db: AsyncSession, *, sort="recent", offset=0, limit=20, segment=None, **filters):
    c = aggregate().cte("customer_rows")
    now = datetime.now(UTC)
    base = conditions(c, now=now, **filters)
    conds = base + conditions(c, segment=segment, now=now)
    rows = (await db.execute(select(c).where(*conds).order_by(*sort_by(c, sort)).offset(offset).limit(limit))).mappings().all()

    # Keep the customers CTE shared while computing all list/header metrics in one DB round trip.
    base_filter = and_(*base) if base else True
    list_filter = and_(*conds) if conds else True
    city_rows = select(c.c.city).where(c.c.city.is_not(None)).group_by(c.c.city) \
        .order_by(func.count().desc()).limit(50).subquery()
    stats = (await db.execute(select(
        func.count().filter(list_filter),
        func.count().filter(base_filter),
        *(func.count().filter(and_(base_filter, segment_clause(c, s, now))) for s in SEGMENTS),
        func.count(),
        func.count().filter(c.c.live_orders >= 2),
        func.count().filter(c.c.first_order >= now - timedelta(days=NEW_DAYS)),
        func.coalesce(func.sum(c.c.spent), 0),
        func.count().filter(c.c.live_orders > 0),
        select(func.array_agg(city_rows.c.city)).scalar_subquery(),
    ).select_from(c))).one()
    counts = {"all": int(stats[1] or 0), **{name: int(stats[2 + index] or 0) for index, name in enumerate(SEGMENTS)}}
    buyers = stats[11] or 0
    summary = {
        "customers": stats[7], "repeat": stats[8], "new_30d": stats[9],
        "repeat_rate": round(stats[8] / buyers * 100) if buyers else 0,
        "avg_spent": (Decimal(stats[10]) / buyers).quantize(Decimal("0.01")) if buyers else Decimal("0.00"),
    }
    cities = stats[12] or []
    return {"items": [dict(r) for r in rows], "total": int(stats[0] or 0), "counts": counts, "summary": summary, "cities": cities}


async def detail(db: AsyncSession, key: str):
    c = aggregate().subquery("c")
    row = (await db.execute(select(c).where(c.c.key == key))).mappings().first()
    if not row:
        return None
    orders = (await db.execute(select(Order).where(KEY == key).order_by(Order.created_at.desc()))).scalars().all()
    top = (await db.execute(
        select(OrderItem.product_title, func.sum(OrderItem.quantity).label("qty"), func.sum(OrderItem.line_total).label("spent"),
               func.max(OrderItem.image).label("image"))
        .join(Order, Order.id == OrderItem.order_id).where(KEY == key, LIVE)
        .group_by(OrderItem.product_title).order_by(func.sum(OrderItem.quantity).desc()).limit(5)
    )).mappings().all()
    addresses = list(dict.fromkeys(f"{o.address}, {o.city}" for o in orders))
    return {**dict(row), "orders": orders, "top_products": [dict(t) for t in top], "addresses": addresses[:5]}


def workbook(rows: list[dict], store_name: str, note: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Customers"
    ws["A1"], ws["A2"] = f"{store_name}: customers", note
    ws["A1"].font, ws["A2"].font = Font(bold=True, size=14, color="14183A"), Font(italic=True, size=9, color="6B6F8A")
    cols = [("Name", 22), ("Phone", 15), ("Email", 26), ("City", 14), ("Address", 34), ("Orders", 8), ("Cancelled", 10),
            ("Spent", 14), ("Average order", 14), ("Open orders", 11), ("To collect", 13), ("First order", 13), ("Last order", 13)]
    for i, (name, w) in enumerate(cols, 1):
        cell = ws.cell(row=4, column=i, value=name)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="14183A")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A5"
    tz, thin, money = timedelta(hours=5, minutes=45), Border(bottom=Side(style="thin", color="E3E5EE")), '"Rs." #,##0.00'
    r = 5
    for c in rows:
        live = c["live_orders"]
        vals = [c["name"], c["phone"], c["email"] or "", c["city"], c["address"], live, c["orders"] - live, c["spent"],
                (Decimal(c["spent"]) / live).quantize(Decimal("0.01")) if live else 0, c["open_orders"], c["to_collect"],
                (c["first_order"] + tz).date(), (c["last_order"] + tz).date()]
        for i, v in enumerate(vals, 1):
            ws.cell(row=r, column=i, value=v).border = thin
        for col in (8, 9, 11):
            ws.cell(row=r, column=col).number_format = money
        for col in (12, 13):
            ws.cell(row=r, column=col).number_format = "yyyy-mm-dd"
        r += 1
    if rows:
        ws.auto_filter.ref = f"A4:M{r - 1}"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
