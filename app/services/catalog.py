from uuid import UUID

from fastapi import HTTPException
from slugify import slugify
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Collection, InventoryItem, Product, ProductVariant
from app.schemas import ProductCreate, VariantIn


async def unique_slug(db: AsyncSession, model, base: str) -> str:
    base = slugify(base) or "item"
    slug, n = base, 2
    while (await db.execute(select(model.id).where(model.slug == slug))).first():
        slug, n = f"{base}-{n}", n + 1
    return slug


def build_variant(v: VariantIn) -> ProductVariant:
    return ProductVariant(
        sku=v.sku, title=v.title, price=v.price, options=v.options,
        inventory=InventoryItem(on_hand=v.on_hand, track_inventory=v.track_inventory),
    )


async def load_collections(db: AsyncSession, ids: list[UUID]) -> list[Collection]:
    if not ids:
        return []
    found = (await db.execute(select(Collection).where(Collection.id.in_(ids)))).scalars().all()
    if len(found) != len(set(ids)):
        raise HTTPException(422, "Unknown collection")
    return list(found)


async def create_product(db: AsyncSession, body: ProductCreate) -> Product:
    p = Product(
        title=body.title,
        slug=body.slug or await unique_slug(db, Product, body.title),
        description=body.description, status=body.status, images=body.images,
    )
    p.variants = [build_variant(v) for v in body.variants]
    p.collections = await load_collections(db, body.collection_ids)
    db.add(p)
    try:
        await db.flush()
    except IntegrityError as e:
        raise HTTPException(409, "Slug or SKU already exists in this store") from e
    return p


BS = chr(92)  # backslash, the LIKE escape character


def search_clause(q: str | None):
    """Every word must match the title, description or a variant SKU. Case-insensitive; % and _ are literal."""
    terms = [t for t in (q or "").split() if t][:6]
    if not terms:
        return None
    parts = []
    for t in terms:
        esc = t.replace(BS, BS * 2).replace("%", BS + "%").replace("_", BS + "_")
        like = f"%{esc}%"
        parts.append(or_(
            Product.title.ilike(like, escape=BS),
            Product.description.ilike(like, escape=BS),
            Product.variants.any(ProductVariant.sku.ilike(like, escape=BS)),
        ))
    return and_(*parts)
