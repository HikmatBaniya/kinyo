import uuid

from tests.conftest import DOMAIN, PRODUCT, activate


async def test_auth_flow(client):
    email = f"u{uuid.uuid4().hex[:6]}{DOMAIN}"
    r = await client.post("/v1/auth/register", json={"email": email, "password": "password123", "full_name": "A"})
    assert r.status_code == 201
    assert (await client.post("/v1/auth/register", json={"email": email, "password": "password123", "full_name": "A"})).status_code == 409
    assert (await client.post("/v1/auth/login", json={"email": email, "password": "wrongpass1"})).status_code == 401
    r = await client.post("/v1/auth/login", json={"email": email, "password": "password123"})
    tok = r.json()["access_token"]
    assert (await client.get("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})).json()["email"] == email
    assert (await client.get("/v1/auth/me")).status_code == 401
    assert (await client.post("/v1/auth/register", json={"email": "x@y.dev", "password": "short", "full_name": "A"})).status_code == 422


async def test_store_provisioning_and_approval(client, seller_a, admin_token):
    assert seller_a.store["status"] == "pending"
    sub = f"{seller_a.store['slug']}.localhost"
    r = await client.get("/v1/public/store", headers={"X-Store-Host": sub})
    assert r.status_code == 404  # pending store is not served
    assert (await client.post(f"/v1/admin/stores/{seller_a.store['id']}/approve", headers=seller_a.h)).status_code == 403
    await activate(client, admin_token, seller_a)
    assert (await client.get("/v1/public/store", headers={"X-Store-Host": sub})).json()["slug"] == seller_a.store["slug"]
    await client.post(f"/v1/admin/stores/{seller_a.store['id']}/suspend", headers={"Authorization": f"Bearer {admin_token}"})
    assert (await client.get("/v1/public/store", headers={"X-Store-Host": sub})).status_code == 404
    r = await client.post("/v1/stores", json={"name": "X", "slug": "admin"}, headers=seller_a.h)
    assert r.status_code == 422
    r = await client.post("/v1/stores", json={"name": "Dup", "slug": seller_a.store["slug"]}, headers=seller_a.h)
    assert r.status_code == 409


async def test_resolve_kinds(client):
    for host, kind in [("app.localhost:3000", "dashboard"), ("localhost", "marketing"), ("nope-zzz.localhost", "not_found"), ("unknown.example.com", "not_found")]:
        assert (await client.get("/v1/public/resolve", params={"host": host})).json()["kind"] == kind


async def test_catalogue_and_stock(client, seller_a, admin_token):
    await activate(client, admin_token, seller_a)
    r = await client.post("/v1/store/products", json=PRODUCT, headers=seller_a.h)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["slug"] == "blue-kurta" and p["variants"][0]["on_hand"] == 5
    assert (await client.post("/v1/store/products", json={**PRODUCT, "title": "Other"}, headers=seller_a.h)).status_code == 409  # dup SKU
    vid = p["variants"][0]["id"]
    r = await client.put(f"/v1/store/variants/{vid}/stock", json={"on_hand": 9}, headers=seller_a.h)
    assert r.json()["on_hand"] == 9
    host = {"X-Store-Host": f"{seller_a.store['slug']}.localhost"}
    pub = (await client.get("/v1/public/products", headers=host)).json()
    assert [x["slug"] for x in pub] == ["blue-kurta"]
    draft = (await client.post("/v1/store/products", json={**PRODUCT, "title": "Hidden", "status": "draft", "variants": [{"sku": "H1", "price": "10"}]}, headers=seller_a.h)).json()
    assert len((await client.get("/v1/public/products", headers=host)).json()) == 1
    assert (await client.get(f"/v1/public/products/{draft['slug']}", headers=host)).status_code == 404


async def test_staff_roles(client, seller_a, seller_b):
    me = (await client.get("/v1/auth/me", headers=seller_b.h)).json()
    r = await client.post("/v1/store/members", json={"email": me["email"], "role": "staff"}, headers=seller_a.h)
    assert r.status_code == 201
    staff = {"Authorization": seller_b.h["Authorization"], "X-Store-Id": seller_a.store["id"]}
    assert (await client.post("/v1/store/products", json=PRODUCT, headers=staff)).status_code == 403
    assert (await client.get("/v1/store/products", headers=staff)).status_code == 200
