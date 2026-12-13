import enum
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, Enum, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TenantOwned, TimestampMixin


class ProductStatus(str, enum.Enum):
    draft = "draft"
    published = "published"
    archived = "archived"


class Product(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_products"
    __table_args__ = (
        UniqueConstraint("tenant_id", "slug"),
        Index("ix_kinyo_products_tenant_status_created", "tenant_id", "status", "created_at"),
    )

    title: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(220))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    status: Mapped[ProductStatus] = mapped_column(
        Enum(ProductStatus, name="kinyo_product_status"), default=ProductStatus.draft, server_default="draft"
    )
    images: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    short_description: Mapped[str] = mapped_column(String(300), default="", server_default="")
    brand: Mapped[str] = mapped_column(String(120), default="", server_default="")
    tags: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    featured: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    variants: Mapped[list["ProductVariant"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", lazy="selectin",
        order_by="(ProductVariant.position, ProductVariant.created_at)",
    )
    # Read-only: links are written as ProductCollection rows (see services.catalog.set_collections), so the
    # tenant hook stamps tenant_id. Rows inserted through `secondary` carry no tenant_id and fail RLS.
    collections: Mapped[list["Collection"]] = relationship(
        secondary="kinyo_product_collections", back_populates="products", lazy="selectin", viewonly=True
    )


class ProductVariant(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_product_variants"
    __table_args__ = (
        UniqueConstraint("tenant_id", "sku"),
        CheckConstraint("price >= 0", name="price_nonneg"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_products.id", ondelete="CASCADE"), index=True
    )
    sku: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(120), default="Default", server_default="Default")
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    # Regular price when the variant is on sale (price is then the sale price). Null = not on sale.
    compare_at_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    cost_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    options: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")

    product: Mapped[Product] = relationship(back_populates="variants")
    inventory: Mapped["InventoryItem"] = relationship(
        back_populates="variant", uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )


class InventoryItem(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_inventory_items"
    __table_args__ = (
        CheckConstraint("on_hand >= 0", name="on_hand_nonneg"),
        CheckConstraint("reserved >= 0", name="reserved_nonneg"),
    )

    variant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_product_variants.id", ondelete="CASCADE"), unique=True
    )
    on_hand: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reserved: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    track_inventory: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    variant: Mapped[ProductVariant] = relationship(back_populates="inventory")


class Collection(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_collections"
    __table_args__ = (UniqueConstraint("tenant_id", "slug"),)

    title: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(140))

    products: Mapped[list[Product]] = relationship(secondary="kinyo_product_collections", back_populates="collections", viewonly=True)


class ProductCollection(TenantOwned, Base):
    __tablename__ = "kinyo_product_collections"
    __table_args__ = (
        Index("ix_kinyo_product_collections_tenant_collection_product", "tenant_id", "collection_id", "product_id"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_products.id", ondelete="CASCADE"), primary_key=True
    )
    collection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_collections.id", ondelete="CASCADE"), primary_key=True
    )
