"""Site editor pages: defaults, loading, saving drafts and publishing."""
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PageRevision, StorePage, User
from app.schemas.pages import CUSTOM_KIND, FIXED_KINDS, MAX_CUSTOM_PAGES, PageDoc

KEEP_REVISIONS = 30


def default_doc(kind: str) -> PageDoc:
    """The page as every store had it before the editor: all settings empty, so the theme decides."""
    if kind == "layout":
        sections = [{"id": "announcement", "type": "announcement"}, {"id": "header", "type": "header"},
                    {"id": "main", "type": "main"}, {"id": "footer", "type": "footer"}]
    elif kind == "home":
        sections = [{"id": "banner", "type": "banner"}, {"id": "products", "type": "products"}]
    elif kind == "product":
        sections = [{"id": "product", "type": "product_main"}]
    elif kind == "collection":
        sections = [{"id": "heading", "type": "collection_header"}, {"id": "products", "type": "products"}]
    else:  # an added page that was never saved
        return PageDoc.model_validate({"sections": [], "title": "New page"})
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
        if CUSTOM_KIND.match(kind):
            n = (await db.execute(select(func.count()).select_from(StorePage)
                                  .where(StorePage.tenant_id == tenant_id, StorePage.kind.like("p:%")))).scalar_one()
            if n >= MAX_CUSTOM_PAGES:
                raise HTTPException(422, f"A store can have up to {MAX_CUSTOM_PAGES} added pages")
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


PUBLISH_WINDOW = 5  # seconds between the two page requests of one publish


async def history(db: AsyncSession, tenant_id: UUID) -> list[dict]:
    """Published versions of both pages, newest first, with who published them."""
    rows = (await db.execute(
        select(PageRevision.id, PageRevision.created_at, StorePage.kind, User.full_name)
        .join(StorePage, StorePage.id == PageRevision.page_id)
        .outerjoin(User, User.id == PageRevision.created_by)
        .where(StorePage.tenant_id == tenant_id)
        .order_by(PageRevision.created_at.desc())
    )).all()
    return [{"id": r.id, "at": r.created_at.isoformat(), "kind": r.kind, "by": r.full_name} for r in rows]


async def restore_point(db: AsyncSession, tenant_id: UUID, revision_id: UUID) -> dict[str, PageDoc]:
    """Both pages as customers saw them right after this revision was published.
    A page with no earlier publish was still on the theme defaults then."""
    target = (await db.execute(select(PageRevision).join(StorePage, StorePage.id == PageRevision.page_id)
                               .where(PageRevision.id == revision_id, StorePage.tenant_id == tenant_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(404, "That version no longer exists")
    # Publishing sends each changed page in its own request a moment apart: the other page's revision
    # from the same publish lands within a few seconds, so it counts as part of this version.
    until = target.created_at + timedelta(seconds=PUBLISH_WINDOW)
    target_kind = (await db.execute(select(StorePage.kind).where(StorePage.id == target.page_id))).scalar_one()
    out = {}
    kinds = [*FIXED_KINDS, *([target_kind] if CUSTOM_KIND.match(target_kind) else [])]
    for kind in kinds:
        if kind == target_kind:
            rev = target
        else:
            rev = (await db.execute(
                select(PageRevision).join(StorePage, StorePage.id == PageRevision.page_id)
                .where(StorePage.tenant_id == tenant_id, StorePage.kind == kind, PageRevision.created_at <= until)
                .order_by(PageRevision.created_at.desc()).limit(1)
            )).scalar_one_or_none()
        if rev is None:
            out[kind] = default_doc(kind)
            continue
        try:
            out[kind] = PageDoc.model_validate(rev.doc).check_for(kind)
        except ValueError:
            raise HTTPException(422, "This version uses settings the editor no longer accepts, so it can't be restored")
    return out


async def custom_pages(db: AsyncSession, tenant_id: UUID) -> list[dict]:
    """The pages a seller added (About, Contact...), with their address and whether customers can see them."""
    rows = (await db.execute(select(StorePage).where(StorePage.tenant_id == tenant_id, StorePage.kind.like("p:%"))
                             .order_by(StorePage.created_at))).scalars().all()
    out = []
    for r in rows:
        title = (r.draft or {}).get("title") or (r.published or {}).get("title") or r.kind[2:]
        out.append({"kind": r.kind, "slug": r.kind[2:], "title": title, "published": r.published is not None,
                    "published_at": r.published_at.isoformat() if r.published_at else None})
    return out


async def delete_custom(db: AsyncSession, tenant_id: UUID, kind: str) -> None:
    if not CUSTOM_KIND.match(kind):
        raise HTTPException(422, "Only added pages can be deleted")
    row = await get_row(db, tenant_id, kind)
    if row is None:
        raise HTTPException(404, "Page not found")
    await db.delete(row)  # its versions go with it
    await db.flush()
