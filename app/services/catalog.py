from uuid import UUID

from fastapi import HTTPException
from slugify import slugify
from sqlalchemy import Select, and_, delete, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Collection, InventoryItem, Product, ProductStatus, ProductVariant
from app.models.catalog import ProductCollection
from app.schemas import ProductCreate, ProductUpdate, VariantIn

LOW_STOCK = 3


async def unique_slug(db: AsyncSession, model, base: str) -> str:
    base = slugify(base) or "item"
    slug, n = base, 2
    while (await db.execute(select(model.id).where(model.slug == slug))).first():
        slug, n = f"{base}-{n}", n + 1
    return slug


def build_variant(v: VariantIn, position: int = 0) -> ProductVariant:
    return ProductVariant(
        sku=v.sku, title=v.title, price=v.price, compare_at_price=v.compare_at_price, cost_price=v.cost_price,
        options=v.options, position=position,
        inventory=InventoryItem(on_hand=v.on_hand, track_inventory=v.track_inventory),
    )


def _no_duplicate_skus(variants: list[VariantIn]) -> None:
    seen: set[str] = set()
    for v in variants:
        key = v.sku.lower()
        if key in seen:
            raise HTTPException(422, f"SKU {v.sku} is used twice in this product")
        seen.add(key)


async def _sku_taken(db: AsyncSession, skus: list[str], exclude_product: UUID | None = None) -> str | None:
    stmt = select(ProductVariant.sku).where(func.lower(ProductVariant.sku).in_([s.lower() for s in skus]))
    if exclude_product:
        stmt = stmt.where(ProductVariant.product_id != exclude_product)
    return (await db.execute(stmt.limit(1))).scalar_one_or_none()


async def _slug_taken(db: AsyncSession, slug: str, exclude: UUID | None = None) -> bool:
    stmt = select(Product.id).where(Product.slug == slug)
    if exclude:
        stmt = stmt.where(Product.id != exclude)
    return (await db.execute(stmt.limit(1))).first() is not None


async def set_collections(db: AsyncSession, p: Product, ids: list[UUID]) -> None:
    """Replace a product's categories. Writes link rows as ORM objects so they get the store's tenant_id."""
    wanted = await load_collections(db, ids)
    await db.flush()  # the product needs its id
    await db.execute(delete(ProductCollection).where(ProductCollection.product_id == p.id))
    db.add_all(ProductCollection(product_id=p.id, collection_id=c.id) for c in wanted)
    await db.flush()
    await db.refresh(p, ["collections"])


async def load_collections(db: AsyncSession, ids: list[UUID]) -> list[Collection]:
    if not ids:
        return []
    found = (await db.execute(select(Collection).where(Collection.id.in_(ids)))).scalars().all()
    if len(found) != len(set(ids)):
        raise HTTPException(422, "Unknown collection")
    return list(found)


async def create_product(db: AsyncSession, body: ProductCreate) -> Product:
    _no_duplicate_skus(body.variants)
    if taken := await _sku_taken(db, [v.sku for v in body.variants]):
        raise HTTPException(409, f"SKU {taken} is already used by another product")
    if body.slug and await _slug_taken(db, body.slug):
        raise HTTPException(409, f"Another product already uses the address /{body.slug}")
    p = Product(
        title=body.title.strip(),
        slug=body.slug or await unique_slug(db, Product, body.title),
        short_description=body.short_description.strip(), description=body.description,
        brand=body.brand.strip(), tags=body.tags, featured=body.featured,
        status=body.status, images=body.images,
    )
    p.variants = [build_variant(v, i) for i, v in enumerate(body.variants)]
    db.add(p)
    try:
        await db.flush()
    except IntegrityError as e:
        raise HTTPException(409, "Slug or SKU already exists in this store") from e
    await set_collections(db, p, body.collection_ids)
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
            Product.brand.ilike(like, escape=BS),
            Product.variants.any(ProductVariant.sku.ilike(like, escape=BS)),
        ))
    return and_(*parts)


async def update_product(db: AsyncSession, p: Product, body: ProductUpdate) -> Product:
    data = body.model_dump(exclude_unset=True)
    if "slug" in data and data["slug"] and data["slug"] != p.slug and await _slug_taken(db, data["slug"], p.id):
        raise HTTPException(409, f"Another product already uses the address /{data['slug']}")
    if (ids := data.pop("collection_ids", None)) is not None:
        await set_collections(db, p, ids)
    variants = data.pop("variants", None)
    if variants is not None:
        await _sync_variants(db, p, body.variants or [])
    for k, v in data.items():
        if v is None and k in ("title", "slug", "status"):
            continue  # explicit null for a required field: keep what is there
        if isinstance(v, str) and k in ("title", "brand", "short_description"):
            v = v.strip()
        setattr(p, k, v)
    try:
        await db.flush()
    except IntegrityError as e:
        raise HTTPException(409, "Slug or SKU already exists in this store") from e
    return p


async def _sync_variants(db: AsyncSession, p: Product, incoming: list[VariantIn]) -> None:
    """Make the product's variants match `incoming`: update by id, add new ones, remove the rest.
    Stock can never drop below what open orders have reserved, and reserved variants cannot be removed."""
    _no_duplicate_skus(incoming)
    if taken := await _sku_taken(db, [v.sku for v in incoming], exclude_product=p.id):
        raise HTTPException(409, f"SKU {taken} is already used by another product")
    current = {v.id: v for v in p.variants}
    keep_ids = {v.id for v in incoming if v.id}
    unknown = keep_ids - current.keys()
    if unknown:
        raise HTTPException(422, "A variant in the request does not belong to this product")
    for v in list(p.variants):
        if v.id not in keep_ids:
            if v.inventory and v.inventory.reserved > 0:
                raise HTTPException(422, f"{v.title} ({v.sku}) has {v.inventory.reserved} units in open orders, so it cannot be removed yet")
            p.variants.remove(v)
    # Removing first avoids unique (tenant, sku) clashes when an SKU moves to a new row.
    await db.flush()
    for pos, data in enumerate(incoming):
        if data.id:
            v = current[data.id]
            reserved = v.inventory.reserved if v.inventory else 0
            if data.on_hand < reserved:
                raise HTTPException(422, f"{v.title} ({v.sku}) has {reserved} units reserved by open orders, so stock cannot go below that")
            v.sku, v.title, v.price = data.sku, data.title, data.price
            v.compare_at_price, v.cost_price, v.options, v.position = data.compare_at_price, data.cost_price, data.options, pos
            if v.inventory:
                v.inventory.on_hand, v.inventory.track_inventory = data.on_hand, data.track_inventory
            else:
                v.inventory = InventoryItem(on_hand=data.on_hand, track_inventory=data.track_inventory)
        else:
            p.variants.append(build_variant(data, pos))


# ---------------------------------------------------------------- listing

def _available():
    inv = InventoryItem
    return inv.on_hand - inv.reserved


def availability_clause(kind: str | None):
    """in_stock: something can be bought. out_of_stock: nothing can. low_stock: a tracked size is nearly gone."""
    sellable = exists().where(
        ProductVariant.product_id == Product.id, InventoryItem.variant_id == ProductVariant.id,
        or_(InventoryItem.track_inventory.is_(False), _available() > 0),
    )
    if kind == "in_stock":
        return sellable
    if kind == "out_of_stock":
        return ~sellable
    if kind == "low_stock":
        return exists().where(
            ProductVariant.product_id == Product.id, InventoryItem.variant_id == ProductVariant.id,
            InventoryItem.track_inventory.is_(True), _available() <= LOW_STOCK,
        )
    return None


def _min_price():
    return select(func.min(ProductVariant.price)).where(ProductVariant.product_id == Product.id).correlate(Product).scalar_subquery()


SORTS = {
    "newest": lambda: (Product.created_at.desc(), Product.id),
    "oldest": lambda: (Product.created_at.asc(), Product.id),
    "price_asc": lambda: (_min_price().asc().nulls_last(), Product.id),
    "price_desc": lambda: (_min_price().desc().nulls_last(), Product.id),
    "name_asc": lambda: (func.lower(Product.title).asc(), Product.id),
    "name_desc": lambda: (func.lower(Product.title).desc(), Product.id),
    "updated": lambda: (Product.updated_at.desc(), Product.id),
}


def filtered(
    *, q: str | None = None, status: ProductStatus | None = None, include_archived: bool = True,
    collection: UUID | None = None, availability: str | None = None, min_price=None, max_price=None,
    brand: str | None = None, tag: str | None = None, featured: bool | None = None,
) -> Select:
    """One row per product, whatever the number of variants: variant conditions use EXISTS, never a join."""
    stmt = select(Product)
    if status:
        stmt = stmt.where(Product.status == status)
    elif not include_archived:
        stmt = stmt.where(Product.status != ProductStatus.archived)
    if (clause := search_clause(q)) is not None:
        stmt = stmt.where(clause)
    if collection:
        stmt = stmt.where(Product.collections.any(Collection.id == collection))
    if (clause := availability_clause(availability)) is not None:
        stmt = stmt.where(clause)
    if min_price is not None:
        stmt = stmt.where(Product.variants.any(ProductVariant.price >= min_price))
    if max_price is not None:
        stmt = stmt.where(Product.variants.any(ProductVariant.price <= max_price))
    if brand:
        stmt = stmt.where(func.lower(Product.brand) == brand.lower())
    if tag:
        stmt = stmt.where(Product.tags.contains([tag.lower()]))
    if featured is not None:
        stmt = stmt.where(Product.featured.is_(featured))
    return stmt


async def facets(db: AsyncSession) -> tuple[dict[str, int], list[str], list[str]]:
    brands_q = select(Product.brand).where(Product.brand != "").distinct().subquery()
    tags_q = select(func.jsonb_array_elements_text(Product.tags).label("tag")).distinct().subquery()
    row = (await db.execute(select(
        *(func.count().filter(Product.status == status) for status in ProductStatus),
        select(func.array_agg(brands_q.c.brand)).scalar_subquery(),
        select(func.array_agg(tags_q.c.tag)).scalar_subquery(),
    ).select_from(Product))).one()
    counts = {status.value: int(row[index] or 0) for index, status in enumerate(ProductStatus)}
    counts["all"] = counts["draft"] + counts["published"]  # "All" hides archived, like the default list
    return counts, sorted(row[len(ProductStatus)] or []), sorted(row[len(ProductStatus) + 1] or [])


# ---------------------------------------------------------------- storefront filters
STOREFRONT_SORTS = ("featured", "newest", "price_asc", "price_desc")


def min_price_expr():
    """Lowest variant price of the current product row (what the card shows)."""
    return select(func.min(ProductVariant.price)).where(ProductVariant.product_id == Product.id).correlate(Product).scalar_subquery()


def available_clause():
    """At least one variant can be bought: stock not tracked, or something left after reservations."""
    return exists().where(
        ProductVariant.product_id == Product.id,
        InventoryItem.variant_id == ProductVariant.id,
        or_(InventoryItem.track_inventory.is_(False), InventoryItem.on_hand - InventoryItem.reserved > 0),
    )


def on_sale_clause():
    return exists().where(
        ProductVariant.product_id == Product.id,
        ProductVariant.compare_at_price.is_not(None),
        ProductVariant.compare_at_price > ProductVariant.price,
    )


def storefront_query(q=None, collection=None, min_price=None, max_price=None, in_stock=False, on_sale=False, slugs=None) -> Select:
    stmt = select(Product).where(Product.status == ProductStatus.published)
    if slugs is not None:
        stmt = stmt.where(Product.slug.in_(slugs))
    clause = search_clause(q)
    if clause is not None:
        stmt = stmt.where(clause)
    if collection:
        stmt = stmt.where(Product.collections.any(Collection.slug == collection))
    price = min_price_expr()
    if min_price is not None:
        stmt = stmt.where(price >= min_price)
    if max_price is not None:
        stmt = stmt.where(price <= max_price)
    if in_stock:
        stmt = stmt.where(available_clause())
    if on_sale:
        stmt = stmt.where(on_sale_clause())
    return stmt


def apply_sort(stmt: Select, sort: str) -> Select:
    price = min_price_expr()
    order = {
        "newest": [Product.created_at.desc()],
        "price_asc": [price.asc(), Product.created_at.desc()],
        "price_desc": [price.desc(), Product.created_at.desc()],
    }.get(sort, [Product.featured.desc(), Product.created_at.desc()])
    return stmt.order_by(*order)


async def storefront_facets(db: AsyncSession, filtered: Select) -> dict:
    """What the filter bar can offer, over all published products, plus how many match the current filters."""
    base = select(Product.id).where(Product.status == ProductStatus.published).subquery()
    price = select(func.min(ProductVariant.price).label("min"), func.max(ProductVariant.price).label("max")) \
        .join(Product, Product.id == ProductVariant.product_id).where(Product.status == ProductStatus.published).subquery()
    cols = (await db.execute(
        select(Collection.slug, Collection.title, func.count(ProductCollection.product_id))
        .join(ProductCollection, ProductCollection.collection_id == Collection.id)
        .where(ProductCollection.product_id.in_(select(base.c.id)))
        .group_by(Collection.id).order_by(Collection.title)
    )).all()
    pub = select(Product.id).where(Product.status == ProductStatus.published)
    metrics = (await db.execute(select(
        price.c.min,
        price.c.max,
        select(func.count()).select_from(pub.subquery()).scalar_subquery(),
        select(func.count()).select_from(pub.where(on_sale_clause()).subquery()).scalar_subquery(),
        select(func.count()).select_from(pub.where(available_clause()).subquery()).scalar_subquery(),
        select(func.count()).select_from(filtered.with_only_columns(Product.id, maintain_column_froms=True).order_by(None).subquery()).scalar_subquery(),
    ))).one()
    return {
        "total": metrics[5],
        "total_all": metrics[2],
        "collections": [{"slug": s, "title": t, "count": n} for s, t, n in cols],
        "price_min": metrics[0],
        "price_max": metrics[1],
        "on_sale_count": metrics[3],
        "in_stock_count": metrics[4],
    }
