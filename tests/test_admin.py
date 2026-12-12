from tests.test_orders import CHECKOUT, shop


async def test_admin_overview_counts_every_store(client, seller_a, seller_b, admin_token):
    adm = {"Authorization": f"Bearer {admin_token}"}
    assert (await client.get("/v1/admin/overview", headers=seller_a.h)).status_code == 403
    assert (await client.get("/v1/admin/overview?days=12", headers=adm)).status_code == 422

    before = (await client.get("/v1/admin/overview", headers=adm)).json()

    # one order in each store; the admin sees both, though RLS hides each from the other
    for seller, sku in ((seller_a, "A-1"), (seller_b, "B-1")):
        _, vid, h = await shop(client, admin_token, seller, price="1000.00", sku=sku)
        await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 2}, headers=h)
        assert (await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)).status_code == 201

    r = await client.get("/v1/admin/overview", headers=adm)
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["period"]["orders"] - before["period"]["orders"] == 2
    assert after["all_time"]["sales"] - before["all_time"]["sales"] >= 4000
    assert len(after["series"]) == 30 and after["series"][-1]["orders"] >= 2
    assert after["stores"]["active"] >= 2
    names = {s["id"] for s in after["top_stores"]} | {s["id"] for s in after["recent_stores"]}
    assert seller_a.store["id"] in names or seller_b.store["id"] in names


async def test_admin_store_table_and_detail(client, seller_a, seller_b, admin_token):
    adm = {"Authorization": f"Bearer {admin_token}"}
    _, vid, h = await shop(client, admin_token, seller_a, price="500.00", sku="T-1")
    await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": 3}, headers=h)
    assert (await client.post("/v1/public/checkout", json=CHECKOUT, headers=h)).status_code == 201

    assert (await client.get("/v1/admin/stores/table", headers=seller_a.h)).status_code == 403
    rows = {r["id"]: r for r in (await client.get("/v1/admin/stores/table", headers=adm)).json()}
    a, b = rows[seller_a.store["id"]], rows[seller_b.store["id"]]
    assert a["orders"] == 1 and a["sales"] == 1500 and a["sales_30d"] == 1500 and a["last_order_at"]
    assert a["products"] == 1 and a["members"] == 1 and a["owner_email"]
    assert b["orders"] == 0 and b["sales"] == 0 and b["status"] == "pending"

    url = f"/v1/admin/stores/{seller_a.store['id']}/detail"
    assert (await client.get(url, headers=seller_b.h)).status_code == 403
    r = await client.get(url, headers=adm)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["store"]["slug"] == seller_a.store["slug"]
    assert d["all_time"]["orders"] == 1 and d["all_time"]["customers"] == 1 and d["all_time"]["open_orders"] == 1
    assert d["period"]["sales"] == 1500 and len(d["period"]["series"]) == 30
    assert [m["role"] for m in d["team"]] == ["owner"]
    assert len(d["recent_orders"]) == 1
    # seller_b's store is empty: nothing from seller_a leaks into it
    e = (await client.get(f"/v1/admin/stores/{seller_b.store['id']}/detail", headers=adm)).json()
    assert e["all_time"]["orders"] == 0 and e["recent_orders"] == []
    assert (await client.get("/v1/admin/stores/00000000-0000-0000-0000-000000000000/detail", headers=adm)).status_code == 404
