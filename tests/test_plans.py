from datetime import datetime, timedelta, timezone

from tests.conftest import PRODUCT, activate, make_seller


def adm(t):
    return {"Authorization": f"Bearer {t}"}


async def free_seller(client, admin_token):
    s = await make_seller(client, plan=None)  # new stores start on the default plan
    await activate(client, admin_token, s)
    return s


async def plan_id(client, admin_token, code):
    return next(p["id"] for p in (await client.get("/v1/admin/plans", headers=adm(admin_token))).json()["plans"] if p["code"] == code)


async def test_new_store_is_on_free_plan_and_locked_out_of_premium(client, admin_token):
    s = await free_seller(client, admin_token)
    p = (await client.get("/v1/store/plan", headers=s.h)).json()
    assert p["plan"]["code"] == "free" and p["features"]["exports"] is False
    assert p["limits"]["products"] == 20 and p["usage"] == {"products": 0, "staff": 1}

    r = await client.get("/v1/store/orders/export", headers=s.h)
    assert r.status_code == 402 and r.json()["detail"]["code"] == "upgrade_required"
    assert (await client.post("/v1/store/collections", json={"title": "Sale"}, headers=s.h)).status_code == 402
    assert (await client.get("/v1/store/analytics?days=90", headers=s.h)).status_code == 402
    assert (await client.get("/v1/store/analytics?days=30", headers=s.h)).status_code == 200  # the last 30 days stay free
    assert (await client.get("/v1/store/analytics?date_from=2020-01-01&date_to=2020-01-31", headers=s.h)).status_code == 402
    assert (await client.patch("/v1/store/settings", json={"free_shipping_over": "5000"}, headers=s.h)).status_code == 402
    assert (await client.patch("/v1/store/settings", json={"shipping_fee": "100"}, headers=s.h)).status_code == 200
    # staff limit 1: the owner already fills it
    r = await client.post("/v1/store/members", json={"email": "someone@kinyo-test.dev", "role": "staff"}, headers=s.h)
    assert r.status_code == 402 and r.json()["detail"]["limit"] == "staff"


async def test_product_limit(client, admin_token):
    s = await free_seller(client, admin_token)
    # shrink the store's room by moving it to a tiny custom plan
    r = await client.post("/v1/admin/plans", json={"code": "tiny-test", "name": "Tiny", "limits": {"products": 1}}, headers=adm(admin_token))
    if r.status_code == 409:  # left over from an earlier run
        tiny = await plan_id(client, admin_token, "tiny-test")
    else:
        assert r.status_code == 201, r.text
        tiny = r.json()["id"]
    await client.put(f"/v1/admin/stores/{s.store['id']}/plan", json={"plan_id": tiny}, headers=adm(admin_token))
    v = lambda sku: {**PRODUCT, "variants": [{"sku": sku, "title": "M", "price": "100", "on_hand": 1}]}
    assert (await client.post("/v1/store/products", json=v("P-1"), headers=s.h)).status_code == 201
    r = await client.post("/v1/store/products", json=v("P-2"), headers=s.h)
    assert r.status_code == 402 and r.json()["detail"]["cap"] == 1


async def test_admin_assigns_plan_overrides_and_expiry(client, admin_token):
    s = await free_seller(client, admin_token)
    url = f"/v1/admin/stores/{s.store['id']}/plan"
    assert (await client.put(url, json={}, headers=s.h)).status_code == 403

    pro = await plan_id(client, admin_token, "pro")
    r = await client.put(url, json={"plan_id": pro}, headers=adm(admin_token))
    assert r.status_code == 200 and r.json()["plan"]["code"] == "pro"
    assert (await client.get("/v1/store/orders/export", headers=s.h)).status_code == 200

    # expired plan falls back to the default
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    r = await client.put(url, json={"plan_id": pro, "expires_at": past}, headers=adm(admin_token))
    assert r.json()["plan"]["code"] == "free" and r.json()["expired"] is True
    assert (await client.get("/v1/store/orders/export", headers=s.h)).status_code == 402

    # a single feature granted on the free plan
    r = await client.put(url, json={"plan_id": None, "feature_overrides": {"exports": True}}, headers=adm(admin_token))
    assert r.json()["features"]["exports"] is True and r.json()["features"]["collections"] is False
    assert (await client.get("/v1/store/orders/export", headers=s.h)).status_code == 200
    assert (await client.put(url, json={"feature_overrides": {"nope": True}}, headers=adm(admin_token))).status_code == 422

    d = (await client.get(f"/v1/admin/stores/{s.store['id']}/detail", headers=adm(admin_token))).json()
    assert d["plan"]["overrides"] == {"exports": True}


async def test_admin_plan_editing_rules(client, admin_token):
    body = (await client.get("/v1/admin/plans", headers=adm(admin_token))).json()
    assert set(body["catalogue"]["features"]) >= {"exports", "collections"} and "products" in body["catalogue"]["limits"]
    free = next(p for p in body["plans"] if p["code"] == "free")
    assert free["is_default"]
    u = f"/v1/admin/plans/{free['id']}"
    assert (await client.patch(u, json={"is_default": False}, headers=adm(admin_token))).status_code == 422
    assert (await client.patch(u, json={"is_active": False}, headers=adm(admin_token))).status_code == 422
    assert (await client.patch(u, json={"features": {"bogus": True}}, headers=adm(admin_token))).status_code == 422
    r = await client.patch(u, json={"description": "For trying Kinyo out."}, headers=adm(admin_token))
    assert r.status_code == 200


async def test_design_overrides_need_premium_but_reset_is_free(client, admin_token):
    s = await free_seller(client, admin_token)
    tuned = {"template": "market", "design": {"tokens": {"radius": 4}}}
    r = await client.patch("/v1/store/settings", json={"theme": tuned}, headers=s.h)
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "custom_design"
    # picking a template and colour with no fine-tuning is free
    assert (await client.patch("/v1/store/settings", json={"theme": {"template": "market", "primary": "#112233"}}, headers=s.h)).status_code == 200

    pro = await plan_id(client, admin_token, "pro")
    await client.put(f"/v1/admin/stores/{s.store['id']}/plan", json={"plan_id": pro}, headers=adm(admin_token))
    assert (await client.patch("/v1/store/settings", json={"theme": tuned}, headers=s.h)).status_code == 200
    # back on free: keeping or resetting the saved design still works
    await client.put(f"/v1/admin/stores/{s.store['id']}/plan", json={"plan_id": None}, headers=adm(admin_token))
    saved = (await client.get("/v1/store", headers=s.h)).json()["theme"]["design"]
    r = await client.patch("/v1/store/settings", json={"theme": tuned}, headers=s.h)
    assert r.status_code == 200, (saved, r.text)
    assert (await client.patch("/v1/store/settings", json={"theme": {"template": "market"}}, headers=s.h)).status_code == 200


async def test_seller_sees_available_plans(client, admin_token):
    s = await free_seller(client, admin_token)
    body = (await client.get("/v1/store/plans", headers=s.h)).json()
    codes = [p["code"] for p in body["plans"]]
    assert {"free", "pro", "business"} <= set(codes) and "stores" not in body["plans"][0]
    assert "exports" in body["catalogue"]["features"]
