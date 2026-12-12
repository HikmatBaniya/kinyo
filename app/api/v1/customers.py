from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, require_roles, store_context
from app.core.database import get_db
from app.models import Role
from app.schemas import OrderOut
from app.services import plans
from app.services import customers as svc

router = APIRouter(prefix="/store/customers", tags=["customers"])


class CustomerFilters(BaseModel):
    q: str | None = Field(None, max_length=120)
    city: str | None = Field(None, max_length=80)
    min_spent: Decimal | None = Field(None, ge=0)
    max_spent: Decimal | None = Field(None, ge=0)
    segment: Literal["repeat", "new", "open", "inactive", "one_time"] | None = None
    sort: Literal["recent", "spent", "orders", "name", "newest"] = "recent"


class CustomerOut(BaseModel):
    key: str
    name: str
    phone: str
    email: str | None
    city: str
    address: str
    orders: int
    live_orders: int
    open_orders: int
    spent: Decimal
    to_collect: Decimal
    first_order: datetime
    last_order: datetime


class CustomerPage(BaseModel):
    items: list[CustomerOut]
    total: int
    counts: dict[str, int]
    summary: dict
    cities: list[str]


class TopProduct(BaseModel):
    product_title: str
    qty: int
    spent: Decimal
    image: str | None


class CustomerDetail(CustomerOut):
    orders_list: list[OrderOut]
    top_products: list[TopProduct]
    addresses: list[str]


@router.get("", response_model=CustomerPage)
async def list_customers(
    f: CustomerFilters = Depends(), page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
    ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db),
):
    return await svc.page(db, offset=(page - 1) * size, limit=size, **f.model_dump())


@router.get("/export")
async def export_customers(
    f: CustomerFilters = Depends(),
    ctx: StoreContext = Depends(require_roles(Role.owner, Role.manager)), db: AsyncSession = Depends(get_db),
    _: StoreContext = Depends(plans.require_feature("exports")),
):
    data = await svc.page(db, offset=0, limit=20000, **f.model_dump())
    parts = [f"{k.replace('_', ' ')}: {v}" for k, v in f.model_dump(exclude={"sort"}, exclude_none=True).items()]
    now = datetime.now(UTC) + timedelta(hours=5, minutes=45)
    note = f"{data['total']} customers · {'; '.join(parts) or 'all customers'} · exported {now:%Y-%m-%d %H:%M} (Nepal time)"
    name = ctx.tenant.name
    fname = f"{name}-customers-{now:%Y-%m-%d}.xlsx"
    return Response(svc.workbook(data["items"], name, note), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=\"customers.xlsx\"; filename*=UTF-8''{quote(fname)}"})


@router.get("/{key}", response_model=CustomerDetail)
async def get_customer(key: str, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    if not key.isdigit() or len(key) > 20:
        raise HTTPException(404, "Customer not found")
    d = await svc.detail(db, key)
    if not d:
        raise HTTPException(404, "Customer not found")
    d["orders_list"] = d.pop("orders_list", None) or d["orders"]
    d["orders"] = len(d["orders_list"])
    return d
