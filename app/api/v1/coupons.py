"""Seller-side coupon management. Everyone on the team can see the codes; owners and managers change them."""
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, require_roles, store_context
from app.core.database import get_db
from app.models import Coupon, Role
from app.schemas import ORM
from app.services import coupons as svc

router = APIRouter(prefix="/store/coupons", tags=["coupons"])
MANAGE = (Role.owner, Role.manager)


class CouponIn(BaseModel):
    code: str = Field(min_length=3, max_length=32)
    kind: Literal["percent", "fixed"]
    value: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    max_discount: Decimal | None = Field(None, gt=0, max_digits=12, decimal_places=2)
    min_subtotal: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    usage_limit: int | None = Field(None, ge=1, le=1_000_000)
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    active: bool = True

    @field_validator("code")
    @classmethod
    def _code(cls, v):
        v = svc.normalize(v)
        if not svc.CODE_RE.fullmatch(v):
            raise ValueError("Use 3 to 32 letters, numbers, dashes or underscores")
        return v

    @model_validator(mode="after")
    def _sane(self):
        if self.kind == "percent" and self.value > 100:
            raise ValueError("A percentage cannot be more than 100")
        if self.kind == "fixed":
            self.max_discount = None  # the cap only means something for percentages
        if self.starts_at and self.expires_at and self.expires_at <= self.starts_at:
            raise ValueError("The end date must be after the start date")
        return self


class CouponPatch(BaseModel):
    """Everything but the code can change; edits to an existing code never touch past orders."""
    kind: Literal["percent", "fixed"] | None = None
    value: Decimal | None = Field(None, gt=0, max_digits=12, decimal_places=2)
    max_discount: Decimal | None = Field(None, gt=0, max_digits=12, decimal_places=2)
    min_subtotal: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    usage_limit: int | None = Field(None, ge=1, le=1_000_000)
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    active: bool | None = None


class CouponOut(ORM):
    id: UUID
    code: str
    kind: str
    value: Decimal
    max_discount: Decimal | None
    min_subtotal: Decimal | None
    usage_limit: int | None
    used_count: int
    starts_at: datetime | None
    expires_at: datetime | None
    active: bool
    status: str = "active"  # active | paused | scheduled | expired | used_up
    summary: str = ""
    created_at: datetime


def out(c: Coupon) -> CouponOut:
    now = datetime.now(c.created_at.tzinfo)
    if not c.active:
        status = "paused"
    elif c.expires_at and now >= c.expires_at:
        status = "expired"
    elif c.usage_limit is not None and c.used_count >= c.usage_limit:
        status = "used_up"
    elif c.starts_at and now < c.starts_at:
        status = "scheduled"
    else:
        status = "active"
    o = CouponOut.model_validate(c)
    o.status, o.summary = status, svc.describe(c)
    return o


async def _get(db: AsyncSession, id: UUID) -> Coupon:
    c = await db.get(Coupon, id)
    if not c:
        raise HTTPException(404, "Coupon not found")
    return c


@router.get("", response_model=list[CouponOut])
async def list_coupons(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Coupon).order_by(Coupon.created_at.desc()))).scalars().all()
    return [out(c) for c in rows]


@router.post("", response_model=CouponOut, status_code=201)
async def create(body: CouponIn, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    if await svc.find(db, body.code):
        raise HTTPException(409, "You already have a coupon with that code")
    c = Coupon(tenant_id=ctx.tenant.id, **body.model_dump())
    db.add(c)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "You already have a coupon with that code")
    await db.refresh(c)
    return out(c)


@router.patch("/{id}", response_model=CouponOut)
async def update(id: UUID, body: CouponPatch, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    c = await _get(db, id)
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is None and k in ("kind", "value", "active"):
            continue
        setattr(c, k, v)
    if c.kind == "percent" and c.value > 100:
        raise HTTPException(422, "A percentage cannot be more than 100")
    if c.kind == "fixed":
        c.max_discount = None
    if c.starts_at and c.expires_at and c.expires_at <= c.starts_at:
        raise HTTPException(422, "The end date must be after the start date")
    await db.flush()
    await db.refresh(c)
    return out(c)


@router.delete("/{id}", status_code=204)
async def delete(id: UUID, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    """Orders keep the code they used, so deleting a coupon never changes an order."""
    await db.delete(await _get(db, id))
