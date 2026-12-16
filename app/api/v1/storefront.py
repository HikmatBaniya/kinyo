import re
from decimal import Decimal
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import joinedload, load_only, noload, selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import storefront_tenant
from app.core.config import get_settings
from app.core.database import get_db
from app.core.ratelimit import enforce
from app.core.security import read_preview_token
from app.core.tenancy import bypass_rls, set_tenant
from app.models import Collection, InventoryItem, Order, PageView, Product, ProductStatus, ProductVariant, Tenant
from app.schemas import TrackIn, CartItemIn, CartOut, CheckoutIn, CouponCodeIn, FacetsOut, PublicCollectionOut, OrderOut, ProductOut, PublicStore, StorefrontCardOut
from app.services import catalog as catalog_svc
from app.services import commerce
from app.services import discord as discord_svc
from app.services import pages as pages_svc
from app.services import tenants as tenant_svc
from app.services import redis_cache

router = APIRouter(prefix="/public", tags=["storefront"])


@router.get("/resolve")
async def resolve(host: str, db: AsyncSession = Depends(get_db)):
    """Used by the Next.js middleware to route a request by Host header."""
    async with bypass_rls(db):
        r = await tenant_svc.resolve_host(db, host)
    return {"kind": r.kind, "store": PublicStore.model_validate(r.tenant) if r.tenant else None}


@router.get("/store", response_model=PublicStore)
async def store(
    request: Request, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db), x_page_draft: str | None = Header(None),
):
    """The store with its site styles applied (the editor's draft styles with a valid preview token for this store)."""
    editor = await pages_svc.editor_on(db, t)
    draft = editor and bool(x_page_draft) and read_preview_token(x_page_draft) == t.id
    cache_key = ("store:" if editor else "store-plain:") + request.url.path  # an expired plan switches at once
    cached = await redis_cache.get_json(t.id, "site", cache_key) if not draft else None
    if cached and cached.hit:
        return cached.value
    if not editor:  # no site editor on this plan: the brand settings alone, no site styles
        doc = pages_svc.default_doc("layout")
    else:
        doc = await (pages_svc.draft_doc if draft else pages_svc.published_doc)(db, t.id, "layout")
    out = PublicStore.model_validate(t)
    out.theme = pages_svc.styled_theme(out.theme or {}, doc)
    if not draft and cached:
        await redis_cache.set_json(t.id, "site", cache_key, out, 900, cached.generation)
    return out


class Filters:
    """Shared by /products and /facets so the count always matches the list."""
    def __init__(
        self, q: str | None = None, collection: str | None = None,
        min_price: Decimal | None = Query(None, ge=0), max_price: Decimal | None = Query(None, ge=0),
        in_stock: bool = False, on_sale: bool = False,
        slugs: str | None = Query(None, description="Comma-separated product slugs (the wishlist)", max_length=3000),
    ):
        wanted = [x for x in (slugs or "").split(",") if x.strip()][:60] if slugs is not None else None
        self.stmt = catalog_svc.storefront_query(q, collection, min_price, max_price, in_stock, on_sale, wanted)


@router.get("/products", response_model=list[ProductOut])
async def products(
    request: Request, f: Filters = Depends(), sort: str = Query("featured", pattern="^(featured|newest|price_asc|price_desc)$"),
    limit: int = Query(24, le=100), offset: int = 0,
    t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db),
):
    key = "products:" + str(request.url.query)
    cached = await redis_cache.get_json(t.id, "catalog", key)
    if cached.hit:
        return cached.value
    stmt = catalog_svc.apply_sort(f.stmt, sort).limit(limit).offset(offset)
    result = [ProductOut.from_product(p, private=False) for p in (await db.execute(stmt)).scalars().all()]
    await redis_cache.set_json(t.id, "catalog", key, result, 300, cached.generation)
    return result


@router.get("/products/cards", response_model=list[StorefrontCardOut])
async def product_cards(
    request: Request, f: Filters = Depends(), sort: str = Query("featured", pattern="^(featured|newest|price_asc|price_desc)$"),
    limit: int = Query(24, le=100), offset: int = 0,
    t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db),
):
    """A compact list payload for grids; product descriptions and editing fields stay off the hot path."""
    key = "product_cards:" + str(request.url.query)
    cached = await redis_cache.get_json(t.id, "catalog", key)
    if cached.hit:
        return cached.value
    stmt = catalog_svc.apply_sort(f.stmt, sort).limit(limit).offset(offset).options(
        load_only(Product.id, Product.title, Product.slug, Product.images),
        noload(Product.collections),
        selectinload(Product.variants).load_only(ProductVariant.id, ProductVariant.product_id, ProductVariant.price),
        selectinload(Product.variants).joinedload(ProductVariant.inventory).load_only(
            InventoryItem.variant_id, InventoryItem.on_hand, InventoryItem.reserved, InventoryItem.track_inventory,
        ),
    )
    result = [StorefrontCardOut.from_product(p) for p in (await db.execute(stmt)).scalars().all()]
    await redis_cache.set_json(t.id, "catalog", key, result, 300, cached.generation)
    return result


@router.get("/facets", response_model=FacetsOut)
async def facets(request: Request, f: Filters = Depends(), t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    key = "facets:" + str(request.url.query)
    cached = await redis_cache.get_json(t.id, "catalog", key)
    if cached.hit:
        return cached.value
    result = await catalog_svc.storefront_facets(db, f.stmt)
    await redis_cache.set_json(t.id, "catalog", key, result, 120, cached.generation)
    return result


@router.get("/products/{slug}", response_model=ProductOut)
async def product(slug: str, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    key = "product:" + slug
    cached = await redis_cache.get_json(t.id, "catalog", key)
    if cached.hit:
        return cached.value
    p = (
        await db.execute(select(Product).where(Product.slug == slug, Product.status == ProductStatus.published))
    ).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    result = ProductOut.from_product(p, private=False)
    await redis_cache.set_json(t.id, "catalog", key, result, 300, cached.generation)
    return result


@router.get("/collections", response_model=list[PublicCollectionOut])
async def collections(t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    cached = await redis_cache.get_json(t.id, "catalog", "collections")
    if cached.hit:
        return cached.value
    rows = (await db.execute(select(Collection).order_by(Collection.title))).scalars().all()
    result = [PublicCollectionOut(id=c.id, title=c.title, slug=c.slug) for c in rows]
    await redis_cache.set_json(t.id, "catalog", "collections", result, 1800, cached.generation)
    return result


# ---- cart & checkout (guest carts are identified by an unguessable token) ----
async def _cart(db, token):
    cart = await commerce.get_cart(db, token)
    if not cart:
        raise HTTPException(404, "Cart not found")
    return cart


@router.post("/cart", response_model=CartOut, status_code=201)
async def new_cart(request: Request, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    await enforce(request, "cart-new", 30, 600)
    return await commerce.view(db, t, await commerce.create_cart(db, t.id))


@router.get("/cart", response_model=CartOut)
async def get_cart(x_cart_token: str | None = Header(None), t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    return await commerce.view(db, t, await _cart(db, x_cart_token))


@router.put("/cart/items", response_model=CartOut)
async def put_item(body: CartItemIn, x_cart_token: str | None = Header(None), t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    cart = await _cart(db, x_cart_token)
    await commerce.set_quantity(db, cart, body.variant_id, body.quantity)
    await db.flush()
    return await commerce.view(db, t, cart)


@router.put("/cart/coupon", response_model=CartOut)
async def put_coupon(body: CouponCodeIn, x_cart_token: str | None = Header(None), t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    cart = await _cart(db, x_cart_token)
    await commerce.apply_coupon(db, cart, body.code)
    await db.flush()
    return await commerce.view(db, t, cart)


@router.delete("/cart/coupon", response_model=CartOut)
async def delete_coupon(x_cart_token: str | None = Header(None), t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    cart = await _cart(db, x_cart_token)
    commerce.remove_coupon(cart)
    await db.flush()
    return await commerce.view(db, t, cart)


@router.post("/checkout", status_code=201)
async def checkout(body: CheckoutIn, request: Request, background_tasks: BackgroundTasks, x_cart_token: str | None = Header(None), t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    await enforce(request, "checkout", 20, 600)
    cart = await _cart(db, x_cart_token)
    order = await commerce.place_order(db, t, cart, body)
    redis_cache.defer_invalidation(db, t.id, "catalog")
    if body.payment_method == "khalti":
        from app.services import store_payments
        try:
            await store_payments.start(db, t, order)
        except Exception:
            system_hook = discord_svc.encrypted_webhook(t, "system_alerts")
            if system_hook:
                await discord_svc.send_system_alert(system_hook, t.name, "Online checkout could not start", f"Khalti checkout failed for order #{order.number}.")
            await db.rollback()
            raise
        cart.status = "converted"
        await db.flush()
    order_hook = discord_svc.encrypted_webhook(t, "orders")
    if order_hook:
        background_tasks.add_task(discord_svc.send_order, order_hook, t.name, order.number, str(order.total), order.payment_method)
    return {"number": order.number, "total": order.total, "discount": order.discount, "payment_method": order.payment_method,
            "checkout_url": order.payment_checkout_url}


@router.get("/orders/{number}/payment")
async def order_payment(number: int, phone: str, request: Request, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    """Verify an online order payment using the order number and checkout phone."""
    await enforce(request, "order-lookup", 60, 600)
    order = (await db.execute(select(Order).where(Order.number == number))).scalar_one_or_none()
    if not order or re.sub(r"\D", "", order.phone)[-9:] != re.sub(r"\D", "", phone)[-9:]:
        raise HTTPException(404, "No order matches that number and phone")
    return {"payment_status": order.payment_status, "payment_method": order.payment_method}


@router.post("/orders/{number}/payment/checkout")
async def retry_order_payment(number: int, phone: str, request: Request, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    """Create a fresh Khalti checkout after a customer cancelled or left the previous attempt."""
    await enforce(request, "order-lookup", 60, 600)
    order = (await db.execute(select(Order).where(Order.number == number))).scalar_one_or_none()
    if not order or re.sub(r"\D", "", order.phone)[-9:] != re.sub(r"\D", "", phone)[-9:]:
        raise HTTPException(404, "No order matches that number and phone")
    if order.payment_status.value == "paid":
        raise HTTPException(409, "This order is already paid")
    if order.status.value == "cancelled":
        raise HTTPException(409, "This order was cancelled. Contact the store to place it again.")
    if order.payment_method != "khalti" or t.payment_mode not in ("khalti", "both") or not t.khalti_enabled:
        raise HTTPException(409, "Khalti payments are not available for this order")
    from app.services import store_payments
    try:
        await store_payments.start(db, t, order)
    except HTTPException:
        system_hook = discord_svc.encrypted_webhook(t, "system_alerts")
        if system_hook:
            await discord_svc.send_system_alert(system_hook, t.name, "Online checkout could not start", f"Khalti checkout retry failed for order #{order.number}.")
        raise
    return {"checkout_url": order.payment_checkout_url}


@router.get("/payments/khalti/return")
async def khalti_return(order: int, store: str, request: Request, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    """Khalti browser return: locate the tenant order, verify directly with Khalti, then return to its storefront."""
    from app.services import store_payments
    from fastapi.responses import RedirectResponse
    from app.core.config import get_settings

    async with bypass_rls(db):
        tenant = (await db.execute(select(Tenant).where(Tenant.slug == store))).scalar_one_or_none()
    if not tenant or tenant.status.value != "active":
        raise HTTPException(404, "Store not found")
    await set_tenant(db, tenant.id)
    record = (await db.execute(select(Order).where(Order.number == order))).scalar_one_or_none()
    if not record or record.payment_method != "khalti":
        raise HTTPException(404, "Order not found")
    # The provider return includes pidx; reject mismatched callbacks before doing a lookup.
    returned = request.query_params.get("pidx")
    if returned and returned != record.payment_reference:
        raise HTTPException(400, "Payment reference does not match this order")
    try:
        paid = await store_payments.verify(db, tenant, record)
        payment_hook = discord_svc.encrypted_webhook(tenant, "payments")
        if paid and payment_hook:
            background_tasks.add_task(discord_svc.send_payment, payment_hook, tenant.name, record.number, str(record.total))
    except HTTPException:
        pass
    cfg = get_settings()
    root = urlsplit(cfg.platform_root_url)
    status = "success" if record.payment_status.value == "paid" else "cancelled" if request.query_params.get("status", "").strip().casefold() in ("user canceled", "user cancelled", "cancelled", "canceled") else "pending"
    path = f"/s/{tenant.slug}/order/{record.number}" if cfg.routing_mode == "path" else f"/order/{record.number}"
    if cfg.routing_mode == "path":
        host = root.netloc
    else:
        port = f":{root.port}" if root.port else ""
        host = f"{tenant.slug}{cfg.platform_storefront_suffix}{port}"
    params = urlencode({"phone": record.phone, "payment": status})
    url = f"{root.scheme or 'http'}://{host}{path}?{params}"
    return RedirectResponse(url)


@router.get("/orders/{number}", response_model=OrderOut)
async def track_order(number: int, phone: str, request: Request, background_tasks: BackgroundTasks, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    """Customers look up an order with its number and the phone used at checkout."""
    await enforce(request, "order-lookup", 60, 600)
    order = (await db.execute(select(Order).where(Order.number == number))).scalar_one_or_none()
    if not order or re.sub(r"\D", "", order.phone)[-9:] != re.sub(r"\D", "", phone)[-9:]:
        raise HTTPException(404, "No order matches that number and phone")
    if order.payment_method == "khalti" and order.payment_status.value != "paid":
        from app.services import store_payments
        try:
            paid = await store_payments.verify(db, t, order)
            payment_hook = discord_svc.encrypted_webhook(t, "payments")
            if paid and payment_hook:
                background_tasks.add_task(discord_svc.send_payment, payment_hook, t.name, order.number, str(order.total))
        except HTTPException:
            pass
    return order


@router.post("/track", status_code=204)
async def track(body: TrackIn, request: Request, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    """Counts a storefront page view. Stores only a random browser id and the path."""
    await enforce(request, "track", 120, 60)
    db.add(PageView(tenant_id=t.id, visitor_id=body.visitor, path=body.path))
