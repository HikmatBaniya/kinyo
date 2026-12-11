"""Customers are grouped from orders by phone digits; filters, segments, detail and export."""
from io import BytesIO

from openpyxl import load_workbook

from tests.test_orders import CHECKOUT, shop


async def _order(client, h, vid, qty=1, **who):
    cart = (await client.post("/v1/public/cart", headers={"X-Store-Host": h["X-Store-Host"]})).json()
    hh = {**h, "X-Cart-Token": cart["token"]}
    await client.put("/v1/public/cart/items", json={"variant_id": vid, "quantity": qty}, headers=hh)
    r = await client.post("/v1/public/checkout", json={**CHECKOUT, **who}, headers=hh)
    assert r.status_code == 201, r.text
    return r.json()


async def test_customers_grouped_by_phone(client, seller_a, admin_token):
    _, vid, h = await shop(client, admin_token, seller_a, stock=50, price="1000.00")
    # Same person, phone typed two ways; the latest name and city win.
    await _order(client, h, vid, phone="98-41234567", name="Sita", city="Lalitpur")
    await _order(client, h, vid, qty=2, phone="9841234567", name="Sita Rai", city="Kathmandu")
    await _order(client, h, vid, phone="9800000001", name="Ram Thapa", city="Pokhara")
    s = seller_a.h
    get = lambda **q: client.get("/v1/store/customers", params=q, headers=s)  # noqa: E731

    r = (await get(sort="spent")).json()
    assert r["total"] == 2 and r["summary"]["customers"] == 2 and r["summary"]["repeat"] == 1
    sita = r["items"][0]
    assert (sita["name"], sita["city"], sita["live_orders"], sita["spent"]) == ("Sita Rai", "Kathmandu", 2, "3000.00")
    assert r["counts"]["repeat"] == 1 and r["counts"]["one_time"] == 1 and r["counts"]["open"] == 2
    assert [c["name"] for c in (await get(q="98412")).json()["items"]] == ["Sita Rai"]
    assert [c["name"] for c in (await get(segment="one_time")).json()["items"]] == ["Ram Thapa"]
    assert [c["name"] for c in (await get(min_spent="2000")).json()["items"]] == ["Sita Rai"]
    assert (await get(city="pokhara")).json()["total"] == 1

    d = (await client.get(f"/v1/store/customers/{sita['key']}", headers=s)).json()
    assert d["orders"] == 2 and len(d["orders_list"]) == 2 and d["top_products"][0]["qty"] == 3
    assert (await client.get("/v1/store/customers/abc", headers=s)).status_code == 404

    x = await client.get("/v1/store/customers/export", headers=s)
    wb = load_workbook(BytesIO(x.content))
    names = [row[0] for row in wb["Customers"].iter_rows(min_row=5, values_only=True)]
    assert sorted(names) == ["Ram Thapa", "Sita Rai"]
