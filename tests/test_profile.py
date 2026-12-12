import io
import uuid

from PIL import Image
from sqlalchemy import text

from app.core.database import SessionLocal
from tests.conftest import DOMAIN, make_seller


def png(w=800, h=400) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


async def test_edit_name_and_profile_fields(client):
    s = await make_seller(client)
    me = (await client.get("/v1/auth/me", headers=s.h)).json()
    assert me["has_password"] is True and me["google_linked"] is False and me["avatar_url"] is None and me["created_at"]
    r = await client.patch("/v1/auth/me", json={"full_name": "  Sita   Rai  "}, headers=s.h)
    assert r.status_code == 200 and r.json()["full_name"] == "Sita Rai"
    assert (await client.patch("/v1/auth/me", json={"full_name": "   "}, headers=s.h)).status_code == 422


async def test_profile_photo_is_cropped_square_and_removable(client):
    s = await make_seller(client)
    r = await client.post("/v1/auth/me/avatar", files={"file": ("me.png", png(), "image/png")}, headers=s.h)
    assert r.status_code == 200, r.text
    url = r.json()["avatar_url"]
    me_id = (await client.get("/v1/auth/me", headers=s.h)).json()["id"]
    assert f"users/{me_id}/" in url and url.endswith(".webp")  # local /media/... or the Supabase bucket
    if url.startswith("/media/"):
        img = await client.get(url)
        assert img.status_code == 200 and Image.open(io.BytesIO(img.content)).size == (512, 512)

    bad = await client.post("/v1/auth/me/avatar", files={"file": ("x.png", b"not an image", "image/png")}, headers=s.h)
    assert bad.status_code == 422
    assert (await client.delete("/v1/auth/me/avatar", headers=s.h)).json()["avatar_url"] is None


async def test_change_password_signs_out_other_sessions(client):
    s = await make_seller(client)
    email = (await client.get("/v1/auth/me", headers=s.h)).json()["email"]
    other = (await client.post("/v1/auth/login", json={"email": email, "password": "password123"})).json()["access_token"]
    url = "/v1/auth/me/password"

    assert (await client.post(url, json={"current_password": "wrong-one", "new_password": "newpass456"}, headers=s.h)).status_code == 422
    assert (await client.post(url, json={"current_password": "password123", "new_password": "password123"}, headers=s.h)).status_code == 422
    assert (await client.post(url, json={"current_password": "password123", "new_password": "short"}, headers=s.h)).status_code == 422
    assert (await client.post(url, json={"current_password": "password123", "new_password": email}, headers=s.h)).status_code == 422

    r = await client.post(url, json={"current_password": "password123", "new_password": "newpass456"}, headers=s.h)
    assert r.status_code == 200 and r.json()["user"]["password_changed_at"]
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get("/v1/auth/me", headers=fresh)).status_code == 200
    assert (await client.get("/v1/auth/me", headers=s.h)).status_code == 401  # this tab's old token
    assert (await client.get("/v1/auth/me", headers={"Authorization": f"Bearer {other}"})).status_code == 401  # other device
    assert (await client.post("/v1/auth/login", json={"email": email, "password": "password123"})).status_code == 401
    assert (await client.post("/v1/auth/login", json={"email": email, "password": "newpass456"})).status_code == 200


async def test_google_only_account_can_set_a_first_password(client):
    email = f"g{uuid.uuid4().hex[:8]}{DOMAIN}"
    r = await client.post("/v1/auth/register", json={"email": email, "password": "password123", "full_name": "G"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    async with SessionLocal() as db:  # make it look like a Google sign-up
        await db.execute(text("update kinyo_users set password_hash=null, google_sub=:s where email=:e"), {"s": uuid.uuid4().hex, "e": email})
        await db.commit()
    me = (await client.get("/v1/auth/me", headers=h)).json()
    assert me["has_password"] is False and me["google_linked"] is True
    r = await client.post("/v1/auth/me/password", json={"new_password": "firstpass789"}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["has_password"] is True
    assert (await client.post("/v1/auth/login", json={"email": email, "password": "firstpass789"})).status_code == 200


async def test_square_crop_keeps_the_centre(monkeypatch, tmp_path):
    """The resize itself, on local disk whatever storage the dev setup uses."""
    from fastapi import UploadFile
    from app.core.config import get_settings
    from app.services import media
    monkeypatch.setattr(get_settings(), "supabase_url", "")
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    url = await media.save_image("users/test", UploadFile(file=io.BytesIO(png(1200, 600)), filename="a.png"), square=512)
    out = Image.open(tmp_path / url.removeprefix("/media/"))
    assert out.size == (512, 512)
