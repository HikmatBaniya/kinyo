"""Single tenancy layer: request-scoped tenant context, ORM query scoping,
write-side tenant stamping and the PostgreSQL row-level-security session settings.

Three lines of defence, all driven by the same context:
  1. do_orm_execute adds `tenant_id = :current` to every SELECT on a tenant-owned model.
  2. before_flush stamps / verifies tenant_id on every INSERT.
  3. RLS policies in PostgreSQL read the `app.tenant_id` setting applied below.
Fail closed: with no tenant in context, tenant-owned tables return no rows.
"""
from contextlib import asynccontextmanager
from contextvars import ContextVar
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, with_loader_criteria

from app.models.base import TenantOwned

_tenant: ContextVar[UUID | None] = ContextVar("tenant_id", default=None)
_bypass: ContextVar[bool] = ContextVar("rls_bypass", default=False)


def current_tenant() -> UUID | None:
    return _tenant.get()


def reset_context() -> None:
    _tenant.set(None)
    _bypass.set(False)


async def _apply(session: AsyncSession) -> None:
    t = _tenant.get()
    await session.execute(
        text("select set_config('app.tenant_id', :t, true), set_config('app.bypass_rls', :b, true)"),
        {"t": str(t) if t else "", "b": "on" if _bypass.get() else "off"},
    )


async def set_tenant(session: AsyncSession, tenant_id: UUID | None) -> None:
    _tenant.set(tenant_id)
    await _apply(session)


@asynccontextmanager
async def bypass_rls(session: AsyncSession, *, restore: bool = True):
    """Platform-level access (host resolution, admin, login). Never used for tenant request handling."""
    prev = _bypass.get()
    _bypass.set(True)
    try:
        # Apply bypass inside the try so failures here still restore the contextvar.
        # On a fresh session, after_begin applies the bypass setting as the first
        # statement begins. Avoid issuing the same set_config twice.
        if session.in_transaction():
            await _apply(session)
        yield
    except BaseException:
        _bypass.set(prev)
        # A failed SQL statement leaves PostgreSQL's transaction unusable. Roll
        # it back here so the original exception survives and tenant-local
        # settings are cleared before a caller handles or re-raises the error.
        await session.rollback()
        raise
    finally:
        if _bypass.get():
            _bypass.set(prev)
            if restore:
                # On successful exits the transaction is healthy, so restore RLS
                # immediately. If this fails, surface the database error.
                await _apply(session)


@event.listens_for(Session, "after_begin")
def _on_begin(session, transaction, connection):
    t = _tenant.get()
    connection.execute(
        text("select set_config('app.tenant_id', :t, true), set_config('app.bypass_rls', :b, true)"),
        {"t": str(t) if t else "", "b": "on" if _bypass.get() else "off"},
    )


@event.listens_for(Session, "do_orm_execute")
def _scope_selects(state):
    if not state.is_select or _bypass.get():
        return
    t = _tenant.get()
    state.statement = state.statement.options(
        with_loader_criteria(
            TenantOwned,
            lambda cls: cls.tenant_id == t,
            include_aliases=True,
            propagate_to_loaders=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _stamp_inserts(session, flush_context, instances):
    t = _tenant.get()
    for obj in session.new:
        if not isinstance(obj, TenantOwned):
            continue
        if getattr(obj, "tenant_id", None) is None:
            if t is None:
                raise RuntimeError(f"No tenant in context for new {type(obj).__name__}")
            obj.tenant_id = t
        elif not _bypass.get() and obj.tenant_id != t:
            raise PermissionError("Cross-tenant write blocked")
