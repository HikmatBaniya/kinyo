import enum
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, Enum, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TenantOwned, TimestampMixin


class ProductStatus(str, enum.Enum):
    draft = "draft"
    published = "published"
    archived = "archived"


class Product(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_products"
    __table_args__ = (UniqueConstraint("tenant_id", "slug"),)

    title: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(220))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    status: Mapped[ProductStatus] = mapped_column(
        Enum(ProductStatus, name="kinyo_product_status"), default=ProductStatus.draft, server_default="draft"
    )
    images: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")

    variants: Mapped[list["ProductVariant"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", lazy="selectin"
    )
    collections: Mapped[list["Collection"]] = relationship(
        secondary="kinyo_product_collections", back_populates="products", lazy="selectin"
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

    products: Mapped[list[Product]] = relationship(secondary="kinyo_product_collections", back_populates="collections")


class ProductCollection(TenantOwned, Base):
    __tablename__ = "kinyo_product_collections"

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_products.id", ondelete="CASCADE"), primary_key=True
    )
    collection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_collections.id", ondelete="CASCADE"), primary_key=True
    )
