"""Coupons: seller CRUD, applying a code to a cart, checkout totals, usage limits, isolation."""
from datetime import UTC, datetime, timedelta

from tests.conftest import PRODUCT
from tests.test_orders import CHECKOUT, shop


async def mk(client, seller, **kw):
    body = {"code": "SAVE10", "kind": "percent", "value": "10", **kw}
    return await client.post("/v1/store/coupons", json=body, headers=seller.h)


async def fill(client, h, vid, qty=1):
    return (await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": qty}, headers=h)).json()


async def apply(client, h, code):
    return await client.put("/v1/public/cart/coupon", json={"code": code}, headers=h)


async def test_seller_crud_and_validation(client, seller_a, seller_b, admin_token):
    r = await mk(client, seller_a, code=" save 10 ")
    assert r.status_code == 201, r.text
    c = r.json()
    assert (c["code"], c["status"], c["summary"], c["used_count"]) == ("SAVE10", "active", "10% off", 0)
    assert (await mk(client, seller_a, code="save10")).status_code == 409  # same code, any case
    assert (await mk(client, seller_a, code="NOPE", value="150")).status_code == 422  # over 100%
    assert (await mk(client, seller_a, code="X")).status_code == 422  # too short
    assert (await mk(client, seller_a, code="BAD CODE!")).status_code == 422
    assert (await mk(client, seller_a, code="LATE", starts_at="2030-02-01T00:00:00Z", expires_at="2030-01-01T00:00:00Z")).status_code == 422
    # another store can reuse the same code, and never sees ours
    assert (await mk(client, seller_b)).status_code == 201
    assert len((await client.get("/v1/store/coupons", headers=seller_a.h)).json()) == 1
    assert (await client.patch(f"/v1/store/coupons/{c['id']}", json={"active": False}, headers=seller_b.h)).status_code == 404
    r = await client.patch(f"/v1/store/coupons/{c['id']}", json={"active": False, "value": "15"}, headers=seller_a.h)
    assert r.json()["status"] == "paused" and r.json()["summary"] == "15% off"
    assert (await client.delete(f"/v1/store/coupons/{c['id']}", headers=seller_a.h)).status_code == 204
    assert (await client.get("/v1/store/coupons", headers=seller_a.h)).json() == []


async def test_percent_cap_fixed_and_minimum(client, seller_a, admin_token):
    _, vid, h = await shop(client, admin_token, seller_a, stock=20, shipping_fee="100")
    await mk(client, seller_a, code="TEN", value="10", max_discount="200")
    await mk(client, seller_a, code="FLAT", kind="fixed", value="500", min_subtotal="2000")
    await mk(client, seller_a, code="HUGE", kind="fixed", value="99999")
    await fill(client, h, vid, 1)  # 1500
    r = await apply(client, h, "ten")  # lower case is fine
    c = r.json()
    assert r.status_code == 200 and (c["discount"], c["total"], c["coupon_code"], c["coupon_ok"]) == ("150.00", "1450.00", "TEN", True)
    assert c["coupon_note"] == "10% off, up to Rs 200"
    c = await fill(client, h, vid, 4)  # 6000 -> 10% would be 600, capped at 200
    assert (c["discount"], c["total"]) == ("200.00", "5900.00")
    r = await apply(client, h, "FLAT")
    assert r.json()["discount"] == "500.00"
    await fill(client, h, vid, 1)  # back under the minimum: the code shows why it stopped working
    c = (await client.get("/v1/public/cart", headers=h)).json()
    assert (c["coupon_ok"], c["discount"]) == (False, "0.00") and "2,000" in c["coupon_note"]
    r = await apply(client, h, "FLAT")
    assert r.status_code == 422 and "2,000" in r.json()["detail"]
    r = await apply(client, h, "HUGE")  # a fixed amount can never push the total below the delivery fee
    assert (r.json()["discount"], r.json()["total"]) == ("1500.00", "100.00")
    r = await client.delete("/v1/public/cart/coupon", headers=h)
    assert (r.json()["coupon_code"], r.json()["discount"], r.json()["total"]) == (None, "0.00", "1600.00")
    assert (await apply(client, h, "NOSUCH")).status_code == 422


async def test_free_shipping_uses_discounted_subtotal(client, seller_a, admin_token):
    _, vid, h = await shop(client, admin_token, seller_a, stock=20, shipping_fee="100", free_shipping_over="3000")
    await mk(client, seller_a, code="TEN")
    c = await fill(client, h, vid, 2)  # 3000: free delivery
    assert c["shipping"] == "0.00"
    c = (await apply(client, h, "TEN")).json()  # 2700 after the code: delivery is charged again
    assert (c["discount"], c["shipping"], c["total"]) == ("300.00", "100.00", "2800.00")


async def test_checkout_records_discount_and_cancel_gives_use_back(client, seller_a, admin_token):
    _, vid, h = await shop(client, admin_token, seller_a, stock=10, shipping_fee="100")
    cp = (await mk(client, seller_a, code="ONCE", usage_limit=1)).json()
    await fill(client, h, vid, 2)  # 3000
    await apply(client, h, "ONCE")
    r = await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)
    assert r.status_code == 201, r.text
    assert (float(r.json()["discount"]), float(r.json()["total"])) == (300.0, 2800.0)
    order = (await client.get("/v1/store/orders", headers=seller_a.h)).json()[0]
    assert (order["subtotal"], order["discount"], order["coupon_code"], order["total"]) == ("3000.00", "300.00", "ONCE", "2800.00")
    got = (await client.get("/v1/store/coupons", headers=seller_a.h)).json()[0]
    assert (got["used_count"], got["status"]) == (1, "used_up")
    # the limit is spent: a new cart cannot use it
    host = {"X-Store-Host": h["X-Store-Host"]}
    cart2 = (await client.post("/v1/public/cart", headers=host)).json()
    h2 = {**host, "X-Cart-Token": cart2["token"]}
    await fill(client, h2, vid, 1)
    r = await apply(client, h2, "ONCE")
    assert r.status_code == 422 and "fully used" in r.json()["detail"]
    # cancelling the order gives the use back
    await client.post(f"/v1/store/orders/{order['id']}/status", json={"status": "cancelled"}, headers=seller_a.h)
    assert (await client.get("/v1/store/coupons", headers=seller_a.h)).json()[0]["used_count"] == 0
    assert (await apply(client, h2, "ONCE")).status_code == 200
    # past orders keep their numbers when the coupon is edited or deleted
    await client.delete(f"/v1/store/coupons/{cp['id']}", headers=seller_a.h)
    o = (await client.get("/v1/store/orders", headers=seller_a.h)).json()[0]
    assert (o["discount"], o["coupon_code"]) == ("300.00", "ONCE")


async def test_checkout_blocks_a_code_that_stopped_working(client, seller_a, admin_token):
    _, vid, h = await shop(client, admin_token, seller_a, stock=10)
    cp = (await mk(client, seller_a, code="GONE")).json()
    await fill(client, h, vid, 1)
    await apply(client, h, "GONE")
    await client.patch(f"/v1/store/coupons/{cp['id']}", json={"active": False}, headers=seller_a.h)
    r = await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["coupon"] is True  # never charge a price the shopper did not see
    await client.delete("/v1/public/cart/coupon", headers=h)
    assert (await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)).status_code == 201


async def test_expired_scheduled_and_other_store(client, seller_a, seller_b, admin_token):
    _, vid, h = await shop(client, admin_token, seller_a, stock=10)
    now = datetime.now(UTC)
    await mk(client, seller_a, code="OLD", expires_at=(now - timedelta(days=1)).isoformat(), starts_at=(now - timedelta(days=9)).isoformat())
    await mk(client, seller_a, code="SOON", starts_at=(now + timedelta(days=2)).isoformat())
    await mk(client, seller_b, code="THEIRS")
    await fill(client, h, vid, 1)
    r = await apply(client, h, "OLD")
    assert r.status_code == 422 and "expired" in r.json()["detail"]
    r = await apply(client, h, "SOON")
    assert r.status_code == 422 and "not active yet" in r.json()["detail"]
    assert (await apply(client, h, "THEIRS")).status_code == 422  # another store's code does not exist here
    assert {c["code"]: c["status"] for c in (await client.get("/v1/store/coupons", headers=seller_a.h)).json()} == {"OLD": "expired", "SOON": "scheduled"}
