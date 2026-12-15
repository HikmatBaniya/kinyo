import mimetypes
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.v1 import auth, catalog, coupons, customers, invitations, orders, pages, payment_routes, storefront, stores
from app.core.config import get_settings
from app.services.media import media_root
from app.services import redis_cache

mimetypes.add_type("image/webp", ".webp")  # Windows registry may lack it

@asynccontextmanager
async def lifespan(_: FastAPI):
    await redis_cache.connect()
    try:
        yield
    finally:
        await redis_cache.close()


app = FastAPI(title="Kinyo API", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def cache_immutable_media(request, call_next):
    response = await call_next(request)
    # Uploads use unique UUID filenames, so an image URL never points at changed content.
    if request.url.path.startswith("/media/"):
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    return response


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    if request.url.path.startswith("/media/"):
        h.setdefault("Content-Security-Policy", "default-src 'none'; img-src 'self'; sandbox")
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    # Storefronts live on tenant subdomains, so explicitly listing origins cannot
    # scale. Restrict the wildcard to the configured platform domain (plus local dev).
    allow_origin_regex=(
        rf"https?://(?:[a-z0-9-]+\.)*(?:localhost|{re.escape(get_settings().platform_root_domain)})(?::\d+)?"
    ),
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],  # lets the dashboard name downloaded exports
)

for r in (auth.router, invitations.router, stores.router, stores.internal, stores.admin, payment_routes.router, catalog.router, coupons.router, customers.router, orders.router, storefront.router, pages.router):
    app.include_router(r, prefix="/v1")


# Local-disk uploads; serverless hosts have a read-only disk and use Supabase Storage instead.
try:
    app.mount("/media", StaticFiles(directory=media_root()), name="media")
except OSError:
    pass


@app.get("/health")
async def health():
    return {"status": "ok"}
