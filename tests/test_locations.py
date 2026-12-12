from app.services import nepal
from tests.test_orders import CHECKOUT, shop


def test_city_matching():
    assert nepal.district_for("Pokhara-8, Lakeside") == "Kaski"
    assert nepal.district_for("Biratnagar Metropolitan City") == "Morang"
    assert nepal.district_for("chitwan") == "Chitawan"
    assert nepal.district_for("Nowhere town") is None
    assert nepal.province_for("Kaski") == "4" and len(nepal.DISTRICTS) == 77


async def test_locations_group_by_province_district_city(client, seller_a, admin_token):
    _, vid, host = await shop(client, admin_token, seller_a, stock=20, price="1000.00", sku="LOC-1")

    async def order(city, phone, qty=1, cancel=False):
        h = {**host, "X-Cart-Token": (await client.post("/v1/public/cart", headers=host)).json()["token"]}
        await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": qty}, headers=h)
        r = await client.post("/v1/public/checkout", json={**CHECKOUT, "city": city, "phone": phone}, headers=h)
        assert r.status_code == 201, r.text
        if cancel:  # the newest order is the one just placed
            oid = (await client.get("/v1/store/orders", headers=seller_a.h)).json()[0]["id"]
            assert (await client.post(f"/v1/store/orders/{oid}/status", json={"status": "cancelled"}, headers=seller_a.h)).status_code == 200

    await order("Pokhara", "9800000001", 2)
    await order("Lekhnath", "9800000002")
    await order("Butwal", "9800000003")
    await order("Butwal", "9800000003", cancel=True)
    await order("Mystery Village", "9800000004")

    r = await client.get("/v1/store/analytics/locations?days=30", headers=seller_a.h)
    assert r.status_code == 200, r.text
    d = r.json()
    kaski = next(x for x in d["districts"] if x["name"] == "Kaski")
    assert (kaski["orders"], kaski["sales"], kaski["customers"], kaski["province"]) == (2, 3000, 2, "4")
    rup = next(x for x in d["districts"] if x["name"] == "Rupandehi")
    assert rup["orders"] == 1 and rup["cancel_rate"] == 50.0
    assert d["provinces"][0]["name"] == "Gandaki" and d["provinces"][0]["share"] == 60.0
    assert d["unknown"]["orders"] == 1 and d["unknown"]["examples"] == ["Mystery Village"]
    assert {c["city"] for c in d["cities"]} == {"Pokhara", "Lekhnath", "Butwal", "Mystery Village"}


async def test_locations_need_full_analytics(client, admin_token):
    from tests.conftest import activate, make_seller
    s = await make_seller(client, plan=None)
    await activate(client, admin_token, s)
    r = await client.get("/v1/store/analytics/locations", headers=s.h)
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "analytics_full"
