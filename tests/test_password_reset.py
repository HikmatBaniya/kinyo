import re
import uuid

from tests.conftest import DOMAIN


async def _register(client):
    email = f"r{uuid.uuid4().hex[:8]}{DOMAIN}"
    r = await client.post("/v1/auth/register", json={"email": email, "password": "password123", "full_name": "Reset Tester"})
    assert r.status_code == 201, r.text
    return email, r.json()["access_token"]


def _token(outbox):
    return re.search(r"token=([\w.\-%]+)", outbox[-1]["text"]).group(1)


async def test_forgot_and_reset_password(client, outbox):
    email, old = await _register(client)

    # unknown address: same answer, no email
    r = await client.post("/v1/auth/password/forgot", json={"email": f"nobody{uuid.uuid4().hex[:6]}{DOMAIN}"})
    assert r.status_code == 202 and outbox == []

    r = await client.post("/v1/auth/password/forgot", json={"email": email.upper()})
    assert r.status_code == 202 and len(outbox) == 1
    assert outbox[0]["to"] == email and "/reset-password?token=" in outbox[0]["text"]
    token = _token(outbox)

    # asking again straight away doesn't send a second email
    await client.post("/v1/auth/password/forgot", json={"email": email})
    assert len(outbox) == 1

    r = await client.get("/v1/auth/password/reset", params={"token": token})
    assert r.status_code == 200 and r.json()["email"].startswith(email[:2]) and "*" in r.json()["email"]

    r = await client.post("/v1/auth/password/reset", json={"token": token, "new_password": email})
    assert r.status_code == 422  # not your email

    r = await client.post("/v1/auth/password/reset", json={"token": token, "new_password": "brand-new-pass9"})
    assert r.status_code == 200, r.text
    new = r.json()["access_token"]
    assert (await client.get("/v1/auth/me", headers={"Authorization": f"Bearer {new}"})).status_code == 200
    assert (await client.get("/v1/auth/me", headers={"Authorization": f"Bearer {old}"})).status_code == 401

    # the link works only once
    r = await client.post("/v1/auth/password/reset", json={"token": token, "new_password": "another-pass9"})
    assert r.status_code == 400
    assert (await client.get("/v1/auth/password/reset", params={"token": token})).status_code == 400

    # old password no longer works, new one does
    assert (await client.post("/v1/auth/login", json={"email": email, "password": "password123"})).status_code == 401
    assert (await client.post("/v1/auth/login", json={"email": email, "password": "brand-new-pass9"})).status_code == 200


async def test_reset_rejects_bad_and_wrong_purpose_tokens(client):
    _, access = await _register(client)
    for t in ("garbage", access):  # a sign-in token is not a reset link
        r = await client.post("/v1/auth/password/reset", json={"token": t, "new_password": "brand-new-pass9"})
        assert r.status_code == 400
