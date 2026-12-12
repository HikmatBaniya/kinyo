"""Image storage. Local disk behind two functions so it can later be swapped for an S3-compatible bucket."""
import io
import uuid

import httpx
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import get_settings

MAX_SIDE = 1600
Image.MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard


def media_root() -> Path:
    p = Path(get_settings().upload_dir).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


async def save_image(tenant_id: UUID | str, file: UploadFile, square: int | None = None) -> str:
    """Validates by decoding (not by trusting the filename or content type), strips metadata,
    resizes, re-encodes to WebP and returns the public path `/media/<folder>/<name>.webp`.
    `tenant_id` is the folder: a store id, or "users/<id>" for profile photos.
    `square`: crop to the centre square and size it to this many pixels (profile photos)."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(413, f"Image is larger than {get_settings().max_upload_mb} MB")
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format not in {"JPEG", "PNG", "WEBP"}:
            raise ValueError
        img = ImageOps.exif_transpose(img)  # respect phone orientation, then metadata is dropped on save
        if square:
            img = ImageOps.fit(img, (square, square), Image.Resampling.LANCZOS)
        else:
            img.thumbnail((MAX_SIDE, MAX_SIDE))
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "transparency" in img.info else "RGB")
    except (UnidentifiedImageError, ValueError, OSError, Image.DecompressionBombError) as e:
        raise HTTPException(422, "Upload a JPEG, PNG or WebP photo") from e
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=85, method=4)
    name = f"{uuid.uuid4().hex}.webp"
    cfg = get_settings()
    if cfg.supabase_url and cfg.supabase_service_key:
        return await _upload_supabase(f"{tenant_id}/{name}", buf.getvalue())
    folder = media_root() / str(tenant_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(buf.getvalue())
    return f"/media/{tenant_id}/{name}"


def _public_base() -> str:
    c = get_settings()
    return f"{c.supabase_url.rstrip('/')}/storage/v1/object/public/{c.supabase_bucket}/"


async def _upload_supabase(path: str, data: bytes) -> str:
    c = get_settings()
    base = c.supabase_url.rstrip("/")
    h = {"Authorization": f"Bearer {c.supabase_service_key}", "apikey": c.supabase_service_key}
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(f"{base}/storage/v1/object/{c.supabase_bucket}/{path}", content=data,
                            headers={**h, "Content-Type": "image/webp", "Cache-Control": "public, max-age=31536000"})
        if r.status_code in (400, 404) and "ucket" in r.text:  # bucket missing: create it once, then retry
            await http.post(f"{base}/storage/v1/bucket", headers=h,
                            json={"id": c.supabase_bucket, "name": c.supabase_bucket, "public": True})
            r = await http.post(f"{base}/storage/v1/object/{c.supabase_bucket}/{path}", content=data,
                                headers={**h, "Content-Type": "image/webp"})
    if r.status_code >= 300:
        raise HTTPException(502, "Photo storage is unavailable. Try again in a moment.")
    return _public_base() + path


def check_own_media(tenant_id: UUID, urls: list[str]) -> None:
    """A product may only reference its own store's uploads, or an external https link."""
    for u in urls:
        if u.startswith("/media/"):
            if not u.startswith(f"/media/{tenant_id}/") or ".." in u:
                raise HTTPException(422, "Image does not belong to this store")
        elif get_settings().supabase_url and u.startswith(_public_base()):
            if not u.startswith(f"{_public_base()}{tenant_id}/") or ".." in u:
                raise HTTPException(422, "Image does not belong to this store")
        elif not u.startswith(("https://", "http://")):
            raise HTTPException(422, "Invalid image address")


async def delete_store_media(tenant_id: UUID) -> None:
    """Best effort after a store is deleted: its photos go too. Never raises."""
    import shutil

    folder = media_root() / str(tenant_id)
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
    c = get_settings()
    if not (c.supabase_url and c.supabase_service_key):
        return
    base = c.supabase_url.rstrip("/")
    h = {"Authorization": f"Bearer {c.supabase_service_key}", "apikey": c.supabase_service_key}
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            while True:
                r = await http.post(f"{base}/storage/v1/object/list/{c.supabase_bucket}", headers=h,
                                    json={"prefix": str(tenant_id), "limit": 1000})
                names = [f"{tenant_id}/{o['name']}" for o in (r.json() if r.status_code == 200 else []) if o.get("name")]
                if not names:
                    break
                d = await http.request("DELETE", f"{base}/storage/v1/object/{c.supabase_bucket}", headers=h, json={"prefixes": names})
                if d.status_code >= 300:
                    break
    except (httpx.HTTPError, ValueError):
        pass

