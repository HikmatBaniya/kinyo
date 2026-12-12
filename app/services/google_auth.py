"""Google sign-in (OAuth 2.0 authorization-code flow with OpenID Connect).

The browser is sent to Google, Google redirects back to our callback with a code, the
server swaps the code for an ID token (server to server, so the token is trusted without
re-checking its signature, per OIDC Core 3.1.3.7) and then finds, links or creates the user.
"""
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import User

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
STATE_TTL = timedelta(minutes=10)
STATE_AUD = "kinyo:google-state"


class GoogleAuthError(Exception):
    """Message is safe to show to the user."""


@dataclass
class GoogleProfile:
    sub: str
    email: str
    name: str


def _state_key() -> str:
    s = get_settings()
    return s.auth_secret or s.jwt_secret


def allowed_return(url: str) -> bool:
    """Only send tokens back to our own frontends: the CORS origins or any *.localhost in dev."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    origin = f"{parts.scheme}://{parts.netloc}"
    host = parts.hostname or ""
    return origin in get_settings().cors_origin_list or host == "localhost" or host.endswith(".localhost")


def make_state(return_to: str, nonce: str) -> str:
    exp = datetime.now(timezone.utc) + STATE_TTL
    return jwt.encode({"aud": STATE_AUD, "rt": return_to, "n": nonce, "exp": exp}, _state_key(), algorithm="HS256")


def read_state(state: str, nonce_cookie: str | None) -> str:
    """Return the return_to URL. Raises if forged, expired or not started in this browser."""
    try:
        data = jwt.decode(state, _state_key(), algorithms=["HS256"], audience=STATE_AUD)
    except jwt.PyJWTError:
        raise GoogleAuthError("Sign-in link expired. Please try again.")
    if not nonce_cookie or not secrets.compare_digest(str(data.get("n", "")), nonce_cookie):
        raise GoogleAuthError("Sign-in was started in another browser or tab. Please try again.")
    return str(data["rt"])


def authorize_url(redirect_uri: str, state: str, nonce: str) -> str:
    q = {
        "client_id": get_settings().auth_google_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "prompt": "select_account",
    }
    return f"{AUTH_URL}?{urlencode(q)}"


async def exchange_code(code: str, redirect_uri: str, nonce: str) -> GoogleProfile:
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.post(TOKEN_URL, data={
                "code": code,
                "client_id": s.auth_google_id,
                "client_secret": s.auth_google_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            })
    except httpx.HTTPError:
        raise GoogleAuthError("Could not reach Google. Please try again.")
    if r.status_code != 200 or "id_token" not in r.json():
        raise GoogleAuthError("Google sign-in failed. Please try again.")

    # Came straight from Google over TLS, so the signature check is optional; claims still are not.
    claims = jwt.decode(r.json()["id_token"], options={"verify_signature": False})
    if claims.get("iss") not in ISSUERS or claims.get("aud") != s.auth_google_id:
        raise GoogleAuthError("Google sign-in failed. Please try again.")
    if claims.get("nonce") != nonce:
        raise GoogleAuthError("Google sign-in failed. Please try again.")
    if not claims.get("email") or not claims.get("email_verified"):
        raise GoogleAuthError("Your Google account has no verified email address.")
    email = str(claims["email"]).lower()
    name = (claims.get("name") or email.split("@")[0])[:120]
    return GoogleProfile(sub=str(claims["sub"]), email=email, name=name)


async def user_for(db: AsyncSession, p: GoogleProfile) -> User:
    """Existing Google user, else link to the account with the same (verified) email, else sign up."""
    user = (await db.execute(select(User).where(User.google_sub == p.sub))).scalar_one_or_none()
    if user is None:
        user = (await db.execute(select(User).where(User.email == p.email))).scalar_one_or_none()
        if user is None:
            from app.services import platform
            if not await platform.signups_open(db):
                raise GoogleAuthError("New sign-ups are closed right now. Ask a store owner for an invitation.")
            user = User(email=p.email, full_name=p.name, password_hash=None, google_sub=p.sub)
            db.add(user)
        elif user.google_sub and user.google_sub != p.sub:
            raise GoogleAuthError("This email is linked to a different Google account.")
        else:
            user.google_sub = p.sub
        await db.flush()
    if not user.is_active:
        raise GoogleAuthError("This account has been deactivated.")
    return user
