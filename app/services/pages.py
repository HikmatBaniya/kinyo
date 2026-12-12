"""Site editor pages: defaults, loading, saving drafts and publishing."""
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PageRevision, StorePage
from app.schemas.pages import PageDoc

KEEP_REVISIONS = 30


def default_doc(kind: str) -> PageDoc:
    """The page as every store had it before the editor: all settings empty, so the theme decides."""
    if kind == "layout":
        sections = [{"id": "announcement", "type": "announcement"}, {"id": "header", "type": "header"},
                    {"id": "main", "type": "main"}, {"id": "footer", "type": "footer"}]
    else:
        sections = [{"id": "banner", "type": "banner"}, {"id": "products", "type": "products"}]
    return PageDoc.model_validate({"sections": sections})


async def get_row(db: AsyncSession, tenant_id: UUID, kind: str) -> StorePage | None:
    return (await db.execute(select(StorePage).where(StorePage.tenant_id == tenant_id, StorePage.kind == kind))).scalar_one_or_none()


async def published_doc(db: AsyncSession, tenant_id: UUID, kind: str) -> PageDoc:
    """What customers see. Falls back to the defaults when nothing is published or a stored copy no longer validates."""
    row = await get_row(db, tenant_id, kind)
    if row and row.published:
        try:
            return PageDoc.model_validate(row.published).check_for(kind)
        except ValueError:
            pass  # never break a live store over a bad document
    return default_doc(kind)


async def draft_doc(db: AsyncSession, tenant_id: UUID, kind: str) -> PageDoc:
    """The editor's working copy: the draft if there is one, else what customers see."""
    row = await get_row(db, tenant_id, kind)
    if row:
        try:
            return PageDoc.model_validate(row.draft).check_for(kind)
        except ValueError:
            pass
    return await published_doc(db, tenant_id, kind)


def _validate(doc: PageDoc, kind: str) -> PageDoc:
    try:
        return doc.check_for(kind)
    except ValueError as e:
        raise HTTPException(422, str(e))


def _conflict(row: StorePage | None) -> HTTPException:
    return HTTPException(409, {"code": "page_conflict", "message": "Someone else saved this page while you were editing. Reload to see their changes.",
                               "version": row.version if row else 0})


async def save_draft(db: AsyncSession, tenant_id: UUID, user_id: UUID, kind: str, doc: PageDoc, base_version: int) -> StorePage:
    doc = _validate(doc, kind)
    row = await get_row(db, tenant_id, kind)
    current = row.version if row else 0
    if base_version != current:
        raise _conflict(row)
    data = doc.model_dump(mode="json", exclude_defaults=False)
    if row is None:
        row = StorePage(tenant_id=tenant_id, kind=kind, draft=data, version=1, updated_by=user_id)
        db.add(row)
    else:
        row.draft = data
        row.version = current + 1
        row.updated_by = user_id
    await db.flush()
    return row


async def publish(db: AsyncSession, tenant_id: UUID, user_id: UUID, kind: str, base_version: int) -> StorePage:
    row = await get_row(db, tenant_id, kind)
    if row is None or row.version != base_version:
        raise _conflict(row)
    doc = _validate(PageDoc.model_validate(row.draft), kind)
    row.published = doc.model_dump(mode="json")
    row.published_at = datetime.now(timezone.utc)
    row.version += 1
    row.updated_by = user_id
    db.add(PageRevision(tenant_id=tenant_id, page_id=row.id, doc=row.published, created_by=user_id))
    await db.flush()
    # keep the newest revisions only
    old = (await db.execute(select(PageRevision.id).where(PageRevision.page_id == row.id)
                            .order_by(PageRevision.created_at.desc()).offset(KEEP_REVISIONS))).scalars().all()
    if old:
        await db.execute(delete(PageRevision).where(PageRevision.id.in_(old)))
    return row


def media_urls(doc: PageDoc) -> list[str]:
    """Every image a page uses, so the API can check they all belong to the store."""
    urls = []
    for s in doc.sections:
        urls.append(getattr(s.settings, "image_url", None))
        urls += [getattr(b.settings, "image_url", None) for b in getattr(s, "blocks", [])]
    return [u for u in urls if u]


def styled_theme(theme: dict, doc: PageDoc) -> dict:
    """The store's theme with the site editor's styles applied on top: what the storefront draws with."""
    st = doc.styles
    if not st or st.is_empty():
        return theme
    out = dict(theme)
    if st.primary:
        out["primary"] = st.primary
    tokens = st.tokens.model_dump(exclude_none=True)
    if tokens:
        design = dict(out.get("design") or {})
        design["tokens"] = {**(design.get("tokens") or {}), **tokens}
        out["design"] = design
    return out
