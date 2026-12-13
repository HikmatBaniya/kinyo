"""Store analytics over a date range (Nepal calendar days), compared with the period just before it."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from io import BytesIO

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OrderItem, OrderStatus, PageView

TZ = "Asia/Kathmandu"
NPT = timezone(timedelta(hours=5, minutes=45))
REAL = Order.status != OrderStatus.cancelled
OPEN = (OrderStatus.pending, OrderStatus.confirmed, OrderStatus.out_for_delivery)
PHONE = func.regexp_replace(Order.phone, r"\D", "", "g")


def today() -> date:
    return datetime.now(timezone.utc).astimezone(NPT).date()


def _utc(d: date) -> datetime:
    """Start of a Nepal calendar day, as a UTC instant."""
    return datetime.combine(d, time.min, tzinfo=NPT).astimezone(timezone.utc)


def _bucket(col, unit: str):
    return func.date_trunc(unit, func.timezone(TZ, col))


def _delta(now: float, before: float) -> float | None:
    return None if not before else round((now - before) / before * 100, 1)


async def _totals(db: AsyncSession, start: datetime, end: datetime, include_product_viewers: bool = False) -> dict:
    orders = select(func.count()).select_from(Order).where(REAL, Order.created_at >= start, Order.created_at < end).scalar_subquery()
    sales = select(func.coalesce(func.sum(Order.total), 0)).where(REAL, Order.created_at >= start, Order.created_at < end).scalar_subquery()
    visits = select(func.count(distinct(PageView.visitor_id))).where(PageView.created_at >= start, PageView.created_at < end).scalar_subquery()
    product_views = select(func.count(distinct(PageView.visitor_id))).where(
        PageView.created_at >= start, PageView.created_at < end, PageView.path.like("/products/%")
    ).scalar_subquery()
    stmt = select(orders, sales, visits)
    if include_product_viewers:
        stmt = stmt.add_columns(product_views)
    o = (await db.execute(stmt)).one()
    order_count, sales_amount, visitors = int(o[0] or 0), float(o[1] or 0), int(o[2] or 0)
    orders, sales = order_count, sales_amount
    result = {
        "orders": orders, "sales": sales, "visitors": visitors,
        "avg_order": round(sales / orders, 2) if orders else 0,
        "conversion": round(min(orders / visitors * 100, 100), 1) if visitors else None,
    }
    if include_product_viewers:
        result["product_viewers"] = int(o[3] or 0)
    return result


async def _series(db: AsyncSession, first: date, last: date, unit: str) -> list[dict]:
    start, end = _utc(first), _utc(last + timedelta(days=1))
    ob, vb = _bucket(Order.created_at, unit), _bucket(PageView.created_at, unit)
    sales = select(ob.label("bucket"), func.count().label("orders"), func.coalesce(func.sum(Order.total), 0).label("sales")) \
        .where(REAL, Order.created_at >= start, Order.created_at < end).group_by(ob).subquery()
    visits = select(vb.label("bucket"), func.count(distinct(PageView.visitor_id)).label("visitors")) \
        .where(PageView.created_at >= start, PageView.created_at < end).group_by(vb).subquery()
    rows = (await db.execute(
        select(func.coalesce(sales.c.bucket, visits.c.bucket), sales.c.orders, sales.c.sales, visits.c.visitors)
        .select_from(sales.join(visits, sales.c.bucket == visits.c.bucket, full=True))
        .order_by(func.coalesce(sales.c.bucket, visits.c.bucket))
    )).all()
    grouped = {row[0].date(): (int(row[1] or 0), float(row[2] or 0), int(row[3] or 0)) for row in rows}
    out, d = [], first if unit == "day" else first - timedelta(days=first.weekday())
    step = timedelta(days=1 if unit == "day" else 7)
    while d <= last:
        n, amt, visitors = grouped.get(d, (0, 0.0, 0))
        out.append({"date": d.isoformat(), "orders": n, "sales": amt, "visitors": visitors})
        d += step
    return out


async def build(db: AsyncSession, days: int = 30, date_from: date | None = None, date_to: date | None = None) -> dict:
    last = min(date_to or today(), today())
    first = date_from or (last - timedelta(days=days - 1))
    if first > last:
        first, last = last, first
    span = (last - first).days + 1
    prev_last, prev_first = first - timedelta(days=1), first - timedelta(days=span)
    start, end = _utc(first), _utc(last + timedelta(days=1))
    pstart = _utc(prev_first)
    unit = "day" if span <= 120 else "week"

    cur, prev = await _totals(db, start, end, include_product_viewers=True), await _totals(db, pstart, start)
    series, series_prev = await _series(db, first, last, unit), await _series(db, prev_first, prev_last, unit)
    in_range = (Order.created_at >= start, Order.created_at < end)

    stats = (await db.execute(select(
        func.count().filter(Order.status == OrderStatus.pending),
        func.count().filter(Order.status == OrderStatus.confirmed),
        func.count().filter(Order.status == OrderStatus.out_for_delivery),
        func.count().filter(Order.status == OrderStatus.delivered),
        func.count().filter(Order.status == OrderStatus.cancelled),
        func.coalesce(func.sum(Order.total).filter(Order.status == OrderStatus.delivered), 0),
        func.coalesce(func.sum(Order.total).filter(Order.status.in_(OPEN)), 0),
    ).where(*in_range))).one()
    status = {s.value: int(stats[i]) for i, s in enumerate((OrderStatus.pending, OrderStatus.confirmed, OrderStatus.out_for_delivery, OrderStatus.delivered, OrderStatus.cancelled)) if stats[i]}
    collected, to_collect = stats[5], stats[6]
    units = await db.scalar(select(func.coalesce(func.sum(OrderItem.quantity), 0)).join(Order, Order.id == OrderItem.order_id).where(REAL, *in_range))

    top_products = [{"title": r[0], "units": int(r[1]), "revenue": float(r[2]), "orders": r[3], "image": r[4]} for r in (await db.execute(
        select(OrderItem.product_title, func.sum(OrderItem.quantity), func.sum(OrderItem.line_total), func.count(distinct(Order.id)), func.max(OrderItem.image))
        .join(Order, Order.id == OrderItem.order_id).where(REAL, *in_range)
        .group_by(OrderItem.product_title).order_by(func.sum(OrderItem.line_total).desc()).limit(8))).all()]
    cities = [{"city": r[0].title(), "orders": r[1], "sales": float(r[2])} for r in (await db.execute(
        select(func.lower(Order.city), func.count(), func.sum(Order.total)).where(REAL, *in_range)
        .group_by(func.lower(Order.city)).order_by(func.sum(Order.total).desc()).limit(8))).all()]
    top_pages = [{"path": r[0], "visitors": r[1]} for r in (await db.execute(
        select(PageView.path, func.count(distinct(PageView.visitor_id)))
        .where(PageView.created_at >= start, PageView.created_at < end, PageView.path.like("/products/%"))
        .group_by(PageView.path).order_by(func.count(distinct(PageView.visitor_id)).desc()).limit(8))).all()]

    # New vs returning: a buyer is new if their first order (ever) falls inside the range.
    firsts = select(PHONE.label("k"), func.min(Order.created_at).label("first")).where(REAL).group_by(PHONE).subquery()
    buyers = select(PHONE.label("k")).where(REAL, *in_range).distinct().subquery()
    nr = (await db.execute(
        select(func.count().filter(firsts.c.first >= start), func.count().filter(firsts.c.first < start))
        .select_from(buyers.join(firsts, firsts.c.k == buyers.c.k)))).one()

    # Funnel: storefront visitors → visitors who opened a product → orders.
    product_viewers = cur["product_viewers"]

    # When orders come in: weekday (0 = Monday) × hour, Nepal time.
    local = func.timezone(TZ, Order.created_at)
    heat = [{"dow": (int(r[0]) + 6) % 7, "hour": int(r[1]), "orders": r[2]} for r in (await db.execute(
        select(func.extract("dow", local), func.extract("hour", local), func.count()).where(REAL, *in_range)
        .group_by(func.extract("dow", local), func.extract("hour", local)))).all()]

    return {
        "days": span, "from": first.isoformat(), "to": last.isoformat(),
        "prev_from": prev_first.isoformat(), "prev_to": prev_last.isoformat(), "bucket": unit,
        "sales": cur["sales"], "orders": cur["orders"], "visitors": cur["visitors"],
        "avg_order": cur["avg_order"], "conversion": cur["conversion"], "units": int(units or 0),
        "collected": float(collected or 0), "to_collect": float(to_collect or 0),
        "previous": prev,
        "delta": {k: _delta(float(cur[k] or 0), float(prev[k] or 0)) for k in ("sales", "orders", "visitors", "avg_order", "conversion")},
        "series": series, "series_prev": series_prev, "status": status,
        "top_products": top_products, "top_cities": cities, "top_pages": top_pages,
        "customers": {"new": nr[0], "returning": nr[1]},
        "funnel": {"visitors": cur["visitors"], "product_viewers": product_viewers, "orders": cur["orders"]},
        "heatmap": heat,
    }


def workbook(a: dict, store_name: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    money = '"Rs." #,##0.00'

    def table(ws, row, headers, rows, money_cols=()):
        for i, h in enumerate(headers, 1):
            c = ws.cell(row=row, column=i, value=h)
            c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="14183A")
        for r in rows:
            row += 1
            for i, v in enumerate(r, 1):
                c = ws.cell(row=row, column=i, value=v)
                if i in money_cols:
                    c.number_format = money
        return row + 2

    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = f"{store_name}: analytics, {a['from']} to {a['to']}"
    ws["A1"].font = Font(bold=True, size=14, color="14183A")
    ws["A2"] = f"Compared with {a['prev_from']} to {a['prev_to']}"
    p = a["previous"]
    table(ws, 4, ["Metric", "This period", "Previous period", "Change %"], [
        ["Sales", a["sales"], p["sales"], a["delta"]["sales"]],
        ["Orders", a["orders"], p["orders"], a["delta"]["orders"]],
        ["Average order", a["avg_order"], p["avg_order"], a["delta"]["avg_order"]],
        ["Visitors", a["visitors"], p["visitors"], a["delta"]["visitors"]],
        ["Visitors who ordered %", a["conversion"], p["conversion"], a["delta"]["conversion"]],
        ["Units sold", a["units"], None, None],
        ["Cash collected", a["collected"], None, None],
        ["Still to collect", a["to_collect"], None, None],
        ["New customers", a["customers"]["new"], None, None],
        ["Returning customers", a["customers"]["returning"], None, None],
    ])
    for r in (5, 7, 11, 12):
        for col in (2, 3):
            ws.cell(row=r, column=col).number_format = money
    for col, w in zip("ABCD", (26, 16, 16, 11)):
        ws.column_dimensions[col].width = w

    d = wb.create_sheet("By day" if a["bucket"] == "day" else "By week")
    table(d, 1, ["Date", "Sales", "Orders", "Visitors"], [[s["date"], s["sales"], s["orders"], s["visitors"]] for s in a["series"]], money_cols=(2,))
    for col, w in zip("ABCD", (13, 14, 9, 10)):
        d.column_dimensions[col].width = w
    d.freeze_panes = "A2"

    t = wb.create_sheet("Products")
    table(t, 1, ["Product", "Units", "Orders", "Revenue"], [[x["title"], x["units"], x["orders"], x["revenue"]] for x in a["top_products"]], money_cols=(4,))
    c = wb.create_sheet("Cities")
    table(c, 1, ["City", "Orders", "Sales"], [[x["city"], x["orders"], x["sales"]] for x in a["top_cities"]], money_cols=(3,))
    for sh in (t, c):
        sh.column_dimensions["A"].width = 34
        for i in range(2, 5):
            sh.column_dimensions[get_column_letter(i)].width = 13
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def locations(db: AsyncSession, days: int = 30, date_from: date | None = None, date_to: date | None = None) -> dict:
    """Orders by province, district and city (Nepal), for the map. Cities are matched to districts by name."""
    from app.services import nepal

    last = min(date_to or today(), today())
    first = date_from or (last - timedelta(days=days - 1))
    if first > last:
        first, last = last, first
    start, end = _utc(first), _utc(last + timedelta(days=1))
    city = func.lower(func.trim(Order.city))
    rows = (await db.execute(
        select(city, func.count().filter(REAL), func.coalesce(func.sum(Order.total).filter(REAL), 0),
               func.count().filter(Order.status == OrderStatus.cancelled), func.count().filter(Order.status == OrderStatus.delivered),
               func.array_agg(distinct(PHONE)).filter(REAL))
        .where(Order.created_at >= start, Order.created_at < end).group_by(city)
    )).all()

    blank = lambda: {"orders": 0, "sales": 0.0, "cancelled": 0, "delivered": 0, "customers": set()}  # noqa: E731
    by_d, by_p, unknown, cities = {}, {}, blank(), []
    for c, n, amt, canc, deliv, phones in rows:
        d = nepal.district_for(c)
        p = nepal.province_for(d)
        for bucket in ([by_d.setdefault(d, blank()), by_p.setdefault(p, blank())] if d else [unknown]):
            bucket["orders"] += n; bucket["sales"] += float(amt); bucket["cancelled"] += canc; bucket["delivered"] += deliv
            bucket["customers"].update(phones or [])
        if n:
            cities.append({"city": (c or "").title() or "(blank)", "district": d, "province": nepal.PROVINCES.get(p) if p else None,
                           "orders": n, "sales": float(amt)})
    total_sales = sum(b["sales"] for b in by_p.values()) + unknown["sales"]

    def out(b: dict) -> dict:
        placed = b["orders"] + b["cancelled"]
        return {"orders": b["orders"], "sales": round(b["sales"], 2), "customers": len(b["customers"]),
                "avg_order": round(b["sales"] / b["orders"], 2) if b["orders"] else 0,
                "share": round(b["sales"] / total_sales * 100, 1) if total_sales else 0,
                "cancel_rate": round(b["cancelled"] / placed * 100, 1) if placed else None,
                "delivered": b["delivered"]}

    return {
        "from": first.isoformat(), "to": last.isoformat(),
        "provinces": sorted(({"code": p, "name": nepal.PROVINCES[p], **out(b)} for p, b in by_p.items()), key=lambda x: -x["sales"]),
        "districts": sorted(({"name": d, "province": nepal.DISTRICTS[d], **out(b)} for d, b in by_d.items()), key=lambda x: -x["sales"]),
        "cities": sorted(cities, key=lambda x: -x["sales"])[:50],
        "unknown": {**out(unknown), "examples": sorted({x["city"] for x in cities if not x["district"]})[:10]},
    }
