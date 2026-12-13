"""Platform-wide settings and the admin activity log. Both tables are platform-level (no tenant, no RLS)."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import AdminAction, PlatformSettings, User


async def settings(db: AsyncSession) -> PlatformSettings:
    s = await db.get(PlatformSettings, 1)
    if s is None:  # the migration creates it; this only guards a hand-wiped table
        s = PlatformSettings(id=1)
        db.add(s)
        await db.flush()
    return s


async def auto_approve(db: AsyncSession) -> bool:
    # The server config can force approval on (tests do); otherwise the superadmin's switch decides.
    return get_settings().auto_approve_stores and (await settings(db)).auto_approve_stores


async def reserved(db: AsyncSession) -> set[str]:
    return set((await settings(db)).reserved_slugs or [])


async def signups_open(db: AsyncSession) -> bool:
    return (await settings(db)).signups_open


def settings_out(s: PlatformSettings) -> dict:
    return {"signups_open": s.signups_open, "auto_approve_stores": s.auto_approve_stores,
            "reserved_slugs": s.reserved_slugs or [], "announcement": s.announcement, "announcement_tone": s.announcement_tone,
            "payments_enabled": s.payments_enabled, "khalti_enabled": s.khalti_enabled, "esewa_enabled": s.esewa_enabled}


async def log(db: AsyncSession, actor: User, action: str, target_type: str, target_id=None, label: str = "", **details) -> None:
    """Record one admin change. Written in the same transaction as the change, so both land or neither."""
    db.add(AdminAction(actor_id=actor.id, actor_name=actor.full_name, action=action, target_type=target_type,
                       target_id=str(target_id) if target_id else None, target_label=label[:200], details=details))


async def activity(db: AsyncSession, target_id: str | None = None, kind: str | None = None, limit: int = 50, before=None) -> list[dict]:
    q = select(AdminAction).order_by(AdminAction.created_at.desc(), AdminAction.id.desc()).limit(limit)
    if target_id:
        q = q.where(AdminAction.target_id == target_id)
    if kind:
        q = q.where(AdminAction.target_type == kind)
    if before:
        q = q.where(AdminAction.created_at < before)
    return [{"id": str(a.id), "actor_name": a.actor_name, "action": a.action, "target_type": a.target_type,
             "target_id": a.target_id, "target_label": a.target_label, "details": a.details, "created_at": a.created_at.isoformat()}
            for a in (await db.execute(q)).scalars()]
