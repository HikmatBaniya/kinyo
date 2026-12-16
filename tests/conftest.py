import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.database import SessionLocal, engine
from app.core.config import get_settings
from app.main import app

DOMAIN = "@kinyo-test.dev"


@pytest_asyncio.fixture(scope="session", autouse=True)
async def cleanup():
    get_settings().auto_approve_stores = False  # most tests exercise the approval flow
    get_settings().rate_limit_enabled = False  # tests/test_ratelimit.py turns it on for itself
    get_settings().routing_mode = "path"  # tests address stores by X-Store-Slug, whatever .env says
    yield
    async with SessionLocal() as db:
        await db.execute(text("select set_config('app.bypass_rls','on',true)"))
        await db.execute(text(
            "delete from kinyo_tenants where id in (select tenant_id from kinyo_memberships m "
            "join kinyo_users u on u.id=m.user_id where u.email like :p)"), {"p": f"%{DOMAIN}"})
        await db.execute(text("delete from kinyo_admin_actions where actor_id in (select id from kinyo_users where email like :p)"), {"p": f"%{DOMAIN}"})
        await db.execute(text("delete from kinyo_users where email like :p"), {"p": f"%{DOMAIN}"})
        await db.execute(text("delete from kinyo_plans where code like '%-test'"))
        await db.commit()
    await engine.dispose()


@pytest.fixture(autouse=True)
def outbox(monkeypatch):
    """Tests never send real email: messages land here instead."""
    sent = []

    async def fake_send(to, subject, html_body, text_body):
        sent.append({"to": to, "subject": subject, "text": text_body})
        return True, None

    monkeypatch.setattr("app.services.email.send", fake_send)
    return sent


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


class Seller:
    def __init__(self, client, token, store=None):
        self.c, self.token, self.store = client, token, store

    @property
    def h(self):
        h = {"Authorization": f"Bearer {self.token}"}
        if self.store:
            h["X-Store-Id"] = self.store["id"]
        return h


async def make_seller(client, approve=False, admin_token=None, plan: str | None = "business") -> Seller:
    tag = uuid.uuid4().hex[:8]
    r = await client.post("/v1/auth/register", json={"email": f"s{tag}{DOMAIN}", "password": "password123", "full_name": "T"})
    assert r.status_code == 201, r.text
    s = Seller(client, r.json()["access_token"])
    r = await client.post("/v1/stores", json={"name": f"Shop {tag}", "slug": f"shop-{tag}"}, headers=s.h)
    assert r.status_code == 201, r.text
    s.store = r.json()
    if plan:  # most tests exercise features, not plan limits
        async with SessionLocal() as db:
            await db.execute(text("select set_config('app.bypass_rls','on',true)"))
            await db.execute(text("update kinyo_tenants set plan_id=(select id from kinyo_plans where code=:c) where id=:t"),
                             {"c": plan, "t": s.store["id"]})
            await db.commit()
    return s


@pytest_asyncio.fixture
async def admin_token(client):
    tag = uuid.uuid4().hex[:8]
    email = f"admin{tag}{DOMAIN}"
    r = await client.post("/v1/auth/register", json={"email": email, "password": "password123", "full_name": "Adm"})
    async with SessionLocal() as db:
        await db.execute(text("update kinyo_users set is_platform_admin=true where email=:e"), {"e": email})
        await db.commit()
    return r.json()["access_token"]


@pytest_asyncio.fixture
async def seller_a(client):
    return await make_seller(client)


@pytest_asyncio.fixture
async def seller_b(client):
    return await make_seller(client)


async def activate(client, admin_token, seller):
    r = await client.post(f"/v1/admin/stores/{seller.store['id']}/approve", headers={"Authorization": f"Bearer {admin_token}"})
    assert r.status_code == 200, r.text


PRODUCT = {
    "title": "Blue Kurta", "status": "published",
    "variants": [{"sku": "KUR-M", "title": "M", "price": "1500.00", "on_hand": 5, "options": {"size": "M"}}],
}
