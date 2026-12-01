from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import storefront_tenant
from app.core.config import get_settings
from app.core.database import get_db
from app.core.tenancy import bypass_rls
from app.models import Collection, Product, ProductStatus, Tenant
from app.schemas import CollectionOut, ProductOut, PublicStore
from app.services import tenants as tenant_svc

router = APIRouter(prefix="/public", tags=["storefront"])


@router.get("/resolve")
async def resolve(host: str, db: AsyncSession = Depends(get_db)):
    """Used by the Next.js middleware to route a request by Host header."""
    async with bypass_rls(db):
        r = await tenant_svc.resolve_host(db, host)
    return {"kind": r.kind, "store": PublicStore.model_validate(r.tenant) if r.tenant else None}


@router.get("/store", response_model=PublicStore)
async def store(t: Tenant = Depends(storefront_tenant)):
    return t


@router.get("/products", response_model=list[ProductOut])
async def products(
    q: str | None = None, collection: str | None = None, limit: int = Query(24, le=100), offset: int = 0,
    t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db),
):
    stmt = select(Product).where(Product.status == ProductStatus.published)
    if q:
        stmt = stmt.where(Product.title.ilike(f"%{q}%"))
    if collection:
        stmt = stmt.where(Product.collections.any(Collection.slug == collection))
    stmt = stmt.order_by(Product.created_at.desc()).limit(limit).offset(offset)
    return [ProductOut.from_product(p) for p in (await db.execute(stmt)).scalars().all()]


@router.get("/products/{slug}", response_model=ProductOut)
async def product(slug: str, t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    p = (
        await db.execute(select(Product).where(Product.slug == slug, Product.status == ProductStatus.published))
    ).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    return ProductOut.from_product(p)


@router.get("/collections", response_model=list[CollectionOut])
async def collections(t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(Collection).order_by(Collection.title))).scalars().all()
