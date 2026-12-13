import enum
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, Enum, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TenantOwned, TimestampMixin


class CartStatus(str, enum.Enum):
    open = "open"
    converted = "converted"


class OrderStatus(str, enum.Enum):
    pending = "pending"
    confirmed = "confirmed"
    out_for_delivery = "out_for_delivery"
    delivered = "delivered"
    cancelled = "cancelled"


class PaymentStatus(str, enum.Enum):
    unpaid = "unpaid"
    paid = "paid"


class Cart(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_carts"

    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[CartStatus] = mapped_column(
        Enum(CartStatus, name="kinyo_cart_status"), default=CartStatus.open, server_default="open"
    )
    coupon_code: Mapped[str | None] = mapped_column(String(32), nullable=True)  # re-checked on every price and at checkout


class CartItem(IdMixin, TenantOwned, Base):
    __tablename__ = "kinyo_cart_items"
    __table_args__ = (UniqueConstraint("cart_id", "variant_id"), CheckConstraint("quantity > 0", name="qty_pos"))

    cart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_carts.id", ondelete="CASCADE"), index=True
    )
    variant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_product_variants.id", ondelete="CASCADE")
    )
    quantity: Mapped[int] = mapped_column(Integer)


class Order(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        Index("ix_kinyo_orders_tenant_created_number", "tenant_id", "created_at", "number"),
        Index("ix_kinyo_orders_tenant_status_number", "tenant_id", "status", "number"),
    )

    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus, name="kinyo_order_status"), default=OrderStatus.pending, server_default="pending", index=True
    )
    payment_status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus, name="kinyo_payment_status"), default=PaymentStatus.unpaid, server_default="unpaid"
    )
    customer_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address: Mapped[str] = mapped_column(String(300))
    city: Mapped[str] = mapped_column(String(80))
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    shipping: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    coupon_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    payment_method: Mapped[str] = mapped_column(String(20), default="cod", server_default="cod")
    payment_reference: Mapped[str | None] = mapped_column(String(100), nullable=True, unique=True)
    payment_checkout_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan", lazy="selectin")


class OrderItem(IdMixin, TenantOwned, Base):
    __tablename__ = "kinyo_order_items"

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_orders.id", ondelete="CASCADE"), index=True
    )
    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_product_variants.id", ondelete="SET NULL"), nullable=True
    )
    product_title: Mapped[str] = mapped_column(String(200))
    variant_title: Mapped[str] = mapped_column(String(120))
    sku: Mapped[str] = mapped_column(String(64))
    image: Mapped[str | None] = mapped_column(String(600), nullable=True)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # copied so later price changes do not alter the order
    quantity: Mapped[int] = mapped_column(Integer)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    order: Mapped[Order] = relationship(back_populates="items")


class Coupon(IdMixin, TimestampMixin, TenantOwned, Base):
    """A discount code the seller hands out. `percent` takes value % off the subtotal (optionally capped by
    max_discount); `fixed` takes value rupees off. Shipping is never discounted."""

    __tablename__ = "kinyo_coupons"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        CheckConstraint("value > 0", name="value_pos"),
        CheckConstraint("kind in ('percent', 'fixed')", name="kind_ok"),
    )

    code: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(8))
    value: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    max_discount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    min_subtotal: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    usage_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    starts_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class PageView(IdMixin, TenantOwned, Base):
    """Privacy-friendly storefront visit: a random browser id and a path. No IP address, no cookies."""

    __tablename__ = "kinyo_page_views"
    __table_args__ = (Index("ix_kinyo_page_views_tenant_created", "tenant_id", "created_at"),)

    visitor_id: Mapped[str] = mapped_column(String(40))
    path: Mapped[str] = mapped_column(String(300))
    created_at = mapped_column(DateTime(timezone=True), server_default=func.now())
