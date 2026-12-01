from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from slugify import slugify
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, require_roles, store_context
from app.core.database import get_db
from app.models import Collection, InventoryItem, Product, ProductStatus, ProductVariant, Role
from app.schemas import (
    CollectionIn, CollectionOut, ProductCreate, ProductOut, ProductUpdate, StockUpdate, VariantIn, VariantOut,
)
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


@router.get("/products", response_model=list[ProductOut])
async def list_products(
    status: ProductStatus | None = None, q: str | None = None,
    limit: int = Query(50, le=200), offset: int = 0,
    ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db),
):
    stmt = select(Product).order_by(Product.created_at.desc()).limit(limit).offset(offset)
    if status:
        stmt = stmt.where(Product.status == status)
    clause = svc.search_clause(q)
    if clause is not None:
        stmt = stmt.where(clause)
    return [ProductOut.from_product(p) for p in (await db.execute(stmt)).scalars().all()]


@router.post("/products", response_model=ProductOut, status_code=201)
async def create_product(body: ProductCreate, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)):
    media.check_own_media(ctx.tenant.id, body.images)
    return ProductOut.from_product(await svc.create_product(db, body))


@router.get("/products/{pid}", response_model=ProductOut)
async def get_product(pid: UUID, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    return ProductOut.from_product(await _product(db, pid))


@router.patch("/products/{pid}", response_model=ProductOut)
async def update_product(
    pid: UUID, body: ProductUpdate, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)
):
    p = await _product(db, pid)
    data = body.model_dump(exclude_unset=True)
    if data.get("images") is not None:
        media.check_own_media(ctx.tenant.id, data["images"])
    if (ids := data.pop("collection_ids", None)) is not None:
        p.collections = await svc.load_collections(db, ids)
    for k, v in data.items():
        setattr(p, k, v)
    await db.flush()
    return ProductOut.from_product(p)


@router.delete("/products/{pid}", status_code=204)
async def archive_product(pid: UUID, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)):
    (await _product(db, pid)).status = ProductStatus.archived


@router.post("/products/{pid}/variants", response_model=VariantOut, status_code=201)
async def add_variant(
    pid: UUID, body: VariantIn, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)
):
    p = await _product(db, pid)
    v = svc.build_variant(body)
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
async def create_collection(body: CollectionIn, ctx: StoreContext = Depends(MANAGE), db: AsyncSession = Depends(get_db)):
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
