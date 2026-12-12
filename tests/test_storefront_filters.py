"""Storefront filters: category, price, stock, sale, sort, and the facets that drive the filter bar."""
from tests.test_core import activate


def _p(title, price, sku, on_hand=5, compare=None, cols=(), featured=False):
    v = {"sku": sku, "price": str(price), "on_hand": on_hand}
    if compare:
        v["compare_at_price"] = str(compare)
    return {"title": title, "status": "published", "featured": featured, "collection_ids": list(cols), "variants": [v]}


async def test_filters_sort_and_facets(client, seller_a, seller_b, admin_token):
    await activate(client, admin_token, seller_a)
    h = seller_a.h
    shawls = (await client.post("/v1/store/collections", json={"title": "Shawls"}, headers=h)).json()
    hats = (await client.post("/v1/store/collections", json={"title": "Hats"}, headers=h)).json()
    for body in [
        _p("Pashmina", 5000, "F1", cols=[shawls["id"]], featured=True),
        _p("Silk shawl", 2500, "F2", compare=3000, cols=[shawls["id"]]),
        _p("Dhaka topi", 800, "F3", on_hand=0, cols=[hats["id"]]),
        _p("Wool cap", 1200, "F4", compare=1500, cols=[hats["id"]]),
    ]:
        assert (await client.post("/v1/store/products", json=body, headers=h)).status_code == 201
    await client.post("/v1/store/products", json={**_p("Hidden", 10, "F5"), "status": "draft"}, headers=h)

    host = {"X-Store-Host": f"{seller_a.store['slug']}.localhost"}
    get = lambda **q: client.get("/v1/public/products", params=q, headers=host)  # noqa: E731
    titles = lambda r: [p["title"] for p in r.json()]  # noqa: E731

    assert titles(await get())[0] == "Pashmina"  # featured first by default
    assert titles(await get(sort="price_asc")) == ["Dhaka topi", "Wool cap", "Silk shawl", "Pashmina"]
    assert titles(await get(sort="price_desc"))[0] == "Pashmina"
    assert set(titles(await get(collection="hats"))) == {"Dhaka topi", "Wool cap"}
    assert set(titles(await get(min_price=1000, max_price=3000))) == {"Wool cap", "Silk shawl"}
    assert "Dhaka topi" not in titles(await get(in_stock="true"))
    assert set(titles(await get(on_sale="true"))) == {"Silk shawl", "Wool cap"}
    assert titles(await get(collection="hats", on_sale="true", in_stock="true")) == ["Wool cap"]
    assert (await get(sort="nonsense")).status_code == 422

    f = (await client.get("/v1/public/facets", params={"collection": "shawls"}, headers=host)).json()
    assert f["total"] == 2 and f["total_all"] == 4  # drafts never count
    assert [(c["slug"], c["count"]) for c in f["collections"]] == [("hats", 2), ("shawls", 2)]
    assert float(f["price_min"]) == 800 and float(f["price_max"]) == 5000
    assert f["on_sale_count"] == 2 and f["in_stock_count"] == 3

    # owner turns filters on, picking which ones show
    theme = {"template": "market", "primary": "#14183a", "tagline": "", "filters": {"enabled": True, "stock": False}}
    r = await client.patch("/v1/store/settings", json={"theme": theme}, headers=h)
    filt = r.json()["theme"]["filters"]
    assert filt["enabled"] is True and filt["stock"] is False and filt["price"] is True
    assert (await client.get("/v1/public/store", headers=host)).json()["theme"]["filters"]["enabled"] is True


async def test_wishlist_slugs_filter(client, seller_a, seller_b, admin_token):
    """The wishlist page asks for its saved products by slug; drafts, other stores and junk never come back."""
    await activate(client, admin_token, seller_a)
    h = seller_a.h
    for body in [_p("Pashmina", 5000, "W1"), _p("Wool cap", 1200, "W2"), {**_p("Hidden", 10, "W3"), "status": "draft"}]:
        assert (await client.post("/v1/store/products", json=body, headers=h)).status_code == 201
    host = {"X-Store-Host": f"{seller_a.store['slug']}.localhost"}
    get = lambda s: client.get("/v1/public/products", params={"slugs": s}, headers=host)  # noqa: E731
    assert [p["slug"] for p in (await get("pashmina,hidden,nope")).json()] == ["pashmina"]
    assert {p["slug"] for p in (await get("pashmina,wool-cap")).json()} == {"pashmina", "wool-cap"}
    assert (await get("")).json() == []  # an empty wishlist is an empty list, not the whole catalogue
