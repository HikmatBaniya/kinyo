from collections.abc import AsyncIterator

import os

from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.tenancy import reset_context
from app.services import redis_cache

# Serverless (Vercel) instances are short-lived, so each keeps only a few connections and reuses them
# across requests: a new connection costs several network round trips (TCP, TLS, login) before the first
# query. The database sits behind Supabase's transaction pooler, which is built for many small clients, so
# a burst of instances cannot exhaust Postgres. pool_pre_ping drops a connection the pooler closed while
# the instance was frozen. Set DB_NULLPOOL=1 to go back to one connection per request.
if os.environ.get("DB_NULLPOOL"):
    _pool = {"poolclass": NullPool}
elif os.environ.get("VERCEL"):
    _pool = {"pool_size": 2, "max_overflow": 3, "pool_recycle": 240, "pool_pre_ping": True}
else:
    _pool = {"pool_pre_ping": True}
# The pooler shares prepared statements between clients.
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
