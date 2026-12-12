import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TenantOwned, TimestampMixin


class StorePage(IdMixin, TimestampMixin, TenantOwned, Base):
    """A storefront page as a list of sections (site editor). One row per store and page kind.

    `draft` is what the editor works on; `published` is what customers see. No row, or no published
    copy, means the page is drawn from the store's theme settings exactly as before the editor existed.
    """

    __tablename__ = "kinyo_store_pages"
    __table_args__ = (UniqueConstraint("tenant_id", "kind"),)

    kind: Mapped[str] = mapped_column(String(48))  # "layout", "home", "product", "collection" or "p:<name>" for added pages
    draft: Mapped[dict] = mapped_column(JSONB)
    published: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)  # raised on every save; stops two editors overwriting each other
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("kinyo_users.id", ondelete="SET NULL"), nullable=True)


class PageRevision(IdMixin, TenantOwned, Base):
    """A copy of each published version, for history and rollback."""

    __tablename__ = "kinyo_page_revisions"

    page_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("kinyo_store_pages.id", ondelete="CASCADE"), index=True)
    doc: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("kinyo_users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SavedSection(IdMixin, TimestampMixin, TenantOwned, Base):
    """A section a seller built and kept to reuse on other pages (the editor's library)."""

    __tablename__ = "kinyo_saved_sections"

    name: Mapped[str] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(24))
    data: Mapped[dict] = mapped_column(JSONB)  # the section as the editor holds it: settings and blocks
