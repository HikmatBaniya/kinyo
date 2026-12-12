from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from slugify import slugify
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, require_roles, store_context
from app.core.database import get_db
from app.models import Collection, InventoryItem, Product, ProductStatus, ProductVariant, Role
from app.schemas import (
    BulkAction, CollectionIn, CollectionOut, ProductCreate, ProductOut, ProductPage, ProductUpdate, StockUpdate,
    VariantIn, VariantOut,
)
from app.services import plans
from app.services import catalog as svc
from app.services import media

router = APIRouter(prefix="/store", tags=["catalogue"])
MANAGE = require_roles(Role.owner, Role.manager)


@router.post("/uploads", status_code=201)
async def upload_image(file: UploadFile = File(...), ctx: StoreContext = Depends(MANAGE)):
    return {"url": await media.save_image(ctx.tenant.id, file)}


async def _product(db: AsyncSession, pid: UUID) -> Product:
    p = await db.get(Product, pid)
    if not p:
        raise HTTPException(404, "Product not found")
    return p


Availability = Literal["in_stock", "low_stock", "out_of_stock"]
Sort = Literal["newest", "oldest", "price_asc", "price_desc", "name_asc", "name_desc", "updated"]


def _filters(
    q: str | None = None, status: ProductStatus | None = None, collection: UUID | None = None,
    availability: Availability | None = None, min_price: Decimal | None = Query(None, ge=0),
    max_price: Decimal | None = Query(None, ge=0), brand: str | None = None, tag: str | None = None,
    featured: bool | None = None,
) -> dict:
    return dict(q=q, status=status, collection=collection, availability=availability, min_price=min_price,
                max_price=max_price, brand=brand, tag=tag, featured=featured)


@router.get("/products", response_model=list[ProductOut])
async def list_products(
    f: dict = Depends(_filters), sort: Sort = "newest",
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db),
):
    """Plain list, kept for the home page, search and older clients. One entry per product."""
    stmt = svc.filtered(**f).order_by(*svc.SORTS[sort]()).limit(limit).offset(offset)
    return [ProductOut.from_product(p) for p in (await db.execute(stmt)).scalars().all()]


@router.get("/products/page", response_model=ProductPage)
async def product_page(
    f: dict = Depends(_filters), sort: Sort = "newest",
    limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
    ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db),
):
    """The products screen: a page of products plus the total and the numbers for tabs and filter menus.
    Without a status filter archived products are left out, as in the dashboard's "All" tab."""
    base = svc.filtered(**f, include_archived=f["status"] is not None)
    total = (await db.execute(select(func.count()).select_from(base.order_by(None).subquery()))).scalar_one()
    rows = (await db.execute(base.order_by(*svc.SORTS[sort]()).limit(limit).offset(offset))).scalars().all()
    counts, brands, tags = await svc.facets(db)
    return ProductPage(items=[ProductOut.from_product(p) for p in rows], total=total, counts=counts, brands=brands, tags=tags)


@router.post("/products/bulk")
async def bulk_products(body: BulkAction, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)):
    products = (await db.execute(select(Product).where(Product.id.in_(body.ids)))).scalars().all()
    if body.action in ("publish", "draft"):  # bringing archived products back counts against the plan
        restoring = sum(1 for p in products if p.status == ProductStatus.archived)
        if restoring:
            await plans.ensure_room(db, ctx.tenant, "products", restoring)
    skipped = 0
    for p in products:
        if body.action == "delete":
            if _reserved(p):
                skipped += 1
                continue
            await db.delete(p)
        elif body.action in ("feature", "unfeature"):
            p.featured = body.action == "feature"
        else:
            p.status = {"publish": ProductStatus.published, "draft": ProductStatus.draft, "archive": ProductStatus.archived}[body.action]
    await db.flush()
    return {"updated": len(products) - skipped, "skipped": skipped}


def _reserved(p: Product) -> int:
    return sum(v.inventory.reserved for v in p.variants if v.inventory)


@router.post("/products", response_model=ProductOut, status_code=201)
async def create_product(body: ProductCreate, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)):
    media.check_own_media(ctx.tenant.id, body.images)
    if body.status != ProductStatus.archived:
        await plans.ensure_room(db, ctx.tenant, "products")
    return ProductOut.from_product(await svc.create_product(db, body))


@router.get("/products/{pid}", response_model=ProductOut)
async def get_product(pid: UUID, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    return ProductOut.from_product(await _product(db, pid))


@router.patch("/products/{pid}", response_model=ProductOut)
async def update_product(
    pid: UUID, body: ProductUpdate, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)
):
    p = await _product(db, pid)
    if p.status == ProductStatus.archived and body.status not in (None, ProductStatus.archived):
        await plans.ensure_room(db, ctx.tenant, "products")
    if body.images is not None:
        media.check_own_media(ctx.tenant.id, body.images)
    p = await svc.update_product(db, p, body)
    await db.refresh(p, ["variants", "updated_at"])
    return ProductOut.from_product(p)


@router.delete("/products/{pid}", status_code=204)
async def archive_product(
    pid: UUID, permanent: bool = False, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)
):
    """Archives by default (hidden everywhere, recoverable). `permanent=true` deletes it; past orders keep
    their own copy of the title, SKU and price, so order history is unaffected."""
    p = await _product(db, pid)
    if not permanent:
        p.status = ProductStatus.archived
        return
    if n := _reserved(p):
        raise HTTPException(422, f"{n} units of this product are in open orders. Finish or cancel them first, or archive it instead.")
    await db.delete(p)


@router.post("/products/{pid}/variants", response_model=VariantOut, status_code=201)
async def add_variant(
    pid: UUID, body: VariantIn, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)
):
    p = await _product(db, pid)
    if await svc._sku_taken(db, [body.sku]):
        raise HTTPException(409, "SKU already exists in this store")
    v = svc.build_variant(body, len(p.variants))
    p.variants.append(v)
    try:
        await db.flush()
    except IntegrityError as e:
        raise HTTPException(409, "SKU already exists in this store") from e
    return VariantOut.from_variant(v)


@router.put("/variants/{vid}/stock", response_model=VariantOut)
async def set_stock(
    vid: UUID, body: StockUpdate, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)
):
    v = await db.get(ProductVariant, vid)
    if not v or not v.inventory:
        raise HTTPException(404, "Variant not found")
    if body.on_hand < v.inventory.reserved:
        raise HTTPException(422, f"{v.inventory.reserved} units are reserved by open orders, so stock cannot go below that")
    v.inventory.on_hand = body.on_hand
    if body.track_inventory is not None:
        v.inventory.track_inventory = body.track_inventory
    try:
        await db.flush()
    except IntegrityError as e:
        raise HTTPException(422, "Stock cannot be below the reserved quantity") from e
    return VariantOut.from_variant(v)


@router.get("/collections", response_model=list[CollectionOut])
async def list_collections(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(Collection).order_by(Collection.title))).scalars().all()


@router.post("/collections", response_model=CollectionOut, status_code=201)
async def create_collection(body: CollectionIn, ctx: StoreContext = Depends(MANAGE), _: StoreContext = Depends(plans.require_feature("collections")), db: AsyncSession = Depends(get_db)):
    c = Collection(title=body.title, slug=body.slug or await svc.unique_slug(db, Collection, body.title))
    db.add(c)
    try:
        await db.flush()
    except IntegrityError as e:
        raise HTTPException(409, "Collection slug exists") from e
    return c


@router.delete("/collections/{cid}", status_code=204)
async def delete_collection(cid: UUID, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)):
    c = await db.get(Collection, cid)
    if not c:
        raise HTTPException(404, "Collection not found")
    await db.delete(c)
