"""Cart pricing (proposal 3.4.2) and order placement with stock reservation (3.4.3)."""
import secrets
from collections import defaultdict
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Cart, CartItem, CartStatus, InventoryItem, Order, OrderItem, OrderStatus, PaymentStatus,
    Product, ProductStatus, ProductVariant, Tenant,
)
from app.schemas import CartLine, CartOut, CheckoutIn
from app.services import coupons

MAX_QTY = 99
UNTRACKED_CAP = 99


def new_token() -> str:
    return secrets.token_urlsafe(32)


async def get_cart(db: AsyncSession, token: str | None) -> Cart | None:
    if not token:
        return None
    return (
        await db.execute(select(Cart).where(Cart.token == token, Cart.status == CartStatus.open))
    ).scalar_one_or_none()


async def create_cart(db: AsyncSession, tenant_id) -> Cart:
    cart = Cart(tenant_id=tenant_id, token=new_token())
    db.add(cart)
    await db.flush()
    return cart


def available(v: ProductVariant) -> int | None:
    inv = v.inventory
    if inv is None or not inv.track_inventory:
        return None
    return max(inv.on_hand - inv.reserved, 0)


def shipping_for(tenant: Tenant, subtotal: Decimal, discount: Decimal = Decimal("0")) -> Decimal:
    """Delivery is charged on any non-empty cart, even when a coupon covers every item. Free delivery is
    judged on what the shopper pays for items, so a coupon can bring a cart back under the threshold."""
    if subtotal <= 0:
        return Decimal("0.00")
    if tenant.free_shipping_over is not None and subtotal - discount >= tenant.free_shipping_over:
        return Decimal("0.00")
    return Decimal(tenant.shipping_fee or 0)


async def _rows(db: AsyncSession, cart: Cart):
    return (
        await db.execute(
            select(CartItem, ProductVariant, Product)
            .join(ProductVariant, ProductVariant.id == CartItem.variant_id)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(CartItem.cart_id == cart.id)
            .order_by(CartItem.id)
        )
    ).all()


async def view(db: AsyncSession, tenant: Tenant, cart: Cart) -> CartOut:
    """Always recomputed from current variant prices; nothing is trusted from the client."""
    lines, subtotal, count = [], Decimal("0"), 0
    for item, v, p in await _rows(db, cart):
        avail = available(v)
        ok = p.status == ProductStatus.published and (avail is None or item.quantity <= avail)
        total = (v.price * item.quantity).quantize(Decimal("0.01"))
        subtotal += total
        count += item.quantity
        lines.append(CartLine(
            variant_id=v.id, product_title=p.title, product_slug=p.slug, variant_title=v.title,
            image=p.images[0] if p.images else None, unit_price=v.price, quantity=item.quantity,
            line_total=total, available=avail, ok=ok,
        ))
    discount, note, ok = Decimal("0.00"), None, True
    if cart.coupon_code:
        c = await coupons.find(db, cart.coupon_code)
        try:
            discount = coupons.check(c, subtotal)
            note = coupons.describe(c)
        except coupons.CouponError as e:  # kept on the cart so the shopper sees why, and can remove it
            note, ok = str(e), False
    ship = shipping_for(tenant, subtotal, discount)
    return CartOut(
        token=cart.token, lines=lines, subtotal=subtotal, discount=discount, shipping=ship,
        total=subtotal - discount + ship, free_shipping_over=tenant.free_shipping_over, count=count,
        coupon_code=cart.coupon_code, coupon_note=note, coupon_ok=ok,
    )


async def apply_coupon(db: AsyncSession, cart: Cart, code: str) -> None:
    code = coupons.normalize(code)
    rows = await _rows(db, cart)
    subtotal = sum((v.price * i.quantity for i, v, _ in rows), Decimal("0")).quantize(Decimal("0.01"))
    if not rows:
        raise HTTPException(422, "Add something to your cart first")
    try:
        coupons.check(await coupons.find(db, code), subtotal)
    except coupons.CouponError as e:
        raise HTTPException(422, str(e))
    cart.coupon_code = code


def remove_coupon(cart: Cart) -> None:
    cart.coupon_code = None


async def set_quantity(db: AsyncSession, cart: Cart, variant_id, qty: int) -> None:
    item = (
        await db.execute(select(CartItem).where(CartItem.cart_id == cart.id, CartItem.variant_id == variant_id))
    ).scalar_one_or_none()
    if qty == 0:
        if item:
            await db.delete(item)
        return
    row = (
        await db.execute(
            select(ProductVariant, Product)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(ProductVariant.id == variant_id, Product.status == ProductStatus.published)
        )
    ).first()
    if not row:
        raise HTTPException(404, "This product is not available")
    avail = available(row[0])
    if avail is not None and qty > avail:
        raise HTTPException(409, "Only 1 left in stock" if avail == 1 else f"Only {avail} left in stock" if avail else "Sold out")
    if item:
        item.quantity = qty
    else:
        db.add(CartItem(tenant_id=cart.tenant_id, cart_id=cart.id, variant_id=variant_id, quantity=qty))


async def place_order(db: AsyncSession, tenant: Tenant, cart: Cart, form: CheckoutIn) -> Order:
    rows = await _rows(db, cart)
    if not rows:
        raise HTTPException(422, "Your cart is empty")
    if form.payment_method == "cod" and tenant.payment_mode == "khalti":
        raise HTTPException(422, "This store accepts Khalti payments only")
    if form.payment_method == "khalti" and (tenant.payment_mode not in ("khalti", "both") or not tenant.khalti_enabled or not tenant.khalti_secret_encrypted):
        raise HTTPException(422, "This store does not accept Khalti payments")

    # Lock inventory rows in a stable order so two checkouts cannot sell the last unit twice.
    variant_ids = sorted(v.id for _, v, _ in rows)
    locked = {
        i.variant_id: i
        for i in (
            await db.execute(
                select(InventoryItem).where(InventoryItem.variant_id.in_(variant_ids))
                .order_by(InventoryItem.id).with_for_update()
            )
        ).scalars()
    }
    # refresh inventory objects that may have been loaded before the lock
    for inv in locked.values():
        await db.refresh(inv)

    conflicts = []
    for item, v, p in rows:
        inv = locked.get(v.id)
        left = None if inv is None or not inv.track_inventory else max(inv.on_hand - inv.reserved, 0)
        if p.status != ProductStatus.published or (left is not None and item.quantity > left):
            conflicts.append({"variant_id": str(v.id), "product": p.title, "available": 0 if left is None else left})
    if conflicts:
        raise HTTPException(409, {"message": "Some items are no longer available in the quantity you chose.", "lines": conflicts})

    subtotal = sum((v.price * i.quantity for i, v, _ in rows), Decimal("0")).quantize(Decimal("0.01"))
    discount, coupon = Decimal("0.00"), None
    if cart.coupon_code:
        coupon = await coupons.find(db, cart.coupon_code)
        try:
            discount = coupons.check(coupon, subtotal)
        except coupons.CouponError as e:  # never charge a different price than the shopper last saw
            raise HTTPException(409, {"message": f"{e}. Remove the code to continue.", "coupon": True})
        if not await coupons.redeem(db, coupon):
            raise HTTPException(409, {"message": "That code has been fully used. Remove the code to continue.", "coupon": True})
    ship = shipping_for(tenant, subtotal, discount)
    number = (await db.execute(
        text("update kinyo_tenants set order_seq = order_seq + 1 where id = :t returning order_seq"), {"t": tenant.id}
    )).scalar_one()

    order = Order(
        tenant_id=tenant.id, number=number, customer_name=form.name, phone=form.phone, email=form.email,
        address=form.address, city=form.city, notes=form.notes, subtotal=subtotal, discount=discount,
        coupon_code=coupon.code if coupon else None, shipping=ship, total=subtotal - discount + ship,
        payment_method=form.payment_method,
    )
    for item, v, p in rows:
        order.items.append(OrderItem(
            tenant_id=tenant.id, variant_id=v.id, product_title=p.title, variant_title=v.title, sku=v.sku,
            image=p.images[0] if p.images else None, unit_price=v.price, quantity=item.quantity,
            line_total=(v.price * item.quantity).quantize(Decimal("0.01")),
        ))
        inv = locked.get(v.id)
        if inv and inv.track_inventory:
            inv.reserved += item.quantity
    db.add(order)
    # An online initiation failure must leave the cart usable for retry or COD.
    if form.payment_method == "cod":
        cart.status = CartStatus.converted
    await db.flush()
    return order


TRANSITIONS = {
    OrderStatus.pending: {OrderStatus.confirmed, OrderStatus.cancelled},
    OrderStatus.confirmed: {OrderStatus.out_for_delivery, OrderStatus.cancelled},
    OrderStatus.out_for_delivery: {OrderStatus.delivered, OrderStatus.cancelled},
    OrderStatus.delivered: set(),
    OrderStatus.cancelled: set(),
}


async def change_status(db: AsyncSession, order: Order, new: OrderStatus) -> Order:
    if new not in TRANSITIONS[order.status]:
        raise HTTPException(409, f"An order that is {order.status.value.replace('_', ' ')} cannot become {new.value.replace('_', ' ')}")
    if new in (OrderStatus.cancelled, OrderStatus.delivered):
        ids = [i.variant_id for i in order.items if i.variant_id]
        invs = {
            i.variant_id: i
            for i in (
                await db.execute(select(InventoryItem).where(InventoryItem.variant_id.in_(ids)).order_by(InventoryItem.id).with_for_update())
            ).scalars()
        }
        for it in order.items:
            inv = invs.get(it.variant_id)
            if inv and inv.track_inventory:
                inv.reserved = max(inv.reserved - it.quantity, 0)
                if new == OrderStatus.delivered:
                    inv.on_hand = max(inv.on_hand - it.quantity, 0)
    if new == OrderStatus.delivered:
        order.payment_status = PaymentStatus.paid  # cash collected on delivery
    if new == OrderStatus.cancelled:
        await coupons.release(db, order.coupon_code)
    order.status = new
    await db.flush()
    return order


async def change_status_many(db: AsyncSession, orders: list[Order], new: OrderStatus) -> tuple[list[int], list[int]]:
    """Apply a bulk status change with one inventory read and one flush, not one per order."""
    eligible = [order for order in orders if new in TRANSITIONS[order.status]]
    skipped = [order.number for order in orders if order not in eligible]
    release: dict = defaultdict(int)
    if new in (OrderStatus.cancelled, OrderStatus.delivered):
        for order in eligible:
            for item in order.items:
                if item.variant_id:
                    release[item.variant_id] += item.quantity
        if release:
            inventory = (await db.execute(
                select(InventoryItem).where(InventoryItem.variant_id.in_(release)).order_by(InventoryItem.id).with_for_update()
            )).scalars().all()
            for item in inventory:
                if item.track_inventory:
                    quantity = release[item.variant_id]
                    item.reserved = max(item.reserved - quantity, 0)
                    if new == OrderStatus.delivered:
                        item.on_hand = max(item.on_hand - quantity, 0)
    for order in eligible:
        if new == OrderStatus.delivered:
            order.payment_status = PaymentStatus.paid
        order.status = new
    await db.flush()
    return [order.number for order in eligible], skipped
