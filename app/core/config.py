from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60

    platform_root_domain: str = "localhost"
    platform_app_host: str = "app.localhost"
    platform_storefront_suffix: str = ".localhost"
    routing_mode: str = "subdomain"  # "path": stores are addressed by slug (/s/<slug>) on one hostname
    auto_approve_stores: bool = True  # False = new stores wait for a platform admin
    upload_dir: str = "uploads"
    max_upload_mb: int = 5
    # Supabase Storage for photos. Used when both URL and service key are set; otherwise local disk.
    supabase_url: str = ""
    supabase_service_key: str = ""  # secret key: backend only, never the browser
    supabase_bucket: str = "kinyo-media"
    cors_origins: str = "http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
