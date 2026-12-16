from uuid import UUID
"""Site editor pages. The whole editor (reading included) belongs to plans with the site_editor
feature; saving and publishing also need the owner or manager role. Stores without the feature get
402 upgrade_required everywhere here, and customers see the template's default pages."""
from fastapi import APIRouter, Depends, Header, HTTPException, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import StoreContext, require_roles, store_context, storefront_tenant
from app.core.database import get_db
from app.core.security import PREVIEW_MINUTES, create_preview_token, read_preview_token
from app.models import Role, Tenant
from app.schemas.pages import (
    CUSTOM_KIND, KIND_PATTERN, PageDoc, PageOut, PagePublishIn, PageSaveIn, PagesImportIn, SavedSectionIn, SavedSectionOut, SavedSectionRename,
)
from app.services import media, plans
from app.services import pages as svc
from app.services import redis_cache

router = APIRouter(tags=["pages"])
KIND = Path(pattern=KIND_PATTERN)
MANAGE = (Role.owner, Role.manager)
EDITOR = [Depends(plans.require_feature("site_editor"))]


async def _out(db: AsyncSession, ctx: StoreContext, kind: str) -> PageOut:
    row = await svc.get_row(db, ctx.tenant.id, kind)
    eff = await plans.effective(db, ctx.tenant)
    published = await svc.published_doc(db, ctx.tenant.id, kind)
    draft = PageDoc.model_validate(row.draft) if row else published
    return PageOut(
        kind=kind, draft=draft, published=published, version=row.version if row else 0,
        published_at=row.published_at.isoformat() if row and row.published_at else None,
        customized=bool(row and row.published), can_edit=eff.features.get("site_editor", False) and ctx.role in MANAGE,
    )


@router.get("/store/pages", dependencies=EDITOR)
async def list_pages(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """The pages the seller added. (Home, product, category and the layout always exist.)"""
    return await svc.custom_pages(db, ctx.tenant.id)


@router.get("/store/pages/export", dependencies=EDITOR)
async def export_pages(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """Every page draft and the saved sections as one file, to keep as a backup or use in another store."""
    return await svc.export_bundle(db, ctx.tenant.id, ctx.tenant.name)


@router.post("/store/pages/import", dependencies=EDITOR)
async def import_pages(body: PagesImportIn, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    """Loads an exported file into the drafts (nothing goes live). `dry_run` only reports what would happen."""
    await plans.ensure_feature(db, ctx.tenant, "site_editor")
    return await svc.import_bundle(db, ctx.tenant.id, ctx.user.id, body.bundle, body.kinds, body.dry_run)


@router.get("/store/saved-sections", response_model=list[SavedSectionOut], dependencies=EDITOR)
async def saved_sections(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    return await svc.list_saved(db, ctx.tenant.id)


@router.post("/store/saved-sections", response_model=SavedSectionOut, status_code=201, dependencies=EDITOR)
async def save_section(body: SavedSectionIn, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    await plans.ensure_feature(db, ctx.tenant, "site_editor")
    media.check_own_media(ctx.tenant.id, svc.media_urls(PageDoc(sections=[body.section])))
    return svc.saved_out(await svc.add_saved(db, ctx.tenant.id, body.name, body.section))


@router.patch("/store/saved-sections/{saved_id}", response_model=SavedSectionOut, dependencies=EDITOR)
async def rename_saved(saved_id: UUID, body: SavedSectionRename, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    await plans.ensure_feature(db, ctx.tenant, "site_editor")
    row = await svc.get_saved(db, ctx.tenant.id, saved_id)
    row.name = body.name.strip()
    await db.flush()
    await db.refresh(row)
    return svc.saved_out(row)


@router.delete("/store/saved-sections/{saved_id}", status_code=204, dependencies=EDITOR)
async def delete_saved(saved_id: UUID, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    await plans.ensure_feature(db, ctx.tenant, "site_editor")
    await db.delete(await svc.get_saved(db, ctx.tenant.id, saved_id))


@router.get("/store/pages/history", dependencies=EDITOR)
async def page_history(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """Every published version (both pages), newest first."""
    return await svc.history(db, ctx.tenant.id)


@router.get("/store/pages/history/{revision_id}", dependencies=EDITOR)
async def page_restore_point(revision_id: UUID, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    """Both pages as they were right after that publish. The editor loads them into the draft (nothing goes live)."""
    return await svc.restore_point(db, ctx.tenant.id, revision_id)


@router.get("/store/pages/{kind}", response_model=PageOut, dependencies=EDITOR)
async def get_page(kind: str = KIND, ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    return await _out(db, ctx, kind)


@router.put("/store/pages/{kind}", response_model=PageOut, dependencies=EDITOR)
async def save_page(body: PageSaveIn, kind: str = KIND, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    await plans.ensure_feature(db, ctx.tenant, "site_editor")
    media.check_own_media(ctx.tenant.id, svc.media_urls(body.doc))
    await svc.save_draft(db, ctx.tenant.id, ctx.user.id, kind, body.doc, body.base_version)
    return await _out(db, ctx, kind)


@router.post("/store/pages/{kind}/publish", response_model=PageOut, dependencies=EDITOR)
async def publish_page(body: PagePublishIn, kind: str = KIND, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    await plans.ensure_feature(db, ctx.tenant, "site_editor")
    await svc.publish(db, ctx.tenant.id, ctx.user.id, kind, body.base_version)
    redis_cache.defer_invalidation(db, ctx.tenant.id, "site")
    return await _out(db, ctx, kind)


@router.delete("/store/pages/{kind}", status_code=204, dependencies=EDITOR)
async def delete_page(kind: str = KIND, ctx: StoreContext = Depends(require_roles(*MANAGE)), db: AsyncSession = Depends(get_db)):
    await plans.ensure_feature(db, ctx.tenant, "site_editor")
    await svc.delete_custom(db, ctx.tenant.id, kind)
    redis_cache.defer_invalidation(db, ctx.tenant.id, "site")


@router.post("/store/pages/preview-token", dependencies=EDITOR)
async def preview_token(ctx: StoreContext = Depends(store_context)):
    """A short-lived link token so the editor's preview frame shows unpublished changes."""
    return {"token": create_preview_token(ctx.tenant.id), "expires_in": PREVIEW_MINUTES * 60}


@router.get("/public/pages/{kind}", response_model=PageDoc)
async def storefront_page(
    kind: str = KIND, x_page_draft: str | None = Header(None),
    t: Tenant = Depends(storefront_tenant), db: AsyncSession = Depends(get_db),
):
    """The published page for customers, or the theme-based default. With a valid preview token
    for this same store, the unpublished draft instead (the editor's preview)."""
    if not await svc.editor_on(db, t):
        # the plan has no site editor: the template's defaults, and added pages are gone (kept for an upgrade)
        if CUSTOM_KIND.match(kind):
            raise HTTPException(404, "Page not found")
        return svc.default_doc(kind)
    draft = bool(x_page_draft) and read_preview_token(x_page_draft) == t.id
    cache_key = "page:" + kind
    cached = await redis_cache.get_json(t.id, "site", cache_key) if not draft else None
    if cached and cached.hit:
        return cached.value
    if CUSTOM_KIND.match(kind):
        # an added page exists for customers only once published (the editor's preview also sees drafts)
        row = await svc.get_row(db, t.id, kind)
        if row is None or (row.published is None and not draft):
            raise HTTPException(404, "Page not found")
    if draft:
        return await svc.draft_doc(db, t.id, kind)
    result = await svc.published_doc(db, t.id, kind)
    if cached:
        await redis_cache.set_json(t.id, "site", cache_key, result, 300, cached.generation)
    return result
