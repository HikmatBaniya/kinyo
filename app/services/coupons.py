"""Discount codes: validation, the discount amount, and counting redemptions."""
import re
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Coupon

CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{2,31}$")
TWO = Decimal("0.01")


class CouponError(Exception):
    """A shopper-facing reason the code cannot be used right now."""


def normalize(code: str | None) -> str:
    return re.sub(r"\s+", "", code or "").upper()


def money(v: Decimal) -> str:
    v = Decimal(v)
    return f"Rs {v:,.0f}" if v == v.to_integral() else f"Rs {v:,.2f}"


def describe(c: Coupon) -> str:
    if c.kind == "percent":
        cap = f", up to {money(c.max_discount)}" if c.max_discount else ""
        return f"{c.value.normalize():f}% off{cap}"
    return f"{money(c.value)} off"


def amount(c: Coupon, subtotal: Decimal) -> Decimal:
    """The discount for this subtotal. Never more than the subtotal; shipping is not discounted."""
    if c.kind == "percent":
        d = (subtotal * c.value / 100).quantize(TWO, ROUND_HALF_UP)
        if c.max_discount is not None:
            d = min(d, c.max_discount)
    else:
        d = c.value
    return max(min(d, subtotal), Decimal("0.00")).quantize(TWO)


def check(c: Coupon | None, subtotal: Decimal, now: datetime | None = None) -> Decimal:
    """Returns the discount, or raises CouponError saying why the code does not work."""
    now = now or datetime.now(timezone.utc)
    if c is None or not c.active:
        raise CouponError("That code is not valid")
    if c.starts_at and now < c.starts_at:
        raise CouponError("That code is not active yet")
    if c.expires_at and now >= c.expires_at:
        raise CouponError("That code has expired")
    if c.usage_limit is not None and c.used_count >= c.usage_limit:
        raise CouponError("That code has been fully used")
    if c.min_subtotal is not None and subtotal < c.min_subtotal:
        raise CouponError(f"Spend {money(c.min_subtotal)} or more to use this code")
    d = amount(c, subtotal)
    if d <= 0:
        raise CouponError("That code does not apply to your cart")
    return d


async def find(db: AsyncSession, code: str | None) -> Coupon | None:
    code = normalize(code)
    if not code:
        return None
    return (await db.execute(select(Coupon).where(Coupon.code == code))).scalar_one_or_none()


async def redeem(db: AsyncSession, c: Coupon) -> bool:
    """Counts one use. The limit is checked in the UPDATE itself, so two checkouts cannot both take the last use."""
    q = update(Coupon).where(Coupon.id == c.id, (Coupon.usage_limit.is_(None)) | (Coupon.used_count < Coupon.usage_limit))
    res = await db.execute(q.values(used_count=Coupon.used_count + 1))
    return res.rowcount == 1


async def release(db: AsyncSession, code: str | None) -> None:
    """A cancelled order gives its use back."""
    if code:
        await db.execute(update(Coupon).where(Coupon.code == code, Coupon.used_count > 0).values(used_count=Coupon.used_count - 1))
