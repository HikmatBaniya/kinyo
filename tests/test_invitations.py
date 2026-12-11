"""Team invitations: people without a Kinyo account, links, statuses, abuse cases."""
import re
import uuid

from sqlalchemy import text

from app.core.database import SessionLocal
from tests.conftest import DOMAIN


def _email(p="i"):
    return f"{p}{uuid.uuid4().hex[:8]}{DOMAIN}"


def _token(outbox, to):
    msg = next(m for m in reversed(outbox) if m["to"] == to)
    return re.search(r"/invite/([\w-]+)", msg["text"]).group(1)


async def _register(client, email, name="Someone"):
    r = await client.post("/v1/auth/register", json={"email": email, "password": "password123", "full_name": name})
    assert r.status_code == 201, r.text
    return r.json()["access_token"]


def _h(tok, sid=None):
    h = {"Authorization": f"Bearer {tok}"}
    if sid:
        h["X-Store-Id"] = sid
    return h


async def _set_sql(sql, **p):
    async with SessionLocal() as db:
        await db.execute(text("select set_config('app.bypass_rls','on',true)"))
        await db.execute(text(sql), p)
        await db.commit()


async def test_invite_new_person_and_join_without_prior_account(client, seller_a, outbox):
    sid, email = seller_a.store["id"], _email("new")
    r = await client.post("/v1/store/members", json={"email": email.upper(), "role": "staff"}, headers=seller_a.h)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["kind"] == "invited" and body["email_sent"] is True
    assert body["invitation"]["status"] == "pending" and body["invitation"]["email"] == email  # stored lower-case
    assert body["invitation"]["link"] and "invite/" in body["invitation"]["link"]
    token = _token(outbox, email)

    # duplicate open invite is refused
    assert (await client.post("/v1/store/members", json={"email": email, "role": "manager"}, headers=seller_a.h)).status_code == 409

    # the link shows who invited them, and that they have no account yet
    v = (await client.get(f"/v1/invitations/{token}")).json()
    assert v["store_name"] == seller_a.store["name"] and v["role"] == "staff" and v["account_exists"] is False

    # create the account from the link: joins the store, no store of their own needed
    r = await client.post(f"/v1/invitations/{token}/register", json={"full_name": "Hari", "password": "password123"})
    assert r.status_code == 201, r.text
    tok = r.json()["access_token"]
    assert r.json()["store_id"] == sid
    mine = (await client.get("/v1/stores/mine", headers=_h(tok))).json()
    assert [(s["id"], s["role"]) for s in mine] == [(sid, "staff")]
    assert any(m["subject"].startswith("Hari joined") for m in outbox)  # inviter told

    # link is spent; invite leaves the open list
    assert (await client.post(f"/v1/invitations/{token}/register", json={"full_name": "X", "password": "password123"})).status_code == 409
    assert (await client.get(f"/v1/invitations/{token}")).json()["status"] == "accepted"
    assert all(i["email"] != email for i in (await client.get("/v1/store/invitations", headers=seller_a.h)).json())


async def test_existing_account_is_added_directly(client, seller_a, outbox):
    email = _email("old")
    await _register(client, email, "Sunita")
    n = len(outbox)
    r = (await client.post("/v1/store/members", json={"email": email, "role": "manager"}, headers=seller_a.h)).json()
    assert r["kind"] == "added" and r["member"]["role"] == "manager" and r["email_sent"]
    assert outbox[n]["to"] == email and "added" in outbox[n]["subject"]  # a notice, not an invite link
    assert "/invite/" not in outbox[n]["text"]


async def test_only_invited_account_can_accept(client, seller_a, outbox):
    email = _email("target")
    await client.post("/v1/store/members", json={"email": email, "role": "manager"}, headers=seller_a.h)
    token = _token(outbox, email)
    intruder = await _register(client, _email("intruder"))
    r = await client.post(f"/v1/invitations/{token}/accept", headers=_h(intruder))
    assert r.status_code == 403 and email in r.json()["detail"]
    assert (await client.get("/v1/stores/mine", headers=_h(intruder))).json() == []

    # the real owner of the email signs up normally, then accepts from the dashboard
    real = await _register(client, email, "Real")
    assert (await client.post(f"/v1/invitations/{token}/register", json={"full_name": "X", "password": "password123"})).status_code == 409
    invites = (await client.get("/v1/me/invitations", headers=_h(real))).json()
    assert len(invites) == 1 and invites[0]["store_name"] == seller_a.store["name"]
    assert (await client.post(f"/v1/me/invitations/{invites[0]['id']}/accept", headers=_h(intruder))).status_code == 403
    r = await client.post(f"/v1/me/invitations/{invites[0]['id']}/accept", headers=_h(real))
    assert r.status_code == 200
    assert (await client.get("/v1/stores/mine", headers=_h(real))).json()[0]["role"] == "manager"


async def test_decline_revoke_expire_resend(client, seller_a, outbox):
    # decline from the link
    a = _email("dec")
    await client.post("/v1/store/members", json={"email": a, "role": "staff"}, headers=seller_a.h)
    assert (await client.post(f"/v1/invitations/{_token(outbox, a)}/decline")).status_code == 204
    lst = {i["email"]: i for i in (await client.get("/v1/store/invitations", headers=seller_a.h)).json()}
    assert lst[a]["status"] == "declined"
    # a declined invite can be sent again
    r = await client.post(f"/v1/store/invitations/{lst[a]['id']}/resend", headers=seller_a.h)
    assert r.status_code == 200 and r.json()["status"] == "pending"

    # revoke: the link stops working
    b = _email("rev")
    inv = (await client.post("/v1/store/members", json={"email": b, "role": "staff"}, headers=seller_a.h)).json()["invitation"]
    tok_b = _token(outbox, b)
    assert (await client.delete(f"/v1/store/invitations/{inv['id']}", headers=seller_a.h)).status_code == 204
    assert (await client.post(f"/v1/invitations/{tok_b}/register", json={"full_name": "X", "password": "password123"})).status_code == 410

    # expiry, resend cooldown, and a resend that replaces the old link
    c = _email("exp")
    inv = (await client.post("/v1/store/members", json={"email": c, "role": "staff"}, headers=seller_a.h)).json()["invitation"]
    old = _token(outbox, c)
    assert (await client.post(f"/v1/store/invitations/{inv['id']}/resend", headers=seller_a.h)).status_code == 429
    await _set_sql("update kinyo_invitations set expires_at = now() - interval '1 day', last_sent_at = now() - interval '8 days' where id = :i", i=inv["id"])
    assert (await client.get(f"/v1/invitations/{old}")).json()["status"] == "expired"
    assert (await client.post(f"/v1/invitations/{old}/register", json={"full_name": "X", "password": "password123"})).status_code == 410
    # inviting the same email again reopens the expired invite rather than duplicating it
    r = await client.post("/v1/store/members", json={"email": c, "role": "manager"}, headers=seller_a.h)
    assert r.status_code == 201 and r.json()["invitation"]["id"] == inv["id"] and r.json()["invitation"]["role"] == "manager"
    new = _token(outbox, c)
    assert new != old
    assert (await client.get(f"/v1/invitations/{old}")).status_code == 404
    assert (await client.get(f"/v1/invitations/{new}")).json()["status"] == "pending"


async def test_permissions_and_isolation(client, seller_a, seller_b, outbox):
    sid = seller_a.store["id"]
    staff_email = _email("staff")
    staff_tok = await _register(client, staff_email)
    await client.post("/v1/store/members", json={"email": staff_email, "role": "staff"}, headers=seller_a.h)
    inv = (await client.post("/v1/store/members", json={"email": _email("p"), "role": "staff"}, headers=seller_a.h)).json()["invitation"]

    # staff can see invites but not change them
    assert (await client.get("/v1/store/invitations", headers=_h(staff_tok, sid))).status_code == 200
    assert (await client.post("/v1/store/members", json={"email": _email(), "role": "staff"}, headers=_h(staff_tok, sid))).status_code == 403
    assert (await client.post(f"/v1/store/invitations/{inv['id']}/resend", headers=_h(staff_tok, sid))).status_code == 403
    assert (await client.delete(f"/v1/store/invitations/{inv['id']}", headers=_h(staff_tok, sid))).status_code == 403
    # owner can't invite another owner
    assert (await client.post("/v1/store/members", json={"email": _email(), "role": "owner"}, headers=seller_a.h)).status_code == 422
    # another store can't see or touch this store's invites
    assert all(i["id"] != inv["id"] for i in (await client.get("/v1/store/invitations", headers=seller_b.h)).json())
    assert (await client.delete(f"/v1/store/invitations/{inv['id']}", headers=seller_b.h)).status_code == 404
    # junk tokens
    assert (await client.get("/v1/invitations/not-a-real-token")).status_code == 404


async def test_email_failure_keeps_invite(client, seller_a, monkeypatch):
    async def broken(*a, **k):
        return False, "Service down"
    monkeypatch.setattr("app.services.email.send", broken)
    r = (await client.post("/v1/store/members", json={"email": _email("f"), "role": "staff"}, headers=seller_a.h)).json()
    assert r["kind"] == "invited" and r["email_sent"] is False and r["invitation"]["email_error"] == "Service down"
    assert r["invitation"]["link"]  # the owner can still share the link by hand
