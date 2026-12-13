"""Order listing for the dashboard: filters, sorting, paging, per-status counts and the Excel export."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import BytesIO

from sqlalchemy import Select, and_, cast, func, or_, select, String
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OrderItem, OrderStatus, PaymentStatus

BS = "\\"
SORTS = {
    "newest": (Order.created_at.desc(), Order.number.desc()),
    "oldest": (Order.created_at.asc(), Order.number.asc()),
    "total_desc": (Order.total.desc(), Order.number.desc()),
    "total_asc": (Order.total.asc(), Order.number.desc()),
    "customer": (func.lower(Order.customer_name).asc(), Order.number.desc()),
}
OPEN = (OrderStatus.pending, OrderStatus.confirmed, OrderStatus.out_for_delivery)
LABEL = {"pending": "New", "confirmed": "Confirmed", "out_for_delivery": "Out for delivery", "delivered": "Delivered", "cancelled": "Cancelled"}


def _like(t: str) -> str:
    return "%" + t.replace(BS, BS * 2).replace("%", BS + "%").replace("_", BS + "_") + "%"


def search_clause(q: str | None):
    """Every word must match the customer, phone, email, city, address, order number or an item's title/SKU."""
    terms = [t for t in (q or "").replace("#", " ").split() if t][:6]
    if not terms:
        return None
    parts = []
    for t in terms:
        like = _like(t)
        item = select(OrderItem.id).where(OrderItem.order_id == Order.id, or_(
            OrderItem.product_title.ilike(like, escape=BS), OrderItem.sku.ilike(like, escape=BS))).exists()
        parts.append(or_(
            Order.customer_name.ilike(like, escape=BS), Order.phone.ilike(like, escape=BS),
            Order.email.ilike(like, escape=BS), Order.city.ilike(like, escape=BS),
            Order.address.ilike(like, escape=BS), cast(Order.number, String).ilike(like, escape=BS), item,
        ))
    return and_(*parts)


def conditions(*, q=None, status: str | None = None, payment: PaymentStatus | None = None, city: str | None = None,
               date_from: date | None = None, date_to: date | None = None,
               min_total: Decimal | None = None, max_total: Decimal | None = None, with_status=True):
    """status: a single OrderStatus value, 'open' (not yet delivered or cancelled), or None for all."""
    c = []
    if (s := search_clause(q)) is not None:
        c.append(s)
    if with_status and status:
        c.append(Order.status.in_(OPEN) if status == "open" else Order.status == OrderStatus(status))
    if payment:
        c.append(Order.payment_status == payment)
    if city:
        c.append(func.lower(Order.city) == city.strip().lower())
    # Dates are store-local calendar days; the shop runs on Nepal time (UTC+5:45).
    tz = timedelta(hours=5, minutes=45)
    if date_from:
        c.append(Order.created_at >= datetime.combine(date_from, time.min) - tz)
    if date_to:
        c.append(Order.created_at < datetime.combine(date_to + timedelta(days=1), time.min) - tz)
    if min_total is not None:
        c.append(Order.total >= min_total)
    if max_total is not None:
        c.append(Order.total <= max_total)
    return c


def query(sort: str, conds) -> Select:
    return select(Order).where(*conds).order_by(*SORTS.get(sort, SORTS["newest"]))


async def summary(db: AsyncSession, conds_without_status, total_conds=None) -> dict:
    """Counts per status (under the other filters), plus totals for the tabs and the header."""
    statuses = tuple(OrderStatus)
    total = select(func.count()).select_from(Order).where(*(total_conds if total_conds is not None else conds_without_status)).scalar_subquery()
    stats = (await db.execute(select(
        *(func.count().filter(Order.status == status) for status in statuses),
        func.coalesce(func.sum(Order.total).filter(Order.status.in_(OPEN)), 0),
        func.coalesce(func.sum(Order.total).filter(Order.status == OrderStatus.delivered), 0),
        total,
    ).where(*conds_without_status))).one()
    counts = {status.value: int(stats[index] or 0) for index, status in enumerate(statuses)}
    counts["all"] = sum(counts[s.value] for s in OrderStatus)
    counts["open"] = sum(counts[s.value] for s in OPEN)
    return {
        "counts": counts,
        "to_collect": Decimal(stats[len(statuses)] or 0),
        "delivered_value": Decimal(stats[len(statuses) + 1] or 0),
        "total": int(stats[len(statuses) + 2] or 0),
    }


async def cities(db: AsyncSession) -> list[str]:
    rows = await db.scalars(select(Order.city).group_by(Order.city).order_by(func.count().desc()).limit(50))
    return [c for c in rows if c]


def workbook(orders: list[Order], store_name: str, filters_text: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ink, head_fill = "14183A", PatternFill("solid", fgColor="14183A")
    thin = Border(bottom=Side(style="thin", color="E3E5EE"))
    money = '"Rs." #,##0.00'

    def sheet_header(ws, cols, title):
        ws["A1"] = title
        ws["A1"].font = Font(bold=True, size=14, color=ink)
        ws["A2"] = filters_text
        ws["A2"].font = Font(italic=True, size=9, color="6B6F8A")
        for i, (name, width) in enumerate(cols, 1):
            c = ws.cell(row=4, column=i, value=name)
            c.font, c.fill = Font(bold=True, color="FFFFFF"), head_fill
            c.alignment = Alignment(vertical="center")
            ws.column_dimensions[get_column_letter(i)].width = width
        ws.row_dimensions[4].height = 22
        ws.freeze_panes = "A5"

    ws = wb.active
    ws.title = "Orders"
    cols = [("Order", 9), ("Placed", 18), ("Status", 17), ("Payment", 11), ("Customer", 22), ("Phone", 15),
            ("Email", 26), ("City", 14), ("Address", 34), ("Items", 7), ("Products", 44), ("Subtotal", 13),
            ("Delivery", 11), ("Discount", 11), ("Total", 13), ("Coupon", 14), ("Notes", 30)]
    sheet_header(ws, cols, f"{store_name}: orders")
    tz = timedelta(hours=5, minutes=45)
    r = 5
    for o in orders:
        vals = [o.number, (o.created_at + tz).replace(tzinfo=None), LABEL[o.status.value],
                "Paid" if o.payment_status == PaymentStatus.paid else "Unpaid", o.customer_name, o.phone, o.email or "",
                o.city, o.address, sum(i.quantity for i in o.items),
                "; ".join(f"{i.quantity} × {i.product_title}" + ("" if i.variant_title == "Default" else f" ({i.variant_title})") for i in o.items),
                o.subtotal, o.shipping, o.discount, o.total, o.coupon_code or "", o.notes]
        for i, v in enumerate(vals, 1):
            c = ws.cell(row=r, column=i, value=v)
            c.border = thin
        ws.cell(row=r, column=1).number_format = '"#"0'
        ws.cell(row=r, column=2).number_format = "yyyy-mm-dd hh:mm"
        for col in (12, 13, 14, 15):
            ws.cell(row=r, column=col).number_format = money
        r += 1
    if orders:
        ws.cell(row=r, column=11, value="Total").font = Font(bold=True)
        for col in (12, 13, 14, 15):
            L = get_column_letter(col)
            c = ws.cell(row=r, column=col, value=f"=SUM({L}5:{L}{r - 1})")
            c.font, c.number_format = Font(bold=True), money
        ws.auto_filter.ref = f"A4:{get_column_letter(len(cols))}{r - 1}"

    items = wb.create_sheet("Items")
    icols = [("Order", 9), ("Placed", 18), ("Status", 17), ("Customer", 22), ("Product", 34), ("Variant", 16),
             ("SKU", 16), ("Qty", 7), ("Unit price", 13), ("Line total", 13)]
    sheet_header(items, icols, f"{store_name}: order items")
    r = 5
    for o in orders:
        for it in o.items:
            vals = [o.number, (o.created_at + tz).replace(tzinfo=None), LABEL[o.status.value], o.customer_name,
                    it.product_title, it.variant_title, it.sku, it.quantity, it.unit_price, it.line_total]
            for i, v in enumerate(vals, 1):
                items.cell(row=r, column=i, value=v).border = thin
            items.cell(row=r, column=1).number_format = '"#"0'
            items.cell(row=r, column=2).number_format = "yyyy-mm-dd hh:mm"
            items.cell(row=r, column=9).number_format = money
            items.cell(row=r, column=10).number_format = money
            r += 1
    if r > 5:
        items.auto_filter.ref = f"A4:J{r - 1}"

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
