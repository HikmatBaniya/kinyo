"""Rate limiting for public and sign-in endpoints.

Counters live in Redis so every serverless instance shares them. If Redis is not configured or
is down, each process counts in memory instead: weaker (limits are per instance) but never open.
"""
import hashlib
import time

from fastapi import HTTPException, Request

from app.core.config import get_settings
from app.services import redis_cache

_memory: dict[str, tuple[int, float]] = {}
_MEMORY_MAX = 10_000


def client_ip(request: Request) -> str:
    """The caller's address. On Vercel the platform sets these headers itself, so a client can't forge them."""
    h = request.headers
    forwarded = h.get("x-vercel-forwarded-for") or h.get("x-real-ip") or h.get("x-forwarded-for") or ""
    ip = forwarded.split(",")[0].strip()
    return ip or (request.client.host if request.client else "unknown")


def _count_in_memory(key: str, window: int) -> tuple[int, int]:
    now = time.monotonic()
    if len(_memory) > _MEMORY_MAX:
        for k in [k for k, (_, reset) in _memory.items() if reset <= now]:
            del _memory[k]
        if len(_memory) > _MEMORY_MAX:
            _memory.clear()
    count, reset = _memory.get(key, (0, 0.0))
    if reset <= now:
        count, reset = 0, now + window
    count += 1
    _memory[key] = (count, reset)
    return count, max(int(reset - now), 1)


async def enforce(request: Request, scope: str, limit: int, window: int, subject: str | None = None) -> None:
    """Allow `limit` calls per `window` seconds for this caller (or for `subject`, e.g. an email), else 429."""
    if not get_settings().rate_limit_enabled:
        return
    who = subject if subject is not None else client_ip(request)
    key = f"{scope}:{hashlib.sha256(who.encode()).hexdigest()[:32]}"
    result = await redis_cache.count_in_window(key, window) or _count_in_memory(key, window)
    count, retry_after = result
    if count > limit:
        raise HTTPException(
            429,
            "Too many attempts. Please wait a little and try again.",
            headers={"Retry-After": str(retry_after)},
        )
