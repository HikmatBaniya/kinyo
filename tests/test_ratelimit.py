import uuid

import pytest

from app.core import ratelimit
from app.core.config import get_settings
from tests.conftest import DOMAIN


@pytest.fixture(autouse=True)
def limiter_on(monkeypatch):
    async def no_redis(key, window):
        return None  # count in memory: no network in tests

    monkeypatch.setattr("app.services.redis_cache.count_in_window", no_redis)
    ratelimit._memory.clear()
    get_settings().rate_limit_enabled = True
    yield
    get_settings().rate_limit_enabled = False
    ratelimit._memory.clear()


async def test_login_is_limited_per_email(client):
    email = f"rl{uuid.uuid4().hex[:8]}{DOMAIN}"
    codes = []
    for _ in range(10):
        r = await client.post("/v1/auth/login", json={"email": email, "password": "wrong-password"})
        codes.append(r.status_code)
    assert codes[:8] == [401] * 8
    assert codes[8:] == [429, 429]
    assert r.headers["retry-after"].isdigit()


async def test_other_email_not_blocked_by_one_email(client):
    a = f"rl{uuid.uuid4().hex[:8]}{DOMAIN}"
    for _ in range(9):
        await client.post("/v1/auth/login", json={"email": a, "password": "wrong-password"})
    b = f"rl{uuid.uuid4().hex[:8]}{DOMAIN}"
    r = await client.post("/v1/auth/login", json={"email": b, "password": "wrong-password"})
    assert r.status_code == 401


async def test_register_is_limited_per_address(client):
    codes = []
    for _ in range(7):
        r = await client.post("/v1/auth/register", json={
            "email": f"rl{uuid.uuid4().hex[:8]}{DOMAIN}", "password": "password123", "full_name": "Rate Tester"})
        codes.append(r.status_code)
    assert codes[:5] == [201] * 5
    assert codes[5:] == [429, 429]


async def test_forgot_password_limited_per_email(client, outbox):
    email = f"rl{uuid.uuid4().hex[:8]}{DOMAIN}"
    codes = [(await client.post("/v1/auth/password/forgot", json={"email": email})).status_code for _ in range(5)]
    assert codes == [202, 202, 202, 429, 429]


async def test_client_ip_prefers_platform_header():
    class Req:
        headers = {"x-vercel-forwarded-for": "203.0.113.9, 10.0.0.1", "x-forwarded-for": "1.1.1.1"}
        client = None

    assert ratelimit.client_ip(Req()) == "203.0.113.9"


async def test_limit_off_switch(client):
    get_settings().rate_limit_enabled = False
    email = f"rl{uuid.uuid4().hex[:8]}{DOMAIN}"
    for _ in range(12):
        r = await client.post("/v1/auth/login", json={"email": email, "password": "wrong-password"})
        assert r.status_code == 401


async def test_security_headers_present(client):
    r = await client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
