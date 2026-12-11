"""Team: add, change role, transfer ownership, remove, leave."""
import uuid

from tests.conftest import DOMAIN


async def _user(client, name):
    email = f"m{uuid.uuid4().hex[:8]}{DOMAIN}"
    r = await client.post("/v1/auth/register", json={"email": email, "password": "password123", "full_name": name})
    assert r.status_code == 201, r.text
    return email, r.json()["access_token"]


async def test_team_lifecycle(client, seller_a):
    owner = seller_a.h
    sid = seller_a.store["id"]
    ram_email, ram_tok = await _user(client, "Ram")
    gita_email, gita_tok = await _user(client, "Gita")
    as_ = lambda tok: {"Authorization": f"Bearer {tok}", "X-Store-Id": sid}  # noqa: E731

    r = await client.post("/v1/store/members", json={"email": f"nobody{uuid.uuid4().hex[:6]}{DOMAIN}", "role": "staff"}, headers=owner)
    assert r.status_code == 201 and r.json()["kind"] == "invited"  # no account: invited instead of refused
    assert (await client.post("/v1/store/members", json={"email": ram_email, "role": "owner"}, headers=owner)).status_code == 422
    ram = (await client.post("/v1/store/members", json={"email": ram_email, "role": "staff"}, headers=owner)).json()
    assert ram["kind"] == "added"
    ram = ram["member"]
    assert ram["role"] == "staff" and ram["joined_at"]
    assert (await client.post("/v1/store/members", json={"email": ram_email, "role": "staff"}, headers=owner)).status_code == 409
    gita = (await client.post("/v1/store/members", json={"email": gita_email, "role": "manager"}, headers=owner)).json()["member"]

    # everyone can see the team, ordered owner → manager → staff; only the owner can change it
    team = (await client.get("/v1/store/members", headers=as_(ram_tok))).json()
    assert [m["role"] for m in team] == ["owner", "manager", "staff"]
    assert (await client.patch(f"/v1/store/members/{gita['user_id']}", json={"role": "staff"}, headers=as_(ram_tok))).status_code == 403
    assert (await client.delete(f"/v1/store/members/{gita['user_id']}", headers=as_(ram_tok))).status_code == 403

    r = await client.patch(f"/v1/store/members/{ram['user_id']}", json={"role": "manager"}, headers=owner)
    assert r.status_code == 200 and r.json()["role"] == "manager"
    owner_id = team[0]["user_id"]
    assert (await client.patch(f"/v1/store/members/{owner_id}", json={"role": "staff"}, headers=owner)).status_code == 422
    assert (await client.delete(f"/v1/store/members/{owner_id}", headers=owner)).status_code == 422

    # transfer: Gita owns it, the old owner stays as manager and loses team rights
    team = (await client.post(f"/v1/store/members/{gita['user_id']}/transfer-ownership", headers=owner)).json()
    roles = {m["user_id"]: m["role"] for m in team}
    assert roles[gita["user_id"]] == "owner" and roles[owner_id] == "manager"
    assert (await client.post("/v1/store/members", json={"email": "x" + DOMAIN, "role": "staff"}, headers=owner)).status_code == 403

    # the new owner removes Ram; the old owner leaves on their own
    assert (await client.delete(f"/v1/store/members/{ram['user_id']}", headers=as_(gita_tok))).status_code == 204
    assert (await client.delete(f"/v1/store/members/{owner_id}", headers=owner)).status_code == 204
    team = (await client.get("/v1/store/members", headers=as_(gita_tok))).json()
    assert [m["full_name"] for m in team] == ["Gita"]
