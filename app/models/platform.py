import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Enum, Index, text, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TenantOwned, TimestampMixin


class StoreStatus(str, enum.Enum):
    pending = "pending"
    active = "active"
    suspended = "suspended"


class InviteStatus(str, enum.Enum):
    pending = "pending"  # shown as "expired" once expires_at has passed
    accepted = "accepted"
    declined = "declined"
    revoked = "revoked"


class Role(str, enum.Enum):
    owner = "owner"
    manager = "manager"
    staff = "staff"


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "kinyo_users"

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # None for accounts created through Google that never set a password.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    full_name: Mapped[str] = mapped_column(String(120))
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    avatar_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    # Bumped on password change: every token issued before then stops working.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Plan(IdMixin, TimestampMixin, Base):
    """A subscription plan. Platform-wide, set up by the superadmin; see app/services/plans.py for the catalogue."""
    __tablename__ = "kinyo_plans"

    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(300), default="", server_default="")
    price_monthly: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0, server_default="0")
    # {"products": 20, "staff": 1}; a missing or null limit means unlimited
    limits: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    # {"exports": true, ...}; a missing feature is off
    features: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Tenant(IdMixin, TimestampMixin, Base):
    __tablename__ = "kinyo_tenants"

    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    status: Mapped[StoreStatus] = mapped_column(
        Enum(StoreStatus, name="kinyo_store_status"), default=StoreStatus.pending, server_default="pending"
    )
    currency: Mapped[str] = mapped_column(String(3), default="NPR", server_default="NPR")
    theme: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    logo_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    shipping_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0, server_default="0")
    free_shipping_over: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    order_seq: Mapped[int] = mapped_column(Integer, default=1000, server_default="1000")
    # None means the default plan. After plan_expires_at the store falls back to the default plan.
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_plans.id", ondelete="SET NULL"), nullable=True
    )
    plan_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    plan_reminders_sent: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    # Each category has its own Discord webhook token, encrypted with PAYMENT_SECRETS_KEY.
    discord_channels: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    discord_report_sends: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    # Per-store exceptions set by the superadmin: {"exports": true} turns a feature on whatever the plan says.
    feature_overrides: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    payment_mode: Mapped[str] = mapped_column(String(20), default="cod", server_default="cod")
    khalti_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    khalti_public_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    khalti_secret_encrypted: Mapped[str | None] = mapped_column(String(1000), nullable=True)



class Membership(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[Role] = mapped_column(Enum(Role, name="kinyo_role"))


class Invitation(IdMixin, TimestampMixin, TenantOwned, Base):
    """An emailed invite for someone without a Kinyo account. Only a hash of the link token is stored."""
    __tablename__ = "kinyo_invitations"
    __table_args__ = (
        # One open invite per email per store.
        Index("uq_kinyo_invitations_open", "tenant_id", "email", unique=True, postgresql_where=text("status = 'pending'")),
    )

    email: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[Role] = mapped_column(Enum(Role, name="kinyo_role", create_type=False))
    status: Mapped[InviteStatus] = mapped_column(
        Enum(InviteStatus, name="kinyo_invite_status"), default=InviteStatus.pending, server_default="pending"
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_users.id", ondelete="SET NULL"), nullable=True
    )
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_users.id", ondelete="SET NULL"), nullable=True
    )
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    send_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    email_error: Mapped[str | None] = mapped_column(String(300), nullable=True)


class AdminAction(IdMixin, Base):
    """Activity log: one row per change a platform admin makes. Never edited or deleted by the app."""
    __tablename__ = "kinyo_admin_actions"

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_users.id", ondelete="SET NULL"), nullable=True
    )
    actor_name: Mapped[str] = mapped_column(String(120))  # kept so the log still reads after the user is gone
    action: Mapped[str] = mapped_column(String(60), index=True)  # e.g. store.suspend, plan.update
    target_type: Mapped[str] = mapped_column(String(20))  # store, plan, user, settings
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    target_label: Mapped[str] = mapped_column(String(200), default="", server_default="")
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), index=True)


class PlatformSettings(Base):
    """Single row (id = 1) of platform-wide switches the superadmin controls."""
    __tablename__ = "kinyo_platform_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    signups_open: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    auto_approve_stores: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    reserved_slugs: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    announcement: Mapped[str] = mapped_column(String(300), default="", server_default="")
    announcement_tone: Mapped[str] = mapped_column(String(10), default="info", server_default="info")
    payments_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    khalti_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    esewa_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()"))
