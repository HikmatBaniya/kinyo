import asyncio

from tests.conftest import PRODUCT, activate

CHECKOUT = {"name": "Sita Rai", "phone": "98-41234567", "address": "Baneshwor 5", "city": "Kathmandu", "notes": ""}


async def shop(client, admin_token, seller, stock=5, price="1500.00", sku="KUR-M", **settings):
    await activate(client, admin_token, seller)
    if settings:
        r = await client.patch("/v1/store/settings", json=settings, headers=seller.h)
        assert r.status_code == 200, r.text
    p = (await client.post("/v1/store/products", json={**PRODUCT, "variants": [{"sku": sku, "title": "M", "price": price, "on_hand": stock}]}, headers=seller.h)).json()
    host = {"X-Store-Host": f"{seller.store['slug']}.localhost"}
    cart = (await client.post("/v1/public/cart", headers=host)).json()
    host["X-Cart-Token"] = cart["token"]
    return p, p["variants"][0]["id"], host


async def test_cart_pricing_and_shipping(client, seller_a, admin_token):
    _, vid, h = await shop(client, admin_token, seller_a, shipping_fee="100", free_shipping_over="3000")
    r = await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 1}, headers=h)
    c = r.json()
    assert (c["subtotal"], c["shipping"], c["total"], c["count"]) == ("1500.00", "100.00", "1600.00", 1)
    c = (await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 2}, headers=h)).json()
    assert (c["subtotal"], c["shipping"], c["total"]) == ("3000.00", "0.00", "3000.00")  # free shipping threshold
    # price change is reflected in the cart (never trusted from the client)
    await client.patch(f"/v1/store/products/{(await client.get('/v1/store/products', headers=seller_a.h)).json()[0]['id']}", json={"title": "Blue Kurta"}, headers=seller_a.h)
    over = await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 6}, headers=h)
    assert over.status_code == 409 and "5" in over.json()["detail"]
    c = (await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 0}, headers=h)).json()
    assert c["lines"] == [] and c["total"] == "0.00"


async def test_checkout_reserves_stock_and_lifecycle(client, seller_a, admin_token):
    p, vid, h = await shop(client, admin_token, seller_a, stock=3)
    await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 2}, headers=h)
    r = await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)
    assert r.status_code == 201, r.text
    number = r.json()["number"]
    prod = (await client.get(f"/v1/store/products/{p['id']}", headers=seller_a.h)).json()
    assert (prod["variants"][0]["on_hand"], prod["variants"][0]["reserved"]) == (3, 2)
    # cart is spent
    assert (await client.get("/v1/public/cart", headers=h)).status_code == 404
    # customer tracks by number + phone only
    host = {"X-Store-Host": h["X-Store-Host"]}
    assert (await client.get(f"/v1/public/orders/{number}", params={"phone": "9841234567"}, headers=host)).json()["status"] == "pending"
    assert (await client.get(f"/v1/public/orders/{number}", params={"phone": "9800000000"}, headers=host)).status_code == 404
    # seller lifecycle
    oid = (await client.get("/v1/store/orders", headers=seller_a.h)).json()[0]["id"]
    s = lambda st: client.post(f"/v1/store/orders/{oid}/status", json={"status": st}, headers=seller_a.h)  # noqa: E731
    assert (await s("delivered")).status_code == 409  # cannot skip stages
    assert (await s("confirmed")).status_code == 200
    assert (await s("out_for_delivery")).status_code == 200
    done = (await s("delivered")).json()
    assert done["payment_status"] == "paid"
    prod = (await client.get(f"/v1/store/products/{p['id']}", headers=seller_a.h)).json()
    assert (prod["variants"][0]["on_hand"], prod["variants"][0]["reserved"]) == (1, 0)
    assert (await s("cancelled")).status_code == 409


async def test_cancel_releases_stock(client, seller_a, admin_token):
    p, vid, h = await shop(client, admin_token, seller_a, stock=2)
    await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 2}, headers=h)
    await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)
    oid = (await client.get("/v1/store/orders", headers=seller_a.h)).json()[0]["id"]
    await client.post(f"/v1/store/orders/{oid}/status", json={"status": "cancelled"}, headers=seller_a.h)
    v = (await client.get(f"/v1/store/products/{p['id']}", headers=seller_a.h)).json()["variants"][0]
    assert v["reserved"] == 0 and v["on_hand"] == 2


async def test_last_unit_cannot_be_sold_twice(client, seller_a, admin_token):
    p, vid, h1 = await shop(client, admin_token, seller_a, stock=1)
    host = {"X-Store-Host": h1["X-Store-Host"]}
    h2 = {**host, "X-Cart-Token": (await client.post("/v1/public/cart", headers=host)).json()["token"]}
    for h in (h1, h2):
        assert (await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 1}, headers=h)).status_code == 200
    r1, r2 = await asyncio.gather(
        client.post("/v1/public/checkout", json=CHECKOUT, headers=h1),
        client.post("/v1/public/checkout", json=CHECKOUT, headers=h2),
    )
    assert sorted([r1.status_code, r2.status_code]) == [201, 409]
    v = (await client.get(f"/v1/store/products/{p['id']}", headers=seller_a.h)).json()["variants"][0]
    assert v["reserved"] == 1


async def test_checkout_validation(client, seller_a, admin_token):
    _, vid, h = await shop(client, admin_token, seller_a)
    assert (await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)).status_code == 422  # empty cart
    await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 1}, headers=h)
    assert (await client.post("/v1/public/checkout", json={**CHECKOUT, "phone": "abc"}, headers=h)).status_code == 422
    assert (await client.post("/v1/public/checkout", json=CHECKOUT, headers={"X-Store-Host": h["X-Store-Host"]})).status_code == 404


async def test_orders_and_carts_isolated(client, seller_a, seller_b, admin_token):
    _, vid, ha = await shop(client, admin_token, seller_a)
    _, vidb, hb = await shop(client, admin_token, seller_b, sku="B1")
    await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 1}, headers=ha)
    await client.post("/v1/public/checkout", json=CHECKOUT, headers=ha)
    assert (await client.get("/v1/store/orders", headers=seller_b.h)).json() == []
    oid = (await client.get("/v1/store/orders", headers=seller_a.h)).json()[0]["id"]
    assert (await client.post(f"/v1/store/orders/{oid}/status", json={"status": "confirmed"}, headers=seller_b.h)).status_code == 404
    # store A's cart token and variant do nothing on store B
    cross = {"X-Store-Host": hb["X-Store-Host"], "X-Cart-Token": ha["X-Cart-Token"]}
    assert (await client.get("/v1/public/cart", headers=cross)).status_code == 404
    assert (await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 1}, headers=hb)).status_code == 404


async def test_settings_logo_and_template(client, seller_a, seller_b):
    r = await client.patch("/v1/store/settings", json={"theme": {"template": "boutique", "primary": "#b8145a", "tagline": "Hi"}, "shipping_fee": "150"}, headers=seller_a.h)
    assert r.status_code == 200 and r.json()["theme"]["template"] == "boutique" and float(r.json()["shipping_fee"]) == 150
    assert (await client.patch("/v1/store/settings", json={"theme": {"template": "nope"}}, headers=seller_a.h)).status_code == 422
    assert (await client.patch("/v1/store/settings", json={"theme": {"primary": "red"}}, headers=seller_a.h)).status_code == 422
    foreign = f"/media/{seller_b.store['id']}/x.webp"
    assert (await client.patch("/v1/store/settings", json={"logo_url": foreign}, headers=seller_a.h)).status_code == 422


async def test_tracking_and_analytics(client, seller_a, seller_b, admin_token):
    p, vid, h = await shop(client, admin_token, seller_a, stock=9, shipping_fee="100")
    host = {"X-Store-Host": h["X-Store-Host"]}
    for visitor, path in [("aaaaaaaa1", "/"), ("aaaaaaaa1", "/products/blue-kurta"), ("bbbbbbbb2", "/")]:
        assert (await client.post("/v1/public/track", json={"visitor": visitor, "path": path}, headers=host)).status_code == 204
    assert (await client.post("/v1/public/track", json={"visitor": "x", "path": "no-slash"}, headers=host)).status_code == 422
    await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 2}, headers=h)
    await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)
    a = (await client.get("/v1/store/analytics?days=30", headers=seller_a.h)).json()
    assert a["orders"] == 1 and a["sales"] == 3100.0 and a["visitors"] == 2 and a["conversion"] == 50.0
    assert a["avg_order"] == 3100.0 and a["top_products"][0]["units"] == 2 and a["top_cities"][0]["city"] == "Kathmandu"
    assert len(a["series"]) == 30 and a["series"][-1]["orders"] == 1 and a["status"] == {"pending": 1}
    assert a["top_pages"][0]["path"] == "/products/blue-kurta"
    assert a["funnel"] == {"visitors": 2, "product_viewers": 1, "orders": 1} and a["customers"] == {"new": 1, "returning": 0}
    assert a["units"] == 2 and a["to_collect"] == 3100.0 and sum(c["orders"] for c in a["heatmap"]) == 1
    assert len(a["series_prev"]) == 30 and a["previous"]["orders"] == 0 and a["delta"]["sales"] is None
    r = (await client.get("/v1/store/analytics", params={"date_from": "2026-01-01", "date_to": "2026-01-10"}, headers=seller_a.h)).json()
    assert (r["from"], r["to"], r["days"], len(r["series"]), r["orders"]) == ("2026-01-01", "2026-01-10", 10, 10, 0)
    x = await client.get("/v1/store/analytics/export?days=7", headers=seller_a.h)
    assert x.status_code == 200 and x.content[:2] == b"PK"
    # another store sees none of it
    b = (await client.get("/v1/store/analytics?days=30", headers=seller_b.h)).json()
    assert b["orders"] == 0 and b["visitors"] == 0 and b["top_products"] == []
    # cancelled orders leave sales
    oid = (await client.get("/v1/store/orders", headers=seller_a.h)).json()[0]["id"]
    await client.post(f"/v1/store/orders/{oid}/status", json={"status": "cancelled"}, headers=seller_a.h)
    assert (await client.get("/v1/store/analytics?days=30", headers=seller_a.h)).json()["sales"] == 0


async def test_path_mode_resolves_by_slug(client, seller_a, seller_b, admin_token, monkeypatch):
    from app.core.config import get_settings
    await activate(client, admin_token, seller_a)
    await client.post("/v1/store/products", json=PRODUCT, headers=seller_a.h)
    slug = seller_a.store["slug"]
    monkeypatch.setattr(get_settings(), "routing_mode", "subdomain")
    # subdomain mode ignores the slug header: no host given means nothing resolves
    assert (await client.get("/v1/public/store", headers={"X-Store-Slug": slug, "X-Store-Host": "nope.localhost"})).status_code == 404
    monkeypatch.setattr(get_settings(), "routing_mode", "path")
    r = await client.get("/v1/public/products", headers={"X-Store-Slug": slug})
    assert r.status_code == 200 and [p["slug"] for p in r.json()] == ["blue-kurta"]
    assert (await client.get("/v1/public/store", headers={"X-Store-Slug": "no-such-shop"})).status_code == 404
    # a pending store is not served by slug either
    assert (await client.get("/v1/public/store", headers={"X-Store-Slug": seller_b.store["slug"]})).status_code == 404
    # cart and checkout work through the slug and stay inside that store
    h = {"X-Store-Slug": slug}
    token = (await client.post("/v1/public/cart", headers=h)).json()["token"]
    vid = (await client.get("/v1/public/products", headers=h)).json()[0]["variants"][0]["id"]
    assert (await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 1}, headers={**h, "X-Cart-Token": token})).status_code == 200
    assert (await client.post("/v1/public/checkout", json=CHECKOUT, headers={**h, "X-Cart-Token": token})).status_code == 201


async def test_order_page_filters_bulk_and_export(client, seller_a, admin_token):
    from io import BytesIO
    from openpyxl import load_workbook
    _, vid, h = await shop(client, admin_token, seller_a, stock=20)
    for name, city in [("Sita Rai", "Kathmandu"), ("Ram Thapa", "Pokhara"), ("Gita KC", "Kathmandu")]:
        cart = (await client.post("/v1/public/cart", headers={"X-Store-Host": h["X-Store-Host"]})).json()
        hh = {**h, "X-Cart-Token": cart["token"]}
        await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 1}, headers=hh)
        assert (await client.post("/v1/public/checkout", json={**CHECKOUT, "name": name, "city": city}, headers=hh)).status_code == 201
    s = seller_a.h
    get = lambda **q: client.get("/v1/store/orders/page", params=q, headers=s)  # noqa: E731
    page = (await get()).json()
    assert page["total"] == 3 and page["counts"]["pending"] == 3 and page["counts"]["open"] == 3
    assert page["cities"][0] == "Kathmandu"
    assert [o["customer_name"] for o in (await get(q="ram")).json()["items"]] == ["Ram Thapa"]
    assert (await get(city="kathmandu")).json()["total"] == 2
    assert [o["customer_name"] for o in (await get(sort="customer")).json()["items"]] == ["Gita KC", "Ram Thapa", "Sita Rai"]
    first, last = page["items"][-1], page["items"][0]

    r = (await client.post("/v1/store/orders/bulk-status", json={"ids": [first["id"], last["id"]], "status": "confirmed"}, headers=s)).json()
    assert len(r["updated"]) == 2 and r["skipped"] == []
    r = (await client.post("/v1/store/orders/bulk-status", json={"ids": [first["id"], page["items"][1]["id"]], "status": "out_for_delivery"}, headers=s)).json()
    assert r["updated"] == [first["number"]] and r["skipped"] == [page["items"][1]["number"]]  # still pending, can't skip a step
    f = (await get(status="confirmed")).json()
    assert f["total"] == 1 and f["counts"]["all"] == 3  # counts ignore the status filter
    assert (await client.get(f"/v1/store/orders/{first['id']}", headers=s)).json()["status"] == "out_for_delivery"

    x = await client.get("/v1/store/orders/export", params={"city": "Kathmandu"}, headers=s)
    assert x.status_code == 200 and x.headers["content-type"].startswith("application/vnd.openxmlformats")
    wb = load_workbook(BytesIO(x.content))
    assert wb.sheetnames == ["Orders", "Items"]
    rows = [r for r in wb["Orders"].iter_rows(min_row=5, values_only=True) if isinstance(r[0], int)]
    assert sorted(r[4] for r in rows) == ["Gita KC", "Sita Rai"]
