"""Saved sections (the editor's library) and exporting / importing pages."""
from tests.conftest import activate, make_seller

TEXT = {"id": "story", "type": "rich_text", "settings": {"heading": "Our story", "body": "Hand made in Patan."}}
GALLERY = {"id": "pics", "type": "gallery", "settings": {"heading": "Gallery"},
           "blocks": [{"id": "image-1", "type": "image", "settings": {"image_url": "https://example.com/a.jpg", "caption": "A"}}]}


async def test_library_save_list_rename_delete(client, seller_a, seller_b):
    h = seller_a.h
    r = await client.post("/v1/store/saved-sections", json={"name": "  Our story  ", "section": {**TEXT, "hidden": True, "show_on": "mobile"}}, headers=h)
    assert r.status_code == 201, r.text
    saved = r.json()
    assert saved["name"] == "Our story" and saved["type"] == "rich_text"
    # where it is used decides if it is hidden: the library copy starts visible on every screen
    assert saved["section"]["hidden"] is False and saved["section"]["show_on"] is None
    assert (await client.post("/v1/store/saved-sections", json={"name": "Pics", "section": GALLERY}, headers=h)).status_code == 201
    names = [x["name"] for x in (await client.get("/v1/store/saved-sections", headers=h)).json()]
    assert names == ["Pics", "Our story"]  # newest first
    # another store sees none of it and cannot touch it
    assert (await client.get("/v1/store/saved-sections", headers=seller_b.h)).json() == []
    assert (await client.patch(f"/v1/store/saved-sections/{saved['id']}", json={"name": "x"}, headers=seller_b.h)).status_code == 404
    assert (await client.delete(f"/v1/store/saved-sections/{saved['id']}", headers=seller_b.h)).status_code == 404
    r = await client.patch(f"/v1/store/saved-sections/{saved['id']}", json={"name": "About blurb"}, headers=h)
    assert r.status_code == 200 and r.json()["name"] == "About blurb"
    assert (await client.delete(f"/v1/store/saved-sections/{saved['id']}", headers=h)).status_code == 204
    assert [x["name"] for x in (await client.get("/v1/store/saved-sections", headers=h)).json()] == ["Pics"]


async def test_library_refuses_structural_sections_and_foreign_photos(client, seller_a, seller_b):
    h = seller_a.h
    for bad in ({"id": "p", "type": "products"}, {"id": "h", "type": "header"}, {"id": "m", "type": "main"}, {"id": "pm", "type": "product_main"}):
        assert (await client.post("/v1/store/saved-sections", json={"name": "x", "section": bad}, headers=h)).status_code == 422
    foreign = {"id": "i", "type": "image_text", "settings": {"image_url": f"/media/{seller_b.store['id']}/x.webp"}}
    assert (await client.post("/v1/store/saved-sections", json={"name": "x", "section": foreign}, headers=h)).status_code == 422
    assert (await client.post("/v1/store/saved-sections", json={"name": "", "section": TEXT}, headers=h)).status_code == 422
    assert (await client.post("/v1/store/saved-sections", json={"name": "x", "section": {"id": "t", "type": "script"}}, headers=h)).status_code == 422


async def test_library_needs_the_site_editor_feature(client):
    s = await make_seller(client, plan="free")
    assert (await client.get("/v1/store/saved-sections", headers=s.h)).status_code == 402  # the whole editor is premium
    r = await client.post("/v1/store/saved-sections", json={"name": "x", "section": TEXT}, headers=s.h)
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "site_editor"


async def test_library_limit(client, seller_a):
    h = seller_a.h
    for i in range(50):
        assert (await client.post("/v1/store/saved-sections", json={"name": f"s{i}", "section": TEXT}, headers=h)).status_code == 201
    r = await client.post("/v1/store/saved-sections", json={"name": "one more", "section": TEXT}, headers=h)
    assert r.status_code == 422 and "50" in r.json()["detail"]


async def test_export_then_import_into_another_store(client, seller_a, seller_b):
    a, b = seller_a.h, seller_b.h
    own = f"/media/{seller_a.store['id']}/pic.webp"
    home = {"sections": [
        {"id": "hero", "type": "banner", "settings": {"title": "Eid sale", "image_url": own}},
        {"id": "story", "type": "image_text", "settings": {"heading": "Made by hand", "image_url": own}},
        {"id": "pics", "type": "gallery", "blocks": [{"id": "image-1", "type": "image", "settings": {"image_url": own}}]},
        {"id": "products", "type": "products", "settings": {"grid": "dense"}},
    ]}
    assert (await client.put("/v1/store/pages/home", json={"doc": home, "base_version": 0}, headers=a)).status_code == 200
    about = {"title": "About us", "sections": [{"id": "t", "type": "rich_text", "settings": {"heading": "Hello"}}]}
    assert (await client.put("/v1/store/pages/p:about-us", json={"doc": about, "base_version": 0}, headers=a)).status_code == 200
    await client.post("/v1/store/saved-sections", json={"name": "Our story", "section": TEXT}, headers=a)

    bundle = (await client.get("/v1/store/pages/export", headers=a)).json()
    assert bundle["format"] == "kinyo-pages" and set(bundle["pages"]) == {"layout", "home", "product", "collection", "p:about-us"}
    assert bundle["saved_sections"][0]["name"] == "Our story"

    # a preview changes nothing
    r = await client.post("/v1/store/pages/import", json={"bundle": bundle, "dry_run": True}, headers=b)
    assert r.status_code == 200 and r.json()["dry_run"] is True
    assert (await client.get("/v1/store/pages/home", headers=b)).json()["version"] == 0

    r = await client.post("/v1/store/pages/import", json={"bundle": bundle}, headers=b)
    assert r.status_code == 200, r.text
    out = r.json()
    assert set(out["imported"]) == {"layout", "home", "product", "collection", "p:about-us"} and out["skipped"] == []
    assert out["photos_cleared"] == 3 and out["library_added"] == 1
    got = (await client.get("/v1/store/pages/home", headers=b)).json()
    assert got["version"] == 1 and got["customized"] is False  # a draft, not live
    s = {x["id"]: x for x in got["draft"]["sections"]}
    assert s["hero"]["settings"]["title"] == "Eid sale" and s["hero"]["settings"]["image_url"] is None  # text stays, the other store's photo goes
    assert s["products"]["settings"]["grid"] == "dense"
    assert (await client.get("/v1/store/pages/p:about-us", headers=b)).json()["draft"]["title"] == "About us"
    assert [x["name"] for x in (await client.get("/v1/store/saved-sections", headers=b)).json()] == ["Our story"]
    # nothing leaked into the exporting store
    assert (await client.get("/v1/store/pages/home", headers=a)).json()["version"] == 1
    # importing again does not duplicate the library
    again = (await client.post("/v1/store/pages/import", json={"bundle": bundle}, headers=b)).json()
    assert again["library_added"] == 0


async def test_import_picks_pages_and_skips_bad_ones(client, seller_a):
    h = seller_a.h
    bundle = {"format": "kinyo-pages", "version": 1, "pages": {
        "home": {"sections": [{"id": "p", "type": "products"}]},
        "product": {"sections": [{"id": "x", "type": "banner"}]},  # not allowed on a product page, and no product_main
        "p:ok": {"title": "Ok", "sections": []},
        "nonsense": {"sections": []},
    }}
    r = (await client.post("/v1/store/pages/import", json={"bundle": bundle}, headers=h)).json()
    assert set(r["imported"]) == {"home", "p:ok"}
    assert {x["kind"] for x in r["skipped"]} == {"product", "nonsense"}
    assert all(x["reason"] for x in r["skipped"])
    only = (await client.post("/v1/store/pages/import", json={"bundle": bundle, "kinds": ["p:ok"]}, headers=h)).json()
    assert only["imported"] == ["p:ok"] and only["skipped"] == []
    # wrong file
    assert (await client.post("/v1/store/pages/import", json={"bundle": {"format": "something-else", "pages": {}}}, headers=h)).status_code == 422
    assert (await client.post("/v1/store/pages/import", json={"bundle": {"format": "kinyo-pages", "version": 9, "pages": {}}}, headers=h)).status_code == 422


async def test_import_needs_the_site_editor_feature(client):
    s = await make_seller(client, plan="free")
    r = await client.post("/v1/store/pages/import", json={"bundle": {"format": "kinyo-pages", "pages": {}}}, headers=s.h)
    assert r.status_code == 402
