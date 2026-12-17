from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str = ""
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    # Fernet key used to encrypt tenant-owned payment secrets at rest.
    payment_secrets_key: str = ""
    access_token_minutes: int = 1440  # 1 day
    rate_limit_enabled: bool = True

    platform_root_domain: str = "localhost"
    platform_app_host: str = "app.localhost"
    platform_storefront_suffix: str = ".localhost"
    platform_root_url: str = "http://localhost:3000"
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
    # Protects the scheduled internal billing reminder endpoint.
    cron_secret: str = ""

    # Payment credentials are read only by the API process. Never expose these values to the client.
    khalti_secret_key: str = ""
    khalti_public_key: str = ""
    khalti_base_url: str = "https://dev.khalti.com/api/v2"
    esewa_product_code: str = ""
    esewa_secret_key: str = ""
    esewa_form_url: str = "https://rc-epay.esewa.com.np/api/epay/main/v2/form"
    esewa_status_url: str = "https://rc.esewa.com.np/api/epay/transaction/status/"
    payment_api_url: str = Field(default="http://localhost:8765", validation_alias=AliasChoices("PAYMENT_API_URL", "API_URL"))

    @field_validator("jwt_secret")
    @classmethod
    def jwt_secret_must_be_strong(cls, value: str) -> str:
        if len(value.encode("utf-8")) < 32:
            raise ValueError("JWT_SECRET must be at least 32 bytes to safely sign HS256 tokens")
        return value

    @property
    def google_enabled(self) -> bool:
        return bool(self.auth_google_id and self.auth_google_secret)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def payment_secrets_key_valid(self) -> bool:
        """True only for a valid Fernet key; malformed .env values fail closed."""
        if not self.payment_secrets_key:
            return False
        try:
            from cryptography.fernet import Fernet
            Fernet(self.payment_secrets_key.encode())
            return True
        except (ImportError, ValueError):
            return False


@lru_cache
def get_settings() -> Settings:
    return Settings()
