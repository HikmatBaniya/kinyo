import uuid

import pytest_asyncio

from tests.conftest import DOMAIN, activate, make_seller


def adm(t):
    return {"Authorization": f"Bearer {t}"}


@pytest_asyncio.fixture
async def restore_settings(client, admin_token):
    """These tests change the platform settings row; put it back afterwards."""
    before = (await client.get("/v1/admin/settings", headers=adm(admin_token))).json()
    yield
    await client.put("/v1/admin/settings", json=before, headers=adm(admin_token))


async def test_settings_control_signups_reserved_addresses_and_banner(client, admin_token, restore_settings):
    s = await make_seller(client)
    cur = (await client.get("/v1/admin/settings", headers=adm(admin_token))).json()
    assert (await client.put("/v1/admin/settings", json=cur, headers=s.h)).status_code == 403

    r = await client.put("/v1/admin/settings", headers=adm(admin_token), json={
        **cur, "signups_open": False, "reserved_slugs": [" Blocked-Shop ", "blocked-shop"],
        "announcement": "Maintenance tonight", "announcement_tone": "warning"})
    assert r.status_code == 200 and r.json()["reserved_slugs"] == ["blocked-shop"]

    r = await client.post("/v1/auth/register", json={"email": f"n{uuid.uuid4().hex[:8]}{DOMAIN}", "password": "password123", "full_name": "N"})
    assert r.status_code == 403
    assert (await client.post("/v1/stores", json={"name": "Blocked", "slug": "blocked-shop"}, headers=s.h)).status_code == 422
    chk = (await client.get("/v1/stores/slug-available?slug=blocked-shop", headers=s.h)).json()
    assert chk["available"] is False
    assert (await client.get("/v1/announcement", headers=s.h)).json() == {"text": "Maintenance tonight", "tone": "warning"}

    await client.put("/v1/admin/settings", headers=adm(admin_token), json={**cur, "announcement": ""})
    assert (await client.get("/v1/announcement", headers=s.h)).json() is None

    log = (await client.get("/v1/admin/activity?kind=settings", headers=adm(admin_token))).json()
    assert log[0]["action"] == "settings.update" and "announcement" in log[0]["details"]["changed"]


async def test_users_page_deactivate_and_admin_rights(client, admin_token):
    s = await make_seller(client)
    me = (await client.get("/v1/auth/me", headers=s.h)).json()
    assert (await client.get("/v1/admin/users", headers=s.h)).status_code == 403

    rows = (await client.get(f"/v1/admin/users?q={me['email']}", headers=adm(admin_token))).json()
    assert len(rows) == 1 and rows[0]["stores"][0]["role"] == "owner" and rows[0]["is_active"]

    u = f"/v1/admin/users/{me['id']}"
    assert (await client.patch(u, json={"is_active": False}, headers=adm(admin_token))).status_code == 200
    assert (await client.get("/v1/auth/me", headers=s.h)).status_code == 401  # token stops working
    assert (await client.patch(u, json={"is_active": True}, headers=adm(admin_token))).status_code == 200
    assert (await client.get("/v1/auth/me", headers=s.h)).status_code == 200

    me_admin = next(r for r in (await client.get("/v1/admin/users", headers=adm(admin_token))).json() if r["is_me"])
    assert (await client.patch(f"/v1/admin/users/{me_admin['id']}", json={"is_active": False}, headers=adm(admin_token))).status_code == 422

    log = (await client.get(f"/v1/admin/activity?target_id={me['id']}", headers=adm(admin_token))).json()
    assert [a["action"] for a in log] == ["user.activate", "user.deactivate"]


async def test_store_actions_are_logged(client, admin_token):
    s = await make_seller(client)
    await activate(client, admin_token, s)
    await client.post(f"/v1/admin/stores/{s.store['id']}/suspend", headers=adm(admin_token))
    log = (await client.get(f"/v1/admin/activity?target_id={s.store['id']}", headers=adm(admin_token))).json()
    assert [a["action"] for a in log] == ["store.suspend", "store.approve"]
    assert log[0]["target_label"] == s.store["name"] and log[0]["actor_name"]
