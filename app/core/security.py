from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

_hasher = PasswordHasher()


def encrypt_payment_secret(secret: str) -> str:
    """Encrypt a tenant-owned payment or integration secret with the deployment key."""
    key = get_settings().payment_secrets_key
    if not get_settings().payment_secrets_key_valid:
        raise ValueError("PAYMENT_SECRETS_KEY must be a valid Fernet key")
    return Fernet(key.encode()).encrypt(secret.encode()).decode()


def decrypt_payment_secret(value: str) -> str:
    key = get_settings().payment_secrets_key
    if not get_settings().payment_secrets_key_valid:
        raise ValueError("PAYMENT_SECRETS_KEY must be a valid Fernet key")
    try:
        return Fernet(key.encode()).decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("Stored payment secret cannot be decrypted") from exc


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except VerifyMismatchError:
        return False


def create_access_token(user_id: UUID, version: int = 0) -> str:
    """`version` is the user's token_version: raising it signs out every older token."""
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(minutes=s.access_token_minutes)
    return jwt.encode({"sub": str(user_id), "v": version, "exp": exp}, s.jwt_secret, algorithm=s.jwt_algorithm)


def decode_access_token(token: str) -> tuple[UUID, int] | None:
    """(user id, token version), or None if the token is invalid or expired. Old tokens without a version count as 0."""
    s = get_settings()
    try:
        data = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
        return UUID(data["sub"]), int(data.get("v", 0))
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None


# ---- password reset links ----
RESET_MINUTES = 30


def _reset_fingerprint(password_hash: str | None, version: int) -> str:
    """Changes as soon as the password or token version changes, so a reset link works once."""
    import hashlib
    return hashlib.sha256(f"{password_hash or '-'}:{version}".encode()).hexdigest()[:24]


def create_reset_token(user_id: UUID, password_hash: str | None, version: int) -> str:
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(minutes=RESET_MINUTES)
    claims = {"sub": str(user_id), "purpose": "reset", "fp": _reset_fingerprint(password_hash, version), "exp": exp}
    return jwt.encode(claims, s.jwt_secret, algorithm=s.jwt_algorithm)


def read_reset_token(token: str) -> tuple[UUID, str] | None:
    """(user id, fingerprint) for a valid, unexpired reset link; None otherwise."""
    s = get_settings()
    try:
        data = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
        if data.get("purpose") != "reset":
            return None
        return UUID(data["sub"]), str(data["fp"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None


def reset_token_matches(fp: str, password_hash: str | None, version: int) -> bool:
    import hmac
    return hmac.compare_digest(fp, _reset_fingerprint(password_hash, version))


# ---- site editor draft previews ----
PREVIEW_MINUTES = 120


def create_preview_token(tenant_id: UUID) -> str:
    """Lets the editor's preview frame see this store's unpublished pages, for a couple of hours."""
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(minutes=PREVIEW_MINUTES)
    return jwt.encode({"sub": str(tenant_id), "purpose": "page_draft", "exp": exp}, s.jwt_secret, algorithm=s.jwt_algorithm)


def read_preview_token(token: str) -> UUID | None:
    s = get_settings()
    try:
        data = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
        return UUID(data["sub"]) if data.get("purpose") == "page_draft" else None
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None
