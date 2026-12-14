from datetime import datetime, timezone
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.core.ratelimit import enforce
from app.core.security import (
    RESET_MINUTES, create_access_token, create_reset_token, hash_password, read_reset_token, reset_token_matches, verify_password,
)
from app.models import User
from app.schemas import (
    ForgotPasswordIn, LoginIn, PasswordChangeIn, ProfileIn, RegisterIn, ResetCheckOut, ResetPasswordIn, TokenOut, UserOut,
)
from app.services import google_auth
from app.services.google_auth import GoogleAuthError
from app.services import platform
from app.services import media
from app.services import email as mail

router = APIRouter(prefix="/auth", tags=["auth"])
_DUMMY_HASH = hash_password("kinyo-timing-equaliser")


@router.post("/register", response_model=TokenOut, status_code=201)
async def register(body: RegisterIn, request: Request, db: AsyncSession = Depends(get_db)):
    await enforce(request, "register", 5, 3600)
    email = body.email.lower()
    if not await platform.signups_open(db):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "New sign-ups are closed right now. Ask a store owner for an invitation.")
    if (await db.execute(select(User.id).where(User.email == email))).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    user = User(email=email, password_hash=hash_password(body.password), full_name=body.full_name)
    db.add(user)
    await db.flush()
    return TokenOut(access_token=create_access_token(user.id, user.token_version), user=UserOut.of(user))


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, request: Request, db: AsyncSession = Depends(get_db)):
    email = body.email.lower()
    await enforce(request, "login-ip", 20, 600)
    await enforce(request, "login-email", 8, 900, subject=email)  # slows guessing spread over many addresses
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user and user.password_hash is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "This account signs in with Google. Use \"Continue with Google\"."
        )
    if not user:
        verify_password(body.password, _DUMMY_HASH)  # same work as a real check, so timing doesn't reveal which emails exist
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    return TokenOut(access_token=create_access_token(user.id, user.token_version), user=UserOut.of(user))


# ---------------- forgot / reset password ----------------
_last_reset_mail: dict[str, float] = {}
RESET_COOLDOWN_S = 60


def _mask(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:2]}{'*' * max(3, len(local) - 2)}@{domain}"


def _check_password_rules(pw: str, user: User) -> None:
    if pw.strip() != pw or pw.lower() in (user.email.lower(), user.full_name.lower()):
        raise HTTPException(422, "Choose a stronger password: no spaces at the ends, and not your email or name")


@router.post("/password/forgot", status_code=202)
async def forgot_password(body: ForgotPasswordIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Emails a one-time reset link. The answer is the same whether or not the address has an
    account, so this can't be used to find out who is registered."""
    import time
    email = body.email.lower()
    await enforce(request, "forgot-ip", 10, 3600)
    await enforce(request, "forgot-email", 3, 3600, subject=email)
    done = {"message": "If an account uses that email, we've sent a link to reset the password."}
    now = time.monotonic()
    if now - _last_reset_mail.get(email, -1e9) < RESET_COOLDOWN_S:
        return done  # one email a minute per address
    _last_reset_mail[email] = now
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if not user or not user.is_active:
        return done
    token = create_reset_token(user.id, user.password_hash, user.token_version)
    url = f"{get_settings().dashboard_url.rstrip('/')}/reset-password?{urlencode({'token': token})}"
    subject, h, t = mail.password_reset(user.full_name, url, RESET_MINUTES)
    await mail.send(user.email, subject, h, t)
    return done


async def _user_for_reset(token: str, db: AsyncSession) -> User:
    bad = HTTPException(400, "This reset link has expired or was already used. Ask for a new one.")
    claims = read_reset_token(token)
    if not claims:
        raise bad
    user = await db.get(User, claims[0])
    if not user or not user.is_active or not reset_token_matches(claims[1], user.password_hash, user.token_version):
        raise bad
    return user


@router.get("/password/reset", response_model=ResetCheckOut)
async def check_reset_link(request: Request, token: str = Query(max_length=2000), db: AsyncSession = Depends(get_db)):
    await enforce(request, "reset-ip", 30, 3600)
    user = await _user_for_reset(token, db)
    return ResetCheckOut(email=_mask(user.email))


@router.post("/password/reset", response_model=TokenOut)
async def reset_password(body: ResetPasswordIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Sets the new password, signs out every session and signs this browser in."""
    await enforce(request, "reset-ip", 30, 3600)
    user = await _user_for_reset(body.token, db)
    _check_password_rules(body.new_password, user)
    user.password_hash = hash_password(body.new_password)
    user.token_version += 1
    user.password_changed_at = datetime.now(timezone.utc)
    return TokenOut(access_token=create_access_token(user.id, user.token_version), user=UserOut.of(user))


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(current_user)):
    return UserOut.of(user)


@router.patch("/me", response_model=UserOut)
async def update_profile(body: ProfileIn, user: User = Depends(current_user)):
    name = " ".join(body.full_name.split())
    if not name:
        raise HTTPException(422, "Enter your name")
    user.full_name = name
    return UserOut.of(user)


@router.post("/me/avatar", response_model=UserOut)
async def upload_avatar(file: UploadFile = File(...), user: User = Depends(current_user)):
    """Saves a square 512 px photo and makes it the profile picture straight away."""
    user.avatar_url = await media.save_image(f"users/{user.id}", file, square=512)
    return UserOut.of(user)


@router.delete("/me/avatar", response_model=UserOut)
async def remove_avatar(user: User = Depends(current_user)):
    user.avatar_url = None
    return UserOut.of(user)


@router.post("/me/password", response_model=TokenOut)
async def change_password(body: PasswordChangeIn, user: User = Depends(current_user)):
    """Change (or, for Google-only accounts, set) the password. Signs out every other session:
    their tokens carry the old token_version. Returns a fresh token for this one."""
    if user.password_hash is not None:
        if not body.current_password or not verify_password(body.current_password, user.password_hash):
            raise HTTPException(422, "Your current password isn't right")
        if verify_password(body.new_password, user.password_hash):
            raise HTTPException(422, "Choose a password you haven't used here before")
    if body.new_password.strip() != body.new_password or body.new_password.lower() in (user.email.lower(), user.full_name.lower()):
        raise HTTPException(422, "Choose a stronger password: no spaces at the ends, and not your email or name")
    user.password_hash = hash_password(body.new_password)
    user.token_version += 1
    user.password_changed_at = datetime.now(timezone.utc)
    return TokenOut(access_token=create_access_token(user.id, user.token_version), user=UserOut.of(user))



# ---------- Google sign-in ----------
# The dashboard sends the browser to /google/start?return_to=<its callback page>. After Google,
# /google/callback redirects to return_to with "#token=..." (or "#error=...") in the fragment,
# which never reaches a server or its logs. One route does both login and sign-up.

NONCE_COOKIE = "kinyo_g_nonce"


def _redirect_uri(request: Request) -> str:
    return get_settings().auth_google_redirect_uri or str(request.url_for("google_callback"))


def _back(return_to: str, **frag: str) -> RedirectResponse:
    r = RedirectResponse(f"{return_to}#{urlencode(frag)}", status_code=303)
    r.delete_cookie(NONCE_COOKIE, path="/v1/auth/google")
    return r


@router.get("/providers")
async def providers():
    """Which sign-in buttons the dashboard should show."""
    return {"google": get_settings().google_enabled}


@router.get("/google/start")
async def google_start(request: Request, return_to: str = Query(..., max_length=500)):
    if not get_settings().google_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Google sign-in is not configured")
    if not google_auth.allowed_return(return_to):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "return_to is not an allowed address")
    nonce = secrets.token_urlsafe(24)
    url = google_auth.authorize_url(_redirect_uri(request), google_auth.make_state(return_to, nonce), nonce)
    r = RedirectResponse(url, status_code=303)
    # Binds the callback to this browser (login CSRF). Lax still rides along on Google's top-level redirect back.
    r.set_cookie(NONCE_COOKIE, nonce, max_age=600, httponly=True, samesite="lax",
                 secure=request.url.scheme == "https", path="/v1/auth/google")
    return r


@router.get("/google/callback", name="google_callback")
async def google_callback(
    request: Request,
    state: str = "",
    code: str = "",
    error: str = "",
    db: AsyncSession = Depends(get_db),
):
    nonce = request.cookies.get(NONCE_COOKIE)
    try:
        return_to = google_auth.read_state(state, nonce)
    except GoogleAuthError as e:
        # No trusted place to send the user back to: answer here.
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    if error or not code:
        return _back(return_to, error="Google sign-in was cancelled." if error == "access_denied" else "Google sign-in failed.")
    try:
        profile = await google_auth.exchange_code(code, _redirect_uri(request), nonce)
        user = await google_auth.user_for(db, profile)
    except GoogleAuthError as e:
        return _back(return_to, error=str(e))
    await db.commit()  # the dashboard calls /auth/me right after this redirect
    return _back(return_to, token=create_access_token(user.id, user.token_version))
