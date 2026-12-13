from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, require_roles, store_context
from app.core.database import get_db
from app.models import InventoryItem, Order, OrderStatus, PaymentStatus, Product, ProductStatus, Role
from app.schemas import OrderOut, StatusIn
from app.services import plans
from app.services import analytics, commerce
from app.services import redis_cache
from app.services import orders as svc

router = APIRouter(prefix="/store", tags=["orders"])


@router.get("/orders", response_model=list[OrderOut])
async def list_orders(
    status: OrderStatus | None = None, limit: int = 100,
    ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db),
):
    q = select(Order).order_by(Order.number.desc()).limit(min(limit, 200))
    if status:
        q = q.where(Order.status == status)
    return (await db.execute(q)).scalars().all()


class OrderFilters(BaseModel):
    q: str | None = Field(None, max_length=120)
    status: Literal["pending", "confirmed", "out_for_delivery", "delivered", "cancelled", "open"] | None = None
    payment: PaymentStatus | None = None
    city: str | None = Field(None, max_length=80)
    date_from: date | None = None
    date_to: date | None = None
    min_total: Decimal | None = Field(None, ge=0)
    max_total: Decimal | None = Field(None, ge=0)
    sort: Literal["newest", "oldest", "total_desc", "total_asc", "customer"] = "newest"

    def conds(self, with_status=True):
        d = self.model_dump(exclude={"sort"})
        return svc.conditions(**d, with_status=with_status)


class OrderPage(BaseModel):
    items: list[OrderOut]
    total: int
    counts: dict[str, int]
    to_collect: Decimal
    delivered_value: Decimal
    cities: list[str]


class BulkStatus(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=200)
    status: OrderStatus


@router.get("/orders/page", response_model=OrderPage)
async def order_page(
    f: OrderFilters = Depends(), page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
    ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db),
):
    conds = f.conds()
    rows = (await db.execute(svc.query(f.sort, conds).offset((page - 1) * size).limit(size))).scalars().all()
    return {"items": rows, **await svc.summary(db, f.conds(with_status=False), total_conds=conds), "cities": await svc.cities(db)}


@router.get("/orders/export")
async def export_orders(
    f: OrderFilters = Depends(), ids: list[UUID] | None = Query(None),
    ctx: StoreContext = Depends(require_roles(Role.owner, Role.manager)), db: AsyncSession = Depends(get_db),
    _: StoreContext = Depends(plans.require_feature("exports")),
):
    """Excel workbook of the orders matching the filters (or just `ids`), with an Orders and an Items sheet."""
    q = svc.query(f.sort, [Order.id.in_(ids)] if ids else f.conds()).limit(10000)
    rows = (await db.execute(q)).scalars().all()
    name = ctx.tenant.name
    parts = [f"{k.replace('_', ' ')}: {v}" for k, v in f.model_dump(exclude={"sort"}, exclude_none=True).items()]
    note = f"{len(rows)} orders · " + ("selected orders" if ids else ("; ".join(parts) or "all orders")) + \
        f" · exported {(datetime.now(UTC) + timedelta(hours=5, minutes=45)):%Y-%m-%d %H:%M} (Nepal time)"
    data = svc.workbook(rows, name, note)
    fname = f"{name}-orders-{datetime.now(UTC):%Y-%m-%d}.xlsx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=\"orders.xlsx\"; filename*=UTF-8''{quote(fname)}"})


@router.post("/orders/bulk-status")
async def bulk_status(body: BulkStatus, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """Moves each order that can make the step; reports the ones that can't instead of failing the batch."""
    orders = (await db.execute(select(Order).where(Order.id.in_(body.ids)).order_by(Order.number).with_for_update())).scalars().all()
    done, skipped = await commerce.change_status_many(db, orders, body.status)
    if done:
        redis_cache.defer_invalidation(db, ctx.tenant.id, "catalog")
    return {"updated": done, "skipped": skipped}


@router.get("/orders/{oid}", response_model=OrderOut)
async def get_order(oid: UUID, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    order = await db.get(Order, oid)
    if not order:
        raise HTTPException(404, "Order not found")
    return order


@router.post("/orders/{oid}/status", response_model=OrderOut)
async def set_status(oid: UUID, body: StatusIn, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    order = await db.get(Order, oid)
    if not order:
        raise HTTPException(404, "Order not found")
    result = await commerce.change_status(db, order, body.status)
    if body.status in (OrderStatus.cancelled, OrderStatus.delivered):
        redis_cache.defer_invalidation(db, ctx.tenant.id, "catalog")
    return result


@router.get("/overview")
async def overview(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    pending = select(func.count()).select_from(Order).where(Order.status == OrderStatus.pending).scalar_subquery()
    active = select(func.count()).select_from(Order).where(Order.status.in_([OrderStatus.confirmed, OrderStatus.out_for_delivery])).scalar_subquery()
    revenue = select(func.coalesce(func.sum(Order.total), 0)).where(Order.status == OrderStatus.delivered).scalar_subquery()
    published = select(func.count()).select_from(Product).where(Product.status == ProductStatus.published).scalar_subquery()
    drafts = select(func.count()).select_from(Product).where(Product.status == ProductStatus.draft).scalar_subquery()
    low = select(func.count()).select_from(InventoryItem).where(
        InventoryItem.track_inventory.is_(True), InventoryItem.on_hand - InventoryItem.reserved <= 3
    ).scalar_subquery()
    row = (await db.execute(select(pending, active, revenue, published, drafts, low))).one()
    return {"pending_orders": row[0], "open_orders": row[1], "revenue": row[2], "published": row[3], "drafts": row[4], "low_stock": row[5]}


@router.get("/analytics")
async def store_analytics(
    days: int = Query(30, ge=1, le=366), date_from: date | None = None, date_to: date | None = None,
    ctx: StoreContext = Depends(require_roles(Role.owner, Role.manager)), db: AsyncSession = Depends(get_db),
):
    """`days` back from today, or an explicit date range (Nepal calendar days, at most a year)."""
    if date_from and date_to and (date_to - date_from).days > 366:
        raise HTTPException(422, "Pick a range of a year or less")
    # the last 30 days are free; anything earlier needs full analytics
    if (date_from or analytics.today() - timedelta(days=days - 1)) < analytics.today() - timedelta(days=29):
        await plans.ensure_feature(db, ctx.tenant, "analytics_full")
    return await analytics.build(db, days, date_from, date_to)


@router.get("/analytics/locations")
async def analytics_locations(
    days: int = Query(30, ge=1, le=366), date_from: date | None = None, date_to: date | None = None,
    ctx: StoreContext = Depends(require_roles(Role.owner, Role.manager)), db: AsyncSession = Depends(get_db),
    _: StoreContext = Depends(plans.require_feature("analytics_full")),
):
    """Sales by province, district and city of Nepal. Part of Full analytics."""
    if date_from and date_to and (date_to - date_from).days > 366:
        raise HTTPException(422, "Pick a range of a year or less")
    return await analytics.locations(db, days, date_from, date_to)


@router.get("/analytics/export")
async def export_analytics(
    days: int = Query(30, ge=1, le=366), date_from: date | None = None, date_to: date | None = None,
    ctx: StoreContext = Depends(require_roles(Role.owner, Role.manager)), db: AsyncSession = Depends(get_db),
    _: StoreContext = Depends(plans.require_feature("exports")),
):
    a = await analytics.build(db, days, date_from, date_to)
    name = ctx.tenant.name
    fname = f"{name}-analytics-{a['from']}-to-{a['to']}.xlsx"
    return Response(analytics.workbook(a, name), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=\"analytics.xlsx\"; filename*=UTF-8''{quote(fname)}"})
