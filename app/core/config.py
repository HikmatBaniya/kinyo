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

    # Google sign-in (OAuth 2.0 / OpenID Connect). Off unless both ID and secret are set.
    auth_google_id: str = ""
    auth_google_secret: str = ""
    auth_secret: str = ""  # signs the short-lived OAuth state; falls back to jwt_secret
    # Public URL of /v1/auth/google/callback, registered in Google Cloud. Empty = derived from the request.
    auth_google_redirect_uri: str = ""

    # Email (Resend). Without a key, emails are logged instead of sent (local development).
    resend_api_key: str = ""
    email_from: str = "Kinyo <noreply@nishanneupane.com.np>"  # resend.dev only delivers to your own address: verify a domain
    # Dashboard address used in email links, e.g. http://app.localhost:3000 or https://kinyo.example/app
    dashboard_url: str = "http://app.localhost:3000"
    invite_days: int = 7

    @property
    def google_enabled(self) -> bool:
        return bool(self.auth_google_id and self.auth_google_secret)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
