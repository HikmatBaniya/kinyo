from tests.conftest import activate, make_seller


async def test_defaults_until_published(client, seller_a, admin_token):
    await activate(client, admin_token, seller_a)
    h = seller_a.h
    r = await client.get("/v1/store/pages/home", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == 0 and body["customized"] is False and body["can_edit"] is True
    assert [s["type"] for s in body["published"]["sections"]] == ["banner", "products"]
    pub = await client.get("/v1/public/pages/layout", headers={"X-Store-Slug": seller_a.store["slug"]})
    assert [s["type"] for s in pub.json()["sections"]] == ["announcement", "header", "main", "footer"]


async def test_save_draft_publish_and_conflicts(client, seller_a, seller_b, admin_token):
    await activate(client, admin_token, seller_a)
    await activate(client, admin_token, seller_b)
    h, slug = seller_a.h, seller_a.store["slug"]
    doc = {"sections": [{"id": "products", "type": "products", "settings": {"grid": "dense"}},
                        {"id": "hero", "type": "banner", "settings": {"layout": "full", "title": "Hi"}}]}
    r = await client.put("/v1/store/pages/home", json={"doc": doc, "base_version": 0}, headers=h)
    assert r.status_code == 200 and r.json()["version"] == 1
    # the draft is not live yet
    pub = (await client.get("/v1/public/pages/home", headers={"X-Store-Slug": slug})).json()
    assert pub["sections"][0]["type"] == "banner"
    # saving from an old version is refused
    r = await client.put("/v1/store/pages/home", json={"doc": doc, "base_version": 0}, headers=h)
    assert r.status_code == 409
    r = await client.post("/v1/store/pages/home/publish", json={"base_version": 1}, headers=h)
    assert r.status_code == 200 and r.json()["customized"] is True and r.json()["version"] == 2
    pub = (await client.get("/v1/public/pages/home", headers={"X-Store-Slug": slug})).json()
    assert [s["id"] for s in pub["sections"]] == ["products", "hero"] and pub["sections"][1]["settings"]["layout"] == "full"
    # another store is untouched
    other = (await client.get("/v1/public/pages/home", headers={"X-Store-Slug": seller_b.store["slug"]})).json()
    assert [s["id"] for s in other["sections"]] == ["banner", "products"]
    assert (await client.get("/v1/store/pages/home", headers=seller_b.h)).json()["version"] == 0


async def test_bad_documents_are_refused(client, seller_a, seller_b):
    h = seller_a.h

    async def put(sections, kind="home"):
        return await client.put(f"/v1/store/pages/{kind}", json={"doc": {"sections": sections}, "base_version": 0}, headers=h)

    assert (await put([{"id": "b", "type": "banner"}])).status_code == 422  # no products section
    assert (await put([{"id": "p", "type": "products"}, {"id": "p", "type": "banner"}])).status_code == 422  # same id
    assert (await put([{"id": "p", "type": "products"}, {"id": "h", "type": "header"}])).status_code == 422  # wrong page
    assert (await put([{"id": "p", "type": "products"}, {"id": "x", "type": "script"}])).status_code == 422  # unknown type
    assert (await put([{"id": "p", "type": "products", "settings": {"onclick": "x"}}])).status_code == 422  # unknown setting
    assert (await put([{"id": "m", "type": "main", "hidden": True}], kind="layout")).status_code == 422
    assert (await put([{"id": "p", "type": "products"}] + [{"id": f"b{i}", "type": "banner"} for i in range(40)])).status_code == 422
    other = f"/media/{seller_b.store['id']}/x.webp"
    assert (await put([{"id": "p", "type": "products"}, {"id": "b", "type": "banner", "settings": {"image_url": other}}])).status_code == 422
    assert (await client.get("/v1/store/pages/footer", headers=h)).status_code == 422


async def test_site_editor_is_premium(client):
    s = await make_seller(client, plan="free")
    r = await client.get("/v1/store/pages/home", headers=s.h)
    assert r.status_code == 200 and r.json()["can_edit"] is False
    r = await client.put("/v1/store/pages/home", json={"doc": {"sections": [{"id": "p", "type": "products"}]}, "base_version": 0}, headers=s.h)
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "site_editor"


async def test_preview_token_shows_the_draft_only_for_its_store(client, seller_a, seller_b, admin_token):
    await activate(client, admin_token, seller_a)
    await activate(client, admin_token, seller_b)
    doc = {"sections": [{"id": "products", "type": "products"}, {"id": "hero", "type": "banner"}]}
    assert (await client.put("/v1/store/pages/home", json={"doc": doc, "base_version": 0}, headers=seller_a.h)).status_code == 200
    tok = (await client.post("/v1/store/pages/preview-token", headers=seller_a.h)).json()["token"]
    a, b = {"X-Store-Slug": seller_a.store["slug"]}, {"X-Store-Slug": seller_b.store["slug"]}
    first = lambda r: r.json()["sections"][0]["id"]  # noqa: E731
    assert first(await client.get("/v1/public/pages/home", headers=a)) == "banner"  # customers: still the published page
    assert first(await client.get("/v1/public/pages/home", headers={**a, "X-Page-Draft": tok})) == "products"  # the editor: the draft
    assert first(await client.get("/v1/public/pages/home", headers={**b, "X-Page-Draft": tok})) == "banner"  # another store ignores it
    assert first(await client.get("/v1/public/pages/home", headers={**a, "X-Page-Draft": "nonsense"})) == "banner"
    access = seller_a.h["Authorization"].split()[1]
    assert first(await client.get("/v1/public/pages/home", headers={**a, "X-Page-Draft": access})) == "banner"  # a sign-in token isn't a preview token
