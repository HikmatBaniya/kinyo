import uuid

from app.core.config import get_settings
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


async def test_auto_approve_publishes_immediately(client):
    from app.core.config import get_settings
    from tests.conftest import make_seller
    get_settings().auto_approve_stores = True
    try:
        s = await make_seller(client)
    finally:
        get_settings().auto_approve_stores = False
    assert s.store["status"] == "active"
    r = await client.get("/v1/public/store", headers={"X-Store-Host": f"{s.store['slug']}.localhost"})
    assert r.status_code == 200



def _png(size=(40, 30)):
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", size, "red").save(b, "PNG")
    return b.getvalue()


async def test_photo_upload_and_attach(client, seller_a, seller_b, admin_token, monkeypatch):
    monkeypatch.setattr(get_settings(), "supabase_service_key", "")  # exercise the local-disk backend
    await activate(client, admin_token, seller_a)
    r = await client.post("/v1/store/uploads", files={"file": ("a.png", _png(), "image/png")}, headers=seller_a.h)
    assert r.status_code == 201, r.text
    url = r.json()["url"]
    assert url.startswith(f"/media/{seller_a.store['id']}/") and url.endswith(".webp")
    assert (await client.get(url)).status_code == 200
    # bad files rejected by content, not by name
    bad = await client.post("/v1/store/uploads", files={"file": ("a.png", b"not an image", "image/png")}, headers=seller_a.h)
    assert bad.status_code == 422
    big = await client.post("/v1/store/uploads", files={"file": ("a.png", b"0" * (6 * 1024 * 1024), "image/png")}, headers=seller_a.h)
    assert big.status_code == 413
    # attach to product; storefront returns it
    r = await client.post("/v1/store/products", json={**PRODUCT, "images": [url]}, headers=seller_a.h)
    assert r.status_code == 201 and r.json()["images"] == [url]
    # another store cannot reference this store's file
    r = await client.post("/v1/store/products", json={**PRODUCT, "images": [url]}, headers=seller_b.h)
    assert r.status_code == 422
    # staff cannot upload
    assert (await client.post("/v1/store/uploads", files={"file": ("a.png", _png(), "image/png")}, headers={"Authorization": seller_b.h["Authorization"], "X-Store-Id": seller_a.store["id"]})).status_code == 403


async def test_supabase_media_urls_scoped(seller_a, seller_b, monkeypatch):
    from app.core.config import get_settings
    from app.services import media
    from fastapi import HTTPException
    import pytest
    s = get_settings()
    monkeypatch.setattr(s, "supabase_url", "https://x.supabase.co")
    base = media._public_base()
    a, b = uuid.UUID(seller_a.store["id"]), uuid.UUID(seller_b.store["id"])
    media.check_own_media(a, [f"{base}{a}/f.webp"])
    with pytest.raises(HTTPException):
        media.check_own_media(a, [f"{base}{b}/f.webp"])


async def test_product_search(client, seller_a, seller_b, admin_token):
    await activate(client, admin_token, seller_a)
    mk = lambda title, sku, desc="", status="published": client.post("/v1/store/products", json={"title": title, "description": desc, "status": status, "variants": [{"sku": sku, "price": "100"}]}, headers=seller_a.h)  # noqa: E731
    await mk("Blue Cotton Kurta", "KUR-1", "Soft handloom fabric")
    await mk("Red Dhaka Topi", "TOP-9")
    await mk("100% Wool Shawl", "SH_1")
    await mk("Secret Draft Kurta", "DR-1", status="draft")
    host = {"X-Store-Host": f"{seller_a.store['slug']}.localhost"}
    find = lambda q: client.get("/v1/public/products", params={"q": q}, headers=host)  # noqa: E731
    titles = lambda r: sorted(p["title"] for p in r.json())  # noqa: E731
    assert titles(await find("kurta")) == ["Blue Cotton Kurta"]          # case-insensitive, drafts hidden
    assert titles(await find("KURTA blue")) == ["Blue Cotton Kurta"]      # every word must match, any order
    assert titles(await find("handloom")) == ["Blue Cotton Kurta"]        # description
    assert titles(await find("top-9")) == ["Red Dhaka Topi"]              # SKU
    assert titles(await find("100%")) == ["100% Wool Shawl"]              # % is literal
    assert titles(await find("%")) == ["100% Wool Shawl"]
    assert titles(await find("_")) == ["100% Wool Shawl"]                 # matches the literal _ in SKU SH_1
    assert titles(await find("Ku_ta")) == []                               # _ is not a one-character wildcard
    assert len((await find("")).json()) == 3                               # empty query lists all
    assert (await find("zzz")).json() == []
    # dashboard search includes drafts, and never leaks other stores
    r = await client.get("/v1/store/products", params={"q": "kurta"}, headers=seller_a.h)
    assert sorted(p["title"] for p in r.json()) == ["Blue Cotton Kurta", "Secret Draft Kurta"]
    assert (await client.get("/v1/store/products", params={"q": "kurta"}, headers=seller_b.h)).json() == []


async def test_banner_and_delete_store(client, seller_a, seller_b):
    h, sid, slug = seller_a.h, seller_a.store["id"], seller_a.store["slug"]
    theme = {"template": "market", "primary": "#14183a", "tagline": "", "banner_url": "https://example.com/b.jpg",
             "banner_title": "Winter sale", "banner_subtitle": "Up to 30% off", "banner_cta": "Shop now"}
    r = await client.patch("/v1/store/settings", json={"theme": theme}, headers=h)
    assert r.status_code == 200 and r.json()["theme"]["banner_title"] == "Winter sale"
    assert r.json()["theme"]["banner_layout"] == "card"  # older themes get the original look
    styled = {**theme, "banner_layout": "full", "banner_height": "tall", "banner_align": "center", "banner_shade": "none"}
    r = await client.patch("/v1/store/settings", json={"theme": styled}, headers=h)
    assert r.status_code == 200 and r.json()["theme"]["banner_layout"] == "full" and r.json()["theme"]["banner_shade"] == "none"
    assert (await client.patch("/v1/store/settings", json={"theme": {**theme, "banner_layout": "huge"}}, headers=h)).status_code == 422
    # another store's upload can't be used as a banner
    bad = {**theme, "banner_url": f"/media/{seller_b.store['id']}/x.webp"}
    assert (await client.patch("/v1/store/settings", json={"theme": bad}, headers=h)).status_code == 422

    # only the owner, and only with the right confirmation
    assert (await client.request("DELETE", "/v1/store", json={"confirm": "wrong"}, headers=h)).status_code == 422
    assert (await client.request("DELETE", "/v1/store", json={"confirm": slug}, headers=seller_b.h)).status_code == 422
    assert (await client.request("DELETE", "/v1/store", json={"confirm": slug.upper()}, headers=h)).status_code == 204
    assert (await client.get("/v1/stores/mine", headers={"Authorization": h["Authorization"]})).json() == []
    assert (await client.get("/v1/store", headers=h)).status_code == 403
    assert (await client.get("/v1/store", headers=seller_b.h)).status_code == 200  # others untouched


async def test_header_display_choice(client, seller_a):
    base = {"template": "market", "primary": "#14183a", "tagline": ""}
    r = await client.patch("/v1/store/settings", json={"theme": base}, headers=seller_a.h)
    assert r.json()["theme"]["header"] == "both"  # default keeps logo and name
    r = await client.patch("/v1/store/settings", json={"theme": {**base, "header": "logo"}}, headers=seller_a.h)
    assert r.status_code == 200 and r.json()["theme"]["header"] == "logo"
    assert (await client.patch("/v1/store/settings", json={"theme": {**base, "header": "banner"}}, headers=seller_a.h)).status_code == 422


async def test_design_overrides_store_only_changes(client, seller_a):
    base = {"template": "boutique", "primary": "#14183a", "tagline": ""}
    r = await client.patch("/v1/store/settings", json={"theme": base}, headers=seller_a.h)
    assert r.json()["theme"]["design"] == {}  # nothing changed: follow the template fully
    r = await client.patch("/v1/store/settings", json={"theme": {**base, "design": {"tokens": {"radius": 8}, "sections": {"card": "bold"}}}}, headers=seller_a.h)
    assert r.status_code == 200
    assert r.json()["theme"]["design"] == {"tokens": {"radius": 8}, "sections": {"card": "bold"}}
    for bad in ({"sections": {"card": "fancy"}}, {"tokens": {"radius": 99}}, {"tokens": {"page": "red"}}):
        assert (await client.patch("/v1/store/settings", json={"theme": {**base, "design": bad}}, headers=seller_a.h)).status_code == 422
    assert (await client.patch("/v1/store/settings", json={"theme": {**base, "template": "nope"}}, headers=seller_a.h)).status_code == 422


async def test_all_templates_and_new_design_values(client, seller_a):
    from app.schemas import TEMPLATES
    base = {"primary": "#14183a", "tagline": ""}
    assert len(TEMPLATES) == 16
    for tpl in TEMPLATES:
        assert (await client.patch("/v1/store/settings", json={"theme": {**base, "template": tpl}}, headers=seller_a.h)).status_code == 200
    d = {"tokens": {"scheme": "dark", "bodyFont": "mono", "accent": "#22d3ee", "image": "landscape", "button": "pill"},
         "sections": {"header": "minimal", "intro": "statement", "card": "overlay", "grid": "large", "footer": "brand"}}
    r = await client.patch("/v1/store/settings", json={"theme": {**base, "template": "circuit", "design": d}}, headers=seller_a.h)
    assert r.status_code == 200 and r.json()["theme"]["design"] == d
    assert (await client.patch("/v1/store/settings", json={"theme": {**base, "design": {"tokens": {"bodyFont": "comic"}}}}, headers=seller_a.h)).status_code == 422
