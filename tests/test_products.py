"""Product management: one row per product, full edit with variants, filters, sorting, bulk actions."""
import pytest

pytestmark = pytest.mark.asyncio

NUGGETS = {
    "title": "Chicken Nuggets", "status": "published", "brand": "Crispy Co", "tags": ["Snacks", " frozen ", "snacks"],
    "variants": [
        {"sku": "CN-001", "title": "Regular", "price": "250", "on_hand": 10, "options": {"Size": "Regular"}},
        {"sku": "CN-002", "title": "Large", "price": "400", "compare_at_price": "450", "on_hand": 2, "options": {"Size": "Large"}},
        {"sku": "CN-003", "title": "Family Pack", "price": "650", "cost_price": "500", "on_hand": 0, "options": {"Size": "Family Pack"}},
    ],
}


async def test_one_row_per_product_and_filters(client, seller_a):
    h = seller_a.h
    p = (await client.post("/v1/store/products", json=NUGGETS, headers=h)).json()
    assert [v["sku"] for v in p["variants"]] == ["CN-001", "CN-002", "CN-003"]  # order kept
    assert p["tags"] == ["snacks", "frozen"]
    await client.post("/v1/store/products", json={"title": "Momo", "status": "draft", "variants": [{"sku": "MO-1", "price": "120", "on_hand": 0}]}, headers=h)

    page = (await client.get("/v1/store/products/page", headers=h)).json()
    assert page["total"] == 2 and len(page["items"]) == 2  # 4 SKUs, 2 products
    assert page["counts"]["published"] == 1 and page["counts"]["draft"] == 1 and page["counts"]["all"] == 2
    assert page["brands"] == ["Crispy Co"] and page["tags"] == ["frozen", "snacks"]

    get = lambda **q: client.get("/v1/store/products/page", params=q, headers=h)  # noqa: E731
    assert [i["title"] for i in (await get(q="CN-002")).json()["items"]] == ["Chicken Nuggets"]
    assert [i["title"] for i in (await get(availability="out_of_stock")).json()["items"]] == ["Momo"]
    assert sorted(i["title"] for i in (await get(availability="low_stock")).json()["items"]) == ["Chicken Nuggets", "Momo"]
    assert [i["title"] for i in (await get(min_price="600")).json()["items"]] == ["Chicken Nuggets"]
    assert [i["title"] for i in (await get(max_price="200")).json()["items"]] == ["Momo"]
    assert [i["title"] for i in (await get(sort="price_asc")).json()["items"]] == ["Momo", "Chicken Nuggets"]
    assert [i["title"] for i in (await get(sort="name_desc")).json()["items"]] == ["Momo", "Chicken Nuggets"]
    assert [i["title"] for i in (await get(tag="frozen")).json()["items"]] == ["Chicken Nuggets"]
    r = (await get(limit=1, offset=1)).json()
    assert r["total"] == 2 and len(r["items"]) == 1


async def test_edit_product_and_variants(client, seller_a):
    h = seller_a.h
    p = (await client.post("/v1/store/products", json=NUGGETS, headers=h)).json()
    vs = p["variants"]
    body = {
        "title": "Chicken Nuggets (Crispy)", "slug": "crispy-nuggets", "short_description": "Golden and crunchy",
        "featured": True,
        "variants": [
            {**{k: vs[1][k] for k in ("id", "sku", "title", "options")}, "price": "380", "on_hand": 7},  # moved first, repriced
            {"sku": "CN-004", "title": "Party Box", "price": "1200", "on_hand": 3},  # new
            # CN-001 and CN-003 removed
        ],
    }
    r = await client.patch(f"/v1/store/products/{p['id']}", json=body, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["title"] == "Chicken Nuggets (Crispy)" and out["slug"] == "crispy-nuggets" and out["featured"] is True
    assert [(v["sku"], v["price"], v["on_hand"]) for v in out["variants"]] == [("CN-002", "380.00", 7), ("CN-004", "1200.00", 3)]
    assert out["variants"][0]["id"] == vs[1]["id"]  # same row, so order history stays linked
    assert out["brand"] == "Crispy Co"  # untouched fields are kept

    # A removed SKU is free again; an SKU from another product is not.
    other = await client.post("/v1/store/products", json={"title": "X", "variants": [{"sku": "CN-001", "price": "1"}]}, headers=h)
    assert other.status_code == 201
    clash = await client.patch(f"/v1/store/products/{p['id']}", json={"variants": [{"sku": "CN-001", "price": "1"}]}, headers=h)
    assert clash.status_code == 409
    dup = await client.patch(f"/v1/store/products/{p['id']}", json={"variants": [{"sku": "A", "price": "1"}, {"sku": "a", "price": "2"}]}, headers=h)
    assert dup.status_code == 422
    sale = await client.patch(f"/v1/store/products/{p['id']}", json={"variants": [{"sku": "S", "price": "10", "compare_at_price": "5"}]}, headers=h)
    assert sale.status_code == 422
    taken_slug = await client.patch(f"/v1/store/products/{other.json()['id']}", json={"slug": "crispy-nuggets"}, headers=h)
    assert taken_slug.status_code == 409


async def test_bulk_and_permanent_delete(client, seller_a):
    h = seller_a.h
    a = (await client.post("/v1/store/products", json={"title": "A", "variants": [{"sku": "BA", "price": "1"}]}, headers=h)).json()
    b = (await client.post("/v1/store/products", json={"title": "B", "variants": [{"sku": "BB", "price": "1"}]}, headers=h)).json()
    r = await client.post("/v1/store/products/bulk", json={"ids": [a["id"], b["id"]], "action": "publish"}, headers=h)
    assert r.json() == {"updated": 2, "skipped": 0}
    page = (await client.get("/v1/store/products/page", params={"status": "published"}, headers=h)).json()
    assert page["total"] == 2
    assert (await client.delete(f"/v1/store/products/{a['id']}", params={"permanent": "true"}, headers=h)).status_code == 204
    assert (await client.get(f"/v1/store/products/{a['id']}", headers=h)).status_code == 404


async def test_cost_price_stays_private(client, seller_a, admin_token):
    from tests.conftest import PRODUCT, activate
    await activate(client, admin_token, seller_a)
    await client.post("/v1/store/products", json=NUGGETS, headers=seller_a.h)
    r = await client.get("/v1/public/products/chicken-nuggets", headers={"X-Store-Slug": seller_a.store["slug"]})
    assert r.status_code == 200
    assert all(v["cost_price"] is None for v in r.json()["variants"])
    assert r.json()["variants"][1]["compare_at_price"] == "450.00"


async def test_categories_on_create_and_update(client, seller_a):
    h = seller_a.h
    c = (await client.post("/v1/store/collections", json={"title": "Pantry"}, headers=h)).json()
    r = await client.post("/v1/store/products", json={"title": "Honey", "collection_ids": [c["id"]], "variants": [{"sku": "HON-1", "price": "9"}]}, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["collection_ids"] == [c["id"]]
    page = (await client.get("/v1/store/products/page", params={"collection": c["id"]}, headers=h)).json()
    assert [i["title"] for i in page["items"]] == ["Honey"]
    r = await client.patch(f"/v1/store/products/{r.json()['id']}", json={"collection_ids": []}, headers=h)
    assert r.status_code == 200 and r.json()["collection_ids"] == []


async def test_categories_counts_rename_delete(client, seller_a, admin_token):
    from tests.conftest import PRODUCT, activate
    await activate(client, admin_token, seller_a)
    c = (await client.post("/v1/store/collections", json={"title": "Kurtas"}, headers=seller_a.h)).json()
    empty = (await client.post("/v1/store/collections", json={"title": "Empty"}, headers=seller_a.h)).json()
    for status in ("published", "draft", "archived"):
        r = await client.post("/v1/store/products", json={**PRODUCT, "status": status, "collection_ids": [c["id"]],
                              "variants": [{"sku": f"K-{status}", "title": "M", "price": "100", "on_hand": 1}]}, headers=seller_a.h)
        assert r.status_code == 201, r.text
    rows = {x["id"]: x for x in (await client.get("/v1/store/collections", headers=seller_a.h)).json()}
    assert (rows[c["id"]]["products"], rows[c["id"]]["published"]) == (2, 1)  # archived not counted
    assert rows[empty["id"]]["products"] == 0

    r = await client.patch(f"/v1/store/collections/{c['id']}", json={"title": "Kurta sets"}, headers=seller_a.h)
    assert r.status_code == 200 and r.json()["title"] == "Kurta sets" and r.json()["slug"] == c["slug"]
    assert (await client.delete(f"/v1/store/collections/{empty['id']}", headers=seller_a.h)).status_code == 204
    assert {x["id"] for x in (await client.get("/v1/store/collections", headers=seller_a.h)).json()} == {c["id"]}

    # the public storefront lists categories without counts
    pub = await client.get("/v1/public/collections", headers={"X-Store-Host": f"{seller_a.store['slug']}.localhost"})
    assert pub.status_code == 200 and pub.json() == [{"id": c["id"], "title": "Kurta sets", "slug": c["slug"]}]
