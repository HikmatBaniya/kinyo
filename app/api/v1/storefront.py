import re
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import storefront_tenant
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import read_preview_token
from app.core.tenancy import bypass_rls
from app.models import Collection, Order, PageView, Product, ProductStatus, Tenant
from app.schemas import TrackIn, CartItemIn, CartOut, CheckoutIn, FacetsOut, PublicCollectionOut, OrderOut, ProductOut, PublicStore
from app.services import catalog as catalog_svc
from app.services import commerce
from app.services import pages as pages_svc
from app.services import tenants as tenant_svc

router = APIRouter(prefix="/public", tags=["storefront"])


@router.get("/resolve")
async def resolve(host: str, db: AsyncSession = Depends(get_db)):
    """Used by the Next.js middleware to route a request by Host header."""
    async with bypass_rls(db):
        r = await tenant_svc.resolve_host(db, host)
    return {"kind": r.kind, "store": PublicStore.model_validate(r.tenant) if r.tenant else None}


@router.get("/store", response_model=PublicStore)
async def store(
    t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db), x_page_draft: str | None = Header(None),
):
    """The store with its site styles applied (the editor's draft styles with a valid preview token for this store)."""
    draft = bool(x_page_draft) and read_preview_token(x_page_draft) == t.id
    doc = await (pages_svc.draft_doc if draft else pages_svc.published_doc)(db, t.id, "layout")
    out = PublicStore.model_validate(t)
    out.theme = pages_svc.styled_theme(out.theme or {}, doc)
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
    f: Filters = Depends(), sort: str = Query("featured", pattern="^(featured|newest|price_asc|price_desc)$"),
    limit: int = Query(24, le=100), offset: int = 0,
    t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db),
):
    stmt = catalog_svc.apply_sort(f.stmt, sort).limit(limit).offset(offset)
    return [ProductOut.from_product(p, private=False) for p in (await db.execute(stmt)).scalars().all()]


@router.get("/facets", response_model=FacetsOut)
async def facets(f: Filters = Depends(), t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    return await catalog_svc.storefront_facets(db, f.stmt)


@router.get("/products/{slug}", response_model=ProductOut)
async def product(slug: str, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    p = (
        await db.execute(select(Product).where(Product.slug == slug, Product.status == ProductStatus.published))
    ).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    return ProductOut.from_product(p, private=False)


@router.get("/collections", response_model=list[PublicCollectionOut])
async def collections(t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Collection).order_by(Collection.title))).scalars().all()
    return [PublicCollectionOut(id=c.id, title=c.title, slug=c.slug) for c in rows]


# ---- cart & checkout (guest carts are identified by an unguessable token) ----
async def _cart(db, token):
    cart = await commerce.get_cart(db, token)
    if not cart:
        raise HTTPException(404, "Cart not found")
    return cart


@router.post("/cart", response_model=CartOut, status_code=201)
async def new_cart(t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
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


@router.post("/checkout", status_code=201)
async def checkout(body: CheckoutIn, x_cart_token: str | None = Header(None), t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    cart = await _cart(db, x_cart_token)
    order = await commerce.place_order(db, t, cart, body)
    return {"number": order.number, "total": order.total}


@router.get("/orders/{number}", response_model=OrderOut)
async def track_order(number: int, phone: str, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    """Customers look up an order with its number and the phone used at checkout."""
    order = (await db.execute(select(Order).where(Order.number == number))).scalar_one_or_none()
    if not order or re.sub(r"\D", "", order.phone)[-9:] != re.sub(r"\D", "", phone)[-9:]:
        raise HTTPException(404, "No order matches that number and phone")
    return order


@router.post("/track", status_code=204)
async def track(body: TrackIn, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    """Counts a storefront page view. Stores only a random browser id and the path."""
    db.add(PageView(tenant_id=t.id, visitor_id=body.visitor, path=body.path))
