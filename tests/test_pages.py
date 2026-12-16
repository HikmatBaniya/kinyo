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
    put = {"doc": {"sections": [{"id": "p", "type": "products"}]}, "base_version": 0}
    for method, url, body in [
        ("GET", "/v1/store/pages/home", None), ("GET", "/v1/store/pages", None), ("PUT", "/v1/store/pages/home", put),
        ("POST", "/v1/store/pages/home/publish", {"base_version": 0}), ("GET", "/v1/store/pages/history", None),
        ("GET", "/v1/store/pages/export", None), ("POST", "/v1/store/pages/preview-token", None),
        ("GET", "/v1/store/saved-sections", None), ("DELETE", "/v1/store/pages/p:about", None),
    ]:
        r = await client.request(method, url, json=body, headers=s.h)
        assert r.status_code == 402, (url, r.status_code)
        assert r.json()["detail"]["code"] == "upgrade_required" and r.json()["detail"]["feature"] == "site_editor"


async def test_pro_plan_has_no_site_editor(client):
    s = await make_seller(client, plan="pro")
    r = await client.get("/v1/store/pages/home", headers=s.h)
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "site_editor"


async def test_downgrade_hides_the_custom_site_until_upgrade(client, seller_a, admin_token):
    await activate(client, admin_token, seller_a)
    h, pub = seller_a.h, {"X-Store-Slug": seller_a.store["slug"]}
    adm = {"Authorization": f"Bearer {admin_token}"}
    home = {"sections": [{"id": "p", "type": "products"}, {"id": "b", "type": "banner"}]}
    layout = (await client.get("/v1/store/pages/layout", headers=h)).json()
    layout_doc = {**layout["draft"], "styles": {"primary": "#123456"}}
    about = {"title": "About", "sections": [{"id": "t", "type": "rich_text"}]}
    for kind, doc in [("home", home), ("layout", layout_doc), ("p:about", about)]:
        cur = (await client.get(f"/v1/store/pages/{kind}", headers=h)).json() if kind != "p:about" else {"version": 0}
        v = (await client.put(f"/v1/store/pages/{kind}", json={"doc": doc, "base_version": cur["version"]}, headers=h)).json()["version"]
        assert (await client.post(f"/v1/store/pages/{kind}/publish", json={"base_version": v}, headers=h)).status_code == 200, kind
    styled = (await client.get("/v1/public/store", headers=pub)).json()["theme"]
    assert (await client.get("/v1/public/pages/home", headers=pub)).json()["sections"][0]["type"] == "products"

    plans_list = (await client.get("/v1/admin/plans", headers=adm)).json()["plans"]
    pro = next(p["id"] for p in plans_list if p["code"] == "pro")
    business = next(p["id"] for p in plans_list if p["code"] == "business")
    assert (await client.put(f"/v1/admin/stores/{seller_a.store['id']}/plan", json={"plan_id": pro}, headers=adm)).status_code == 200
    # customers get the template's defaults; added pages disappear; the editor is closed
    assert [x["type"] for x in (await client.get("/v1/public/pages/home", headers=pub)).json()["sections"]] == ["banner", "products"]
    assert (await client.get("/v1/public/pages/p:about", headers=pub)).status_code == 404
    assert (await client.get("/v1/public/store", headers=pub)).json()["theme"] != styled
    assert (await client.get("/v1/store/pages/home", headers=h)).status_code == 402

    # upgrading again brings everything back untouched
    assert (await client.put(f"/v1/admin/stores/{seller_a.store['id']}/plan", json={"plan_id": business}, headers=adm)).status_code == 200
    assert (await client.get("/v1/public/pages/home", headers=pub)).json()["sections"][0]["type"] == "products"
    assert (await client.get("/v1/public/pages/p:about", headers=pub)).status_code == 200
    assert (await client.get("/v1/public/store", headers=pub)).json()["theme"] == styled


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


async def test_content_sections_and_blocks(client, seller_a, seller_b):
    h = seller_a.h

    async def put(extra, base=0):
        doc = {"sections": [{"id": "p", "type": "products"}, *extra]}
        return await client.put("/v1/store/pages/home", json={"doc": doc, "base_version": base}, headers=h)

    good = [
        {"id": "about", "type": "rich_text", "settings": {"heading": "Our story", "body": "Line one\n\nLine two", "button": "Shop", "link": "/products/hat"}},
        {"id": "it", "type": "image_text", "settings": {"heading": "Handmade", "link": "https://example.com/x", "image_side": "right"}},
        {"id": "g", "type": "gallery", "settings": {"columns": "3"}, "blocks": [{"id": "i1", "type": "image", "settings": {"caption": "A"}}]},
        {"id": "t", "type": "testimonials", "blocks": [{"id": "q1", "type": "quote", "settings": {"quote": "Great", "name": "Sita"}}]},
        {"id": "f", "type": "faq", "blocks": [{"id": "a", "type": "question", "settings": {"question": "COD?", "answer": "Yes"}}]},
        {"id": "v", "type": "video", "settings": {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}},
        {"id": "c", "type": "contact", "settings": {"phone": "+977 9800000000", "email": "shop@example.com"}},
    ]
    r = await put(good)
    assert r.status_code == 200, r.text
    assert [s["type"] for s in r.json()["draft"]["sections"]][1:] == ["rich_text", "image_text", "gallery", "testimonials", "faq", "video", "contact"]
    v = r.json()["version"]

    bad = [
        [{"id": "x", "type": "rich_text", "settings": {"link": "javascript:alert(1)"}}],
        [{"id": "x", "type": "rich_text", "settings": {"link": "//evil.example"}}],
        [{"id": "x", "type": "image_text", "settings": {"link": "data:text/html,hi"}}],
        [{"id": "x", "type": "video", "settings": {"url": "https://evil.example/watch?v=dQw4w9WgXcQ"}}],
        [{"id": "x", "type": "contact", "settings": {"phone": "<script>"}}],
        [{"id": "x", "type": "faq", "blocks": [{"id": "a", "type": "question"}, {"id": "a", "type": "question"}]}],  # same item id
        [{"id": "x", "type": "faq", "blocks": [{"id": "a", "type": "image"}]}],  # wrong item type
        [{"id": "x", "type": "gallery", "blocks": [{"id": f"i{n}", "type": "image"} for n in range(13)]}],  # too many
        [{"id": "x", "type": "rich_text", "settings": {"heading": "x" * 121}}],
    ]
    for extra in bad:
        assert (await put(extra, v)).status_code == 422, extra
    other = f"/media/{seller_b.store['id']}/x.webp"
    r = await put([{"id": "g", "type": "gallery", "blocks": [{"id": "i", "type": "image", "settings": {"image_url": other}}]}], v)
    assert r.status_code == 422  # another store's photo inside a block
    # content sections can't go in the layout
    r = await client.put("/v1/store/pages/layout", json={"doc": {"sections": [{"id": "m", "type": "main"}, {"id": "f", "type": "faq"}]}, "base_version": 0}, headers=h)
    assert r.status_code == 422


async def test_site_styles_draft_and_publish(client, seller_a, admin_token):
    await activate(client, admin_token, seller_a)
    h, pub = seller_a.h, {"X-Store-Slug": seller_a.store["slug"]}
    before = (await client.get("/v1/public/store", headers=pub)).json()["theme"]
    layout = (await client.get("/v1/store/pages/layout", headers=h)).json()
    doc = {**layout["draft"], "styles": {"primary": "#0f766e", "tokens": {"headingFont": "serif", "radius": 4, "button": "pill"}}}
    r = await client.put("/v1/store/pages/layout", json={"doc": doc, "base_version": layout["version"]}, headers=h)
    assert r.status_code == 200, r.text
    # customers still see the old look until publish
    assert (await client.get("/v1/public/store", headers=pub)).json()["theme"] == before
    # the editor's preview sees the draft styles
    tok = (await client.post("/v1/store/pages/preview-token", headers=h)).json()["token"]
    t = (await client.get("/v1/public/store", headers={**pub, "X-Page-Draft": tok})).json()["theme"]
    assert t["primary"] == "#0f766e" and t["design"]["tokens"]["headingFont"] == "serif" and t["design"]["tokens"]["radius"] == 4
    assert (await client.post("/v1/store/pages/layout/publish", json={"base_version": r.json()["version"]}, headers=h)).status_code == 200
    t = (await client.get("/v1/public/store", headers=pub)).json()["theme"]
    assert t["primary"] == "#0f766e" and t["design"]["tokens"]["button"] == "pill"
    assert {k: v for k, v in t.items() if k not in ("primary", "design")} == {k: v for k, v in before.items() if k not in ("primary", "design")}  # the rest still from the theme

    bad = [{"primary": "red"}, {"tokens": {"radius": 99}}, {"tokens": {"headingFont": "comic"}}, {"tokens": {"script": "x"}}]
    v = r.json()["version"]
    for st in bad:
        assert (await client.put("/v1/store/pages/layout", json={"doc": {**doc, "styles": st}, "base_version": v}, headers=h)).status_code == 422, st
    # styles only on the layout page
    home = (await client.get("/v1/store/pages/home", headers=h)).json()
    r = await client.put("/v1/store/pages/home", json={"doc": {**home["draft"], "styles": {"primary": "#000000"}}, "base_version": home["version"]}, headers=h)
    assert r.status_code == 422


async def test_show_on_device(client, seller_a, admin_token):
    await activate(client, admin_token, seller_a)
    h = seller_a.h
    doc = {"sections": [
        {"id": "b", "type": "banner", "show_on": "desktop"},
        {"id": "t", "type": "rich_text", "show_on": "mobile", "settings": {"heading": "Hi", "align": "left", "mobile_align": "center"}},
        {"id": "g", "type": "gallery", "settings": {"columns": "4", "mobile_columns": "1"}},
        {"id": "p", "type": "products"},
    ]}
    r = await client.put("/v1/store/pages/home", json={"doc": doc, "base_version": 0}, headers=h)
    assert r.status_code == 200, r.text
    v = r.json()["version"]
    for bad in [
        {"sections": [{"id": "p", "type": "products", "show_on": "mobile"}]},
        {"sections": [{"id": "p", "type": "products"}, {"id": "b", "type": "banner", "show_on": "tablet"}]},
        {"sections": [{"id": "p", "type": "products"}, {"id": "g", "type": "gallery", "settings": {"mobile_columns": "3"}}]},
    ]:
        assert (await client.put("/v1/store/pages/home", json={"doc": bad, "base_version": v}, headers=h)).status_code == 422, bad
    lay = (await client.get("/v1/store/pages/layout", headers=h)).json()
    main_only_desktop = {**lay["draft"], "sections": [{**s, "show_on": "desktop"} if s["type"] == "main" else s for s in lay["draft"]["sections"]]}
    assert (await client.put("/v1/store/pages/layout", json={"doc": main_only_desktop, "base_version": lay["version"]}, headers=h)).status_code == 422


async def test_history_and_restore_point(client, seller_a, seller_b, admin_token):
    await activate(client, admin_token, seller_a)
    h = seller_a.h
    assert (await client.get("/v1/store/pages/history", headers=h)).json() == []

    async def publish_home(title):
        cur = (await client.get("/v1/store/pages/home", headers=h)).json()
        doc = {"sections": [{"id": "b", "type": "banner", "settings": {"title": title}}, {"id": "p", "type": "products"}]}
        v = (await client.put("/v1/store/pages/home", json={"doc": doc, "base_version": cur["version"]}, headers=h)).json()["version"]
        assert (await client.post("/v1/store/pages/home/publish", json={"base_version": v}, headers=h)).status_code == 200

    await publish_home("First")
    await publish_home("Second")
    hist = (await client.get("/v1/store/pages/history", headers=h)).json()
    assert [e["kind"] for e in hist] == ["home", "home"] and hist[0]["by"]
    first = hist[-1]["id"]
    point = (await client.get(f"/v1/store/pages/history/{first}", headers=h)).json()
    assert point["home"]["sections"][0]["settings"]["title"] == "First"
    assert [s["type"] for s in point["layout"]["sections"]] == ["announcement", "header", "main", "footer"]  # never published: defaults
    # restoring only reads: nothing changed for customers
    live = (await client.get("/v1/public/pages/home", headers={"X-Store-Slug": seller_a.store["slug"]})).json()
    assert live["sections"][0]["settings"]["title"] == "Second"
    # another store can't read this store's history
    assert (await client.get(f"/v1/store/pages/history/{first}", headers=seller_b.h)).status_code == 404
    assert (await client.get("/v1/store/pages/history", headers=seller_b.h)).json() == []


async def test_added_pages(client, seller_a, seller_b, admin_token):
    await activate(client, admin_token, seller_a)
    h, pub = seller_a.h, {"X-Store-Slug": seller_a.store["slug"]}
    doc = {"title": "About us", "sections": [{"id": "t", "type": "rich_text", "settings": {"heading": "Our story"}}]}
    r = await client.put("/v1/store/pages/p:about-us", json={"doc": doc, "base_version": 0}, headers=h)
    assert r.status_code == 200, r.text
    assert (await client.get("/v1/store/pages", headers=h)).json()[0] | {"published_at": None} == {
        "kind": "p:about-us", "slug": "about-us", "title": "About us", "published": False, "published_at": None}
    # not public until published, except in the editor's preview
    assert (await client.get("/v1/public/pages/p:about-us", headers=pub)).status_code == 404
    tok = (await client.post("/v1/store/pages/preview-token", headers=h)).json()["token"]
    assert (await client.get("/v1/public/pages/p:about-us", headers={**pub, "X-Page-Draft": tok})).json()["title"] == "About us"
    assert (await client.post("/v1/store/pages/p:about-us/publish", json={"base_version": r.json()["version"]}, headers=h)).status_code == 200
    assert (await client.get("/v1/public/pages/p:about-us", headers=pub)).json()["sections"][0]["settings"]["heading"] == "Our story"
    assert (await client.get("/v1/public/pages/p:about-us", headers={"X-Store-Slug": seller_b.store["slug"]})).status_code == 404

    bad = [
        ("p:x", {"sections": []}),  # no title
        ("p:about-us2", {"title": "A", "sections": [{"id": "p", "type": "products"}]}),  # no product list on added pages
        ("home", {"title": "Home", "sections": [{"id": "p", "type": "products"}]}),  # titles only on added pages
    ]
    for kind, d in bad:
        assert (await client.put(f"/v1/store/pages/{kind}", json={"doc": d, "base_version": 0}, headers=h)).status_code == 422, kind
    for kind in ["p:", "p:Bad", "p:-x", "p:a_b", "settings", "p:" + "a" * 41]:
        assert (await client.put(f"/v1/store/pages/{kind}", json={"doc": doc, "base_version": 0}, headers=h)).status_code == 422, kind

    assert (await client.delete("/v1/store/pages/home", headers=h)).status_code == 422
    assert (await client.delete("/v1/store/pages/p:about-us", headers=seller_b.h)).status_code == 404
    assert (await client.delete("/v1/store/pages/p:about-us", headers=h)).status_code == 204
    assert (await client.get("/v1/public/pages/p:about-us", headers=pub)).status_code == 404
    assert (await client.get("/v1/store/pages", headers=h)).json() == []


async def test_menus_product_and_category_layouts(client, seller_a, admin_token):
    await activate(client, admin_token, seller_a)
    h = seller_a.h
    lay = (await client.get("/v1/store/pages/layout", headers=h)).json()
    secs = lay["draft"]["sections"]
    for s in secs:
        if s["type"] == "header":
            s["blocks"] = [{"id": "l1", "type": "link", "settings": {"label": "About", "link": "/pages/about"}}]
        if s["type"] == "footer":
            s["blocks"] = [{"id": "l1", "type": "link", "settings": {"label": "Instagram", "link": "https://instagram.com/x"}}]
    r = await client.put("/v1/store/pages/layout", json={"doc": {**lay["draft"], "sections": secs}, "base_version": lay["version"]}, headers=h)
    assert r.status_code == 200, r.text
    bad_menu = [dict(s, blocks=[{"id": "l", "type": "link", "settings": {"label": "x", "link": "javascript:alert(1)"}}]) if s["type"] == "header" else s for s in secs]
    assert (await client.put("/v1/store/pages/layout", json={"doc": {**lay["draft"], "sections": bad_menu}, "base_version": r.json()["version"]}, headers=h)).status_code == 422

    assert [s["type"] for s in (await client.get("/v1/store/pages/product", headers=h)).json()["draft"]["sections"]] == ["product_main"]
    assert [s["type"] for s in (await client.get("/v1/store/pages/collection", headers=h)).json()["draft"]["sections"]] == ["collection_header", "products"]
    prod = {"sections": [{"id": "product", "type": "product_main", "settings": {"image_side": "right"}}, {"id": "f", "type": "faq"}, {"id": "r", "type": "related", "settings": {"count": "4"}}]}
    assert (await client.put("/v1/store/pages/product", json={"doc": prod, "base_version": 0}, headers=h)).status_code == 200
    for d in [
        {"sections": [{"id": "f", "type": "faq"}]},  # the product itself is required
        {"sections": [{"id": "product", "type": "product_main", "hidden": True}]},
        {"sections": [{"id": "product", "type": "product_main"}, {"id": "p", "type": "products"}]},
    ]:
        assert (await client.put("/v1/store/pages/product", json={"doc": d, "base_version": 1}, headers=h)).status_code == 422, d
    assert (await client.put("/v1/store/pages/collection", json={"doc": {"sections": [{"id": "x", "type": "collection_header"}]}, "base_version": 0}, headers=h)).status_code == 422
