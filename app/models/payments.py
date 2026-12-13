import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class SubscriptionPaymentStatus(str, enum.Enum):
    pending = "pending"
    paid = "paid"
    failed = "failed"
    cancelled = "cancelled"
    verification_error = "verification_error"


class SubscriptionPayment(IdMixin, TimestampMixin, Base):
    """Platform-level payment ledger. Provider callbacks are untrusted until verified server-to-server."""
    __tablename__ = "kinyo_subscription_payments"
    __table_args__ = (
        Index("ix_kinyo_subscription_payments_tenant_created", "tenant_id", "created_at"),
        Index("uq_kinyo_subscription_payments_provider_ref", "provider", "provider_ref", unique=True,
              postgresql_where=text("provider_ref IS NOT NULL")),
        Index("uq_kinyo_subscription_payments_provider_txn", "provider", "provider_transaction_id", unique=True,
              postgresql_where=text("provider_transaction_id IS NOT NULL")),
        Index("uq_kinyo_subscription_payments_open_tenant", "tenant_id", unique=True,
              postgresql_where=text("status IN ('pending', 'verification_error')")),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("kinyo_tenants.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("kinyo_users.id", ondelete="SET NULL"), nullable=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("kinyo_plans.id", ondelete="RESTRICT"))
    plan_name: Mapped[str] = mapped_column(String(80))
    plan_before_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("kinyo_plans.id", ondelete="SET NULL"), nullable=True)
    plan_expires_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="NPR", server_default="NPR")
    provider: Mapped[str] = mapped_column(String(20))
    status: Mapped[SubscriptionPaymentStatus] = mapped_column(Enum(SubscriptionPaymentStatus, name="kinyo_subscription_payment_status"), default=SubscriptionPaymentStatus.pending, server_default="pending")
    provider_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    transaction_uuid: Mapped[str] = mapped_column(String(80), unique=True)
    provider_transaction_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    checkout_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    subscription_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    subscription_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    checkout_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    manual_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    provider_payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
