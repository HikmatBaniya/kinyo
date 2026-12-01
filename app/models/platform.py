import enum
import uuid

from sqlalchemy import Boolean, Enum, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TenantOwned, TimestampMixin


class StoreStatus(str, enum.Enum):
    pending = "pending"
    active = "active"
    suspended = "suspended"


class Role(str, enum.Enum):
    owner = "owner"
    manager = "manager"
    staff = "staff"


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "kinyo_users"

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(120))
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class Tenant(IdMixin, TimestampMixin, Base):
    __tablename__ = "kinyo_tenants"

    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    status: Mapped[StoreStatus] = mapped_column(
        Enum(StoreStatus, name="kinyo_store_status"), default=StoreStatus.pending, server_default="pending"
    )
    currency: Mapped[str] = mapped_column(String(3), default="NPR", server_default="NPR")
    theme: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")

    domains: Mapped[list["Domain"]] = relationship(back_populates="tenant")


class Membership(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kinyo_users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[Role] = mapped_column(Enum(Role, name="kinyo_role"))


class Domain(IdMixin, TimestampMixin, TenantOwned, Base):
    __tablename__ = "kinyo_domains"

    host: Mapped[str] = mapped_column(String(253), unique=True, index=True)
    verification_token: Mapped[str] = mapped_column(String(64))
    verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    tenant: Mapped[Tenant] = relationship(back_populates="domains", viewonly=True)
