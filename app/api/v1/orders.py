from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, require_roles, store_context
from app.core.database import get_db
from app.models import InventoryItem, Order, OrderStatus, Product, ProductStatus, Role
from app.schemas import OrderOut, StatusIn
from app.services import analytics, commerce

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


@router.post("/orders/{oid}/status", response_model=OrderOut)
async def set_status(oid: UUID, body: StatusIn, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    order = await db.get(Order, oid)
    if not order:
        raise HTTPException(404, "Order not found")
    return await commerce.change_status(db, order, body.status)


@router.get("/overview")
async def overview(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    count = lambda q: db.scalar(q)  # noqa: E731
    pending = await count(select(func.count()).select_from(Order).where(Order.status == OrderStatus.pending))
    active = await count(select(func.count()).select_from(Order).where(Order.status.in_([OrderStatus.confirmed, OrderStatus.out_for_delivery])))
    revenue = await count(select(func.coalesce(func.sum(Order.total), 0)).where(Order.status == OrderStatus.delivered))
    published = await count(select(func.count()).select_from(Product).where(Product.status == ProductStatus.published))
    drafts = await count(select(func.count()).select_from(Product).where(Product.status == ProductStatus.draft))
    low = await count(select(func.count()).select_from(InventoryItem).where(
        InventoryItem.track_inventory.is_(True), InventoryItem.on_hand - InventoryItem.reserved <= 3))
    return {"pending_orders": pending, "open_orders": active, "revenue": revenue, "published": published, "drafts": drafts, "low_stock": low}


@router.get("/analytics")
async def store_analytics(
    days: int = Query(30, ge=7, le=365),
    ctx: StoreContext = Depends(require_roles(Role.owner, Role.manager)), db: AsyncSession = Depends(get_db),
):
    return await analytics.build(db, days)
