from collections.abc import AsyncIterator

import os

from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.tenancy import reset_context
from app.services import redis_cache

# Serverless (Vercel) instances are short-lived and many: no pooling, one connection per request,
# so a burst of instances cannot exhaust the database's connection limit.
_pool = {"poolclass": NullPool} if os.environ.get("VERCEL") else {"pool_pre_ping": True}
# The database sits behind a connection pooler, which shares prepared statements between clients.
# After a migration changes a column, those shared statements go stale ("cached statement plan is
# invalid") until the pooler restarts. Without a statement cache every query is planned fresh.
engine = create_async_engine(
    get_settings().database_url, **_pool,
    connect_args={"statement_cache_size": 0, "prepared_statement_cache_size": 0},
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    reset_context()
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
            pending = session.sync_session.info.pop("redis_cache_invalidations", set())
            for tenant_id, namespace in pending:
                await redis_cache.invalidate(tenant_id, namespace)
        except Exception:
            await session.rollback()
            raise
