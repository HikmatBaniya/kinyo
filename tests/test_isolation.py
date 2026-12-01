"""Cross-tenant isolation: API layer, ORM layer and PostgreSQL RLS layer."""
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.database import SessionLocal
from app.core.tenancy import bypass_rls, reset_context, set_tenant
from app.models import Product
from tests.conftest import PRODUCT, activate


async def test_api_cannot_use_other_tenants_store_id(client, seller_a, seller_b):
    h = {"Authorization": seller_b.h["Authorization"], "X-Store-Id": seller_a.store["id"]}
    assert (await client.get("/v1/store/products", headers=h)).status_code == 403
    assert (await client.post("/v1/store/products", json=PRODUCT, headers=h)).status_code == 403


async def test_api_reads_and_writes_isolated(client, seller_a, seller_b):
    pa = (await client.post("/v1/store/products", json=PRODUCT, headers=seller_a.h)).json()
    # same SKU / slug allowed in a different tenant
    pb = (await client.post("/v1/store/products", json=PRODUCT, headers=seller_b.h)).json()
    assert pa["id"] != pb["id"]
    assert [p["id"] for p in (await client.get("/v1/store/products", headers=seller_b.h)).json()] == [pb["id"]]
    assert (await client.get(f"/v1/store/products/{pa['id']}", headers=seller_b.h)).status_code == 404
    assert (await client.patch(f"/v1/store/products/{pa['id']}", json={"title": "x"}, headers=seller_b.h)).status_code == 404
    assert (await client.delete(f"/v1/store/products/{pa['id']}", headers=seller_b.h)).status_code == 404
    vid = pa["variants"][0]["id"]
    assert (await client.put(f"/v1/store/variants/{vid}/stock", json={"on_hand": 1}, headers=seller_b.h)).status_code == 404
    r = await client.post("/v1/store/products", json={**PRODUCT, "title": "C", "collection_ids": []}, headers=seller_a.h)
    assert r.status_code == 409  # still unique within own tenant


async def test_collection_cross_reference_blocked(client, seller_a, seller_b):
    c = (await client.post("/v1/store/collections", json={"title": "Winter"}, headers=seller_a.h)).json()
    r = await client.post("/v1/store/products", json={**PRODUCT, "collection_ids": [c["id"]]}, headers=seller_b.h)
    assert r.status_code == 422


async def test_storefront_host_isolated(client, seller_a, seller_b, admin_token):
    for s in (seller_a, seller_b):
        await activate(client, admin_token, s)
    await client.post("/v1/store/products", json=PRODUCT, headers=seller_a.h)
    host_b = {"X-Store-Host": f"{seller_b.store['slug']}.localhost"}
    assert (await client.get("/v1/public/products", headers=host_b)).json() == []


async def test_orm_layer_scopes_and_stamps(seller_a, seller_b):
    a, b = uuid.UUID(seller_a.store["id"]), uuid.UUID(seller_b.store["id"])
    async with SessionLocal() as db:
        reset_context()
        await set_tenant(db, a)
        p = Product(title="P", slug="p-" + uuid.uuid4().hex[:6])
        db.add(p)
        await db.flush()
        assert p.tenant_id == a  # stamped from context
        await set_tenant(db, b)
        rows = (await db.execute(select(Product))).scalars().all()
        assert p.id not in {r.id for r in rows}
        await db.rollback()
    reset_context()


async def test_orm_blocks_cross_tenant_insert(seller_a, seller_b):
    a, b = uuid.UUID(seller_a.store["id"]), uuid.UUID(seller_b.store["id"])
    async with SessionLocal() as db:
        reset_context()
        await set_tenant(db, a)
        db.add(Product(tenant_id=b, title="evil", slug="evil"))
        with pytest.raises(PermissionError):
            await db.flush()
        await db.rollback()
    reset_context()


async def test_rls_blocks_raw_sql(seller_a, seller_b):
    """Bypass the ORM entirely: PostgreSQL itself must refuse cross-tenant access."""
    a, b = uuid.UUID(seller_a.store["id"]), uuid.UUID(seller_b.store["id"])
    async with SessionLocal() as db:
        reset_context()
        async with bypass_rls(db):
            await db.execute(text("insert into kinyo_products (tenant_id,title,slug) values (:t,'B-only','b-only')"), {"t": b})
        await set_tenant(db, a)
        n = (await db.execute(text("select count(*) from kinyo_products where tenant_id=:t"), {"t": b})).scalar()
        assert n == 0
        n = (await db.execute(text("select count(*) from kinyo_products where slug='b-only'"))).scalar()
        assert n == 0
        with pytest.raises(DBAPIError):
            await db.execute(text("insert into kinyo_products (tenant_id,title,slug) values (:t,'x','x')"), {"t": b})
        await db.rollback()
        async with bypass_rls(db):
            await db.execute(text("delete from kinyo_products where slug='b-only'"))
        await db.commit()
    reset_context()


async def test_no_tenant_context_fails_closed(seller_a):
    async with SessionLocal() as db:
        reset_context()
        n = (await db.execute(text("select count(*) from kinyo_products"))).scalar()
        assert n == 0
