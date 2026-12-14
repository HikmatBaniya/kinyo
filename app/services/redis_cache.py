"""Small, tenant-scoped Redis cache for public storefront reads.

Cache failures are deliberately fail-open: the database remains the source of truth.
Namespace generations make invalidation atomic and avoid key scans or stale repopulation races.
"""
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings

log = logging.getLogger("kinyo.redis_cache")
_client: Redis | None = None
_last_warning = 0.0
_retry_after = 0.0


@dataclass(frozen=True)
class CacheLookup:
    hit: bool
    value: Any = None
    generation: str | None = None


def _redis() -> Redis | None:
    global _client
    url = get_settings().redis_url
    if not url:
        return None
    if time.monotonic() < _retry_after:
        return None
    if _client is None:
        _client = Redis.from_url(
            url,
            decode_responses=True,
            max_connections=20,
            socket_connect_timeout=0.4,
            socket_timeout=0.4,
            health_check_interval=30,
        )
    return _client


def _warn(exc: Exception) -> None:
    global _last_warning, _retry_after
    now = time.monotonic()
    _retry_after = now + 5
    if now - _last_warning >= 30:
        log.warning("Redis cache unavailable; serving from database (%s)", type(exc).__name__)
        _last_warning = now


async def connect() -> None:
    client = _redis()
    if client is None:
        log.info("REDIS_URL is not configured; public response caching is disabled")
        return
    try:
        await client.ping()
        log.info("Redis cache connected")
    except (RedisError, OSError) as exc:
        _warn(exc)


async def close() -> None:
    global _client, _retry_after
    client, _client = _client, None
    _retry_after = 0.0
    if client is not None:
        await client.aclose()


def _keys(tenant_id: UUID | str, namespace: str, key: str) -> tuple[str, str]:
    tenant = str(tenant_id)
    version = f"kinyo:cache:v1:version:{tenant}:{namespace}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return version, f"kinyo:cache:v1:data:{tenant}:{namespace}:{digest}"


async def get_json(tenant_id: UUID | str, namespace: str, key: str) -> CacheLookup:
    client = _redis()
    if client is None:
        return CacheLookup(False)
    version_key, data_key = _keys(tenant_id, namespace, key)
    try:
        generation, cached = await client.mget(version_key, data_key)
        generation = generation or "0"
        if cached is None:
            return CacheLookup(False, generation=generation)
        envelope = json.loads(cached)
        if envelope.get("generation") != generation:
            return CacheLookup(False, generation=generation)
        return CacheLookup(True, envelope.get("data"), generation)
    except (RedisError, OSError, ValueError, TypeError) as exc:
        _warn(exc)
        return CacheLookup(False)


async def set_json(tenant_id: UUID | str, namespace: str, key: str, value: Any, ttl: int, generation: str | None) -> None:
    client = _redis()
    if client is None or generation is None:
        return
    version_key, data_key = _keys(tenant_id, namespace, key)
    envelope = json.dumps({"generation": generation, "data": jsonable_encoder(value)}, separators=(",", ":"))
    try:
        # Compare the generation before setting; never let an old DB read repopulate a newer namespace.
        await client.eval(
            "if (redis.call('GET', KEYS[1]) or '0') == ARGV[1] then "
            "return redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3]) else return 0 end",
            2, version_key, data_key, generation, envelope, int(ttl),
        )
    except (RedisError, OSError) as exc:
        _warn(exc)


def defer_invalidation(db: AsyncSession, tenant_id: UUID | str, namespace: str) -> None:
    """Invalidate only after the enclosing SQL transaction commits successfully."""
    pending = db.sync_session.info.setdefault("redis_cache_invalidations", set())
    pending.add((str(tenant_id), namespace))


async def invalidate(tenant_id: UUID | str, namespace: str) -> None:
    client = _redis()
    if client is None:
        return
    version_key, _ = _keys(tenant_id, namespace, "")
    try:
        await client.incr(version_key)
    except (RedisError, OSError) as exc:
        _warn(exc)


_WINDOW_SCRIPT = (
    "local c = redis.call('INCR', KEYS[1]) "
    "if c == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end "
    "return {c, redis.call('TTL', KEYS[1])}"
)


async def count_in_window(key: str, window: int) -> tuple[int, int] | None:
    """Increment a fixed-window counter. Returns (count, seconds until the window resets),
    or None when Redis is not configured or unreachable (callers fall back to memory)."""
    client = _redis()
    if client is None:
        return None
    try:
        count, ttl = await client.eval(_WINDOW_SCRIPT, 1, f"kinyo:rl:{key}", int(window))
        return int(count), max(int(ttl), 1)
    except (RedisError, OSError, ValueError, TypeError) as exc:
        _warn(exc)
        return None
