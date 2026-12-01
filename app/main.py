from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import auth, catalog, storefront, stores
from app.core.config import get_settings

app = FastAPI(title="Kinyo API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_origin_regex=r"https?://([a-z0-9-]+\.)*localhost(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth.router, stores.router, stores.admin, catalog.router, storefront.router):
    app.include_router(r, prefix="/v1")


@app.get("/health")
async def health():
    return {"status": "ok"}
