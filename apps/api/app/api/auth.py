import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import httpx
import jwt
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_roles
from app.core.config import settings
from app.core.rate_limit import apply_auth_rate_limit, enforce_rate_limit
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models import AuthSession, EmailVerification, OrganisationMembership, User
from app.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
    UserCreate,
    UserOut,
    VerifyEmailRequest,
)
from app.services.email import email_delivery_configured, send_verification_email

router = APIRouter(tags=["authentication"])
legacy_bearer = HTTPBearer(auto_error=False)
ALLOWED_ROLES = {"administrator", "manager", "analyst", "viewer"}
SUPABASE_REFRESH_COOKIE = "grag_supabase_refresh"


@router.post("/auth/register", response_model=RegisterResponse, status_code=202)
def register(payload: RegisterRequest, request: Request, db: DbSession):
    apply_auth_rate_limit(request, action="register", identity=str(payload.email))
    if settings.app_env.strip().lower() == "production":
        raise HTTPException(status_code=410, detail="Use Supabase Auth to create new accounts.")
    if not email_delivery_configured():
        raise HTTPException(
            status_code=503,
            detail="Account registration is temporarily unavailable because email delivery is not configured.",
        )

    email = str(payload.email).lower()
    enforce_rate_limit("auth-register", email, limit=5, window_seconds=3600)
    generic_message = "If this email can be registered, a verification link will be sent shortly."
    if db.scalar(select(User).where(User.email == email)):
        return RegisterResponse(message=generic_message)

    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role="viewer",
        is_active=False,
        email_verified=False,
    )
    try:
        db.add(user)
        db.flush()
    except IntegrityError:
        db.rollback()
        return RegisterResponse(message=generic_message)

    token = secrets.token_urlsafe(32)
    verification = EmailVerification(
        user_id=user.id,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    db.add(verification)
    db.commit()

    try:
        send_verification_email(user.email, user.full_name, token)
    except Exception as exc:
        db.delete(verification)
        db.delete(user)
        db.commit()
        raise HTTPException(
            status_code=503,
            detail="We could not send the verification email. Please try again later.",
        ) from exc

    return RegisterResponse(message=generic_message)


@router.post("/auth/verify-email")
def verify_email(payload: VerifyEmailRequest, request: Request, db: DbSession):
    apply_auth_rate_limit(request, action="verify-email", identity=hashlib.sha256(payload.token.encode("utf-8")).hexdigest())
    if settings.app_env.strip().lower() == "production":
        raise HTTPException(status_code=410, detail="Email verification is managed by Supabase Auth.")
    token_hash = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    verification = db.scalar(
        select(EmailVerification)
        .where(EmailVerification.token_hash == token_hash)
        .with_for_update()
    )
    now = datetime.now(UTC)
    if verification is None or verification.used_at is not None or verification.expires_at <= now:
        raise HTTPException(
            status_code=400, detail="This verification link is invalid or has expired."
        )

    user = db.get(User, verification.user_id)
    if user is None:
        raise HTTPException(
            status_code=400, detail="This verification link is invalid or has expired."
        )

    user.email_verified = True
    verification.used_at = now
    db.commit()
    return {"message": "Email verified. Your account is now awaiting administrator approval."}


def issue_session(db: Session, user: User) -> TokenResponse:
    refresh = create_refresh_token()
    db.add(
        AuthSession(
            user_id=user.id,
            refresh_token_hash=hash_refresh_token(refresh),
            expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
        )
    )
    db.commit()
    return TokenResponse(
        access_token=create_access_token(str(user.id)),
        refresh_token=refresh,
        expires_in=settings.access_token_minutes * 60,
        user=user,
    )


@router.post("/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, db: DbSession):
    apply_auth_rate_limit(request, action="login", identity=str(payload.email))
    enforce_rate_limit("auth-login", str(payload.email), limit=10, window_seconds=900)
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    if not user.email_verified:
        raise HTTPException(
            status_code=403, detail="Please verify your email address before signing in."
        )
    if not user.is_active:
        raise HTTPException(
            status_code=403, detail="Your account is awaiting administrator approval."
        )
    return issue_session(db, user)


@router.post("/auth/refresh", response_model=TokenResponse)
def refresh_tokens(payload: RefreshRequest, request: Request, db: DbSession):
    apply_auth_rate_limit(request, action="refresh", identity=hash_refresh_token(payload.refresh_token))
    token_hash = hash_refresh_token(payload.refresh_token)
    session = db.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == token_hash).with_for_update()
    )
    now = datetime.now(UTC)
    if session is None or session.revoked_at is not None or session.expires_at <= now:
        raise HTTPException(status_code=401, detail="Refresh token is invalid or expired")
    user = db.get(User, session.user_id)
    if user is None or not user.is_active or not user.email_verified:
        raise HTTPException(status_code=401, detail="User account is unavailable")
    session.revoked_at = now
    # Commit revocation before issuing a replacement so concurrent refreshes cannot reuse it.
    db.commit()
    return issue_session(db, user)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(payload: LogoutRequest, db: DbSession):
    session = db.scalar(
        select(AuthSession).where(
            AuthSession.refresh_token_hash == hash_refresh_token(payload.refresh_token)
        )
    )
    if session and session.revoked_at is None:
        session.revoked_at = datetime.now(UTC)
        db.commit()


@router.post("/auth/link-supabase")
def link_legacy_account(
    payload: dict,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(legacy_bearer)],
    db: DbSession,
):
    if credentials is None:
        raise HTTPException(status_code=401, detail="Sign in with your existing account first")
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(status_code=503, detail="Supabase Auth is not configured")
    try:
        legacy_payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
        if legacy_payload.get("type") != "access":
            raise ValueError("Invalid token type")
        legacy_user_id = UUID(legacy_payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Existing account session is invalid")
    user = db.get(User, legacy_user_id)
    if user is not None:
        enforce_rate_limit("auth-link", str(user.id), limit=5, window_seconds=3600)
    if user is None or not user.is_active or not user.email_verified:
        raise HTTPException(status_code=403, detail="Existing account is not eligible for linking")
    supabase_token = str(payload.get("supabase_access_token", ""))
    if len(supabase_token) < 20:
        raise HTTPException(status_code=422, detail="A valid Supabase access token is required")
    try:
        response = httpx.get(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/user",
            headers={
                "apikey": settings.supabase_anon_key,
                "Authorization": f"Bearer {supabase_token}",
            },
            timeout=8.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Supabase Auth is unavailable") from exc
    if response.status_code != 200:
        raise HTTPException(status_code=401, detail="Supabase session is invalid")
    identity = response.json()
    if not (identity.get("email_confirmed_at") or identity.get("confirmed_at")):
        raise HTTPException(status_code=403, detail="Verify the Supabase email before linking")
    if str(identity.get("email", "")).strip().lower() != user.email.lower():
        raise HTTPException(status_code=403, detail="The verified Supabase email must match your existing account")
    try:
        supabase_user_id = UUID(identity["id"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=401, detail="Supabase identity is invalid")
    linked = db.scalar(select(User).where(User.supabase_user_id == supabase_user_id))
    if linked is not None and linked.id != user.id:
        raise HTTPException(status_code=409, detail="This Supabase identity is already linked")
    if user.supabase_user_id is not None and user.supabase_user_id != supabase_user_id:
        raise HTTPException(status_code=409, detail="This account is already linked to another Supabase identity")
    user.supabase_user_id = supabase_user_id
    user.email_verified = True
    if settings.platform_super_admin_email and user.email.lower() == settings.platform_super_admin_email.strip().lower():
        user.platform_role = "super_admin"
    db.commit()
    return {"message": "Your existing account is now linked to Supabase Auth."}


class SupabaseSessionExchange(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=512)


def _validate_session_origin(request: Request) -> None:
    if settings.app_env.strip().lower() == "production":
        if request.headers.get("origin") != settings.web_origin:
            raise HTTPException(status_code=403, detail="Invalid session request origin")
        if request.headers.get("x-grag-session") != "1":
            raise HTTPException(status_code=403, detail="Session request header is required")


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    production = settings.app_env.strip().lower() == "production"
    response.set_cookie(
        key=SUPABASE_REFRESH_COOKIE,
        value=refresh_token,
        max_age=settings.refresh_token_days * 24 * 60 * 60,
        httponly=True,
        secure=production,
        samesite="none" if production else "lax",
        path="/api/v1/auth/session",
    )


@router.post("/auth/session")
def exchange_supabase_session(
    payload: SupabaseSessionExchange,
    request: Request,
    user: CurrentUser,
    response: Response,
    user_session_db: DbSession,
):
    apply_auth_rate_limit(request, action="refresh", identity=hash_refresh_token(payload.refresh_token))
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(status_code=503, detail="Supabase Auth is not configured")
    try:
        refreshed = httpx.post(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/token?grant_type=refresh_token",
            headers={"apikey": settings.supabase_anon_key, "Content-Type": "application/json"},
            json={"refresh_token": payload.refresh_token},
            timeout=10.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Authentication service is unavailable") from exc
    if refreshed.status_code != 200:
        raise HTTPException(status_code=401, detail="Supabase refresh session is invalid")
    session_data = refreshed.json()
    rotated_refresh_token = str(session_data.get("refresh_token", ""))
    rotated_access_token = str(session_data.get("access_token", ""))
    refreshed_user = _resolve_supabase_user(rotated_access_token, user_session_db)
    if not rotated_refresh_token or refreshed_user is None or refreshed_user.id != user.id:
        raise HTTPException(status_code=401, detail="Access and refresh credentials do not belong to the same account")
    _set_refresh_cookie(response, rotated_refresh_token)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return {"user": UserOut.model_validate(user)}


@router.post("/auth/session/refresh")
def refresh_supabase_session(
    request: Request,
    response: Response,
    db: DbSession,
    refresh_token: Annotated[str | None, Cookie(alias=SUPABASE_REFRESH_COOKIE)] = None,
):
    _validate_session_origin(request)
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Session expired. Sign in again.")
    apply_auth_rate_limit(request, action="refresh", identity=hash_refresh_token(refresh_token))
    try:
        refreshed = httpx.post(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/token?grant_type=refresh_token",
            headers={"apikey": settings.supabase_anon_key, "Content-Type": "application/json"},
            json={"refresh_token": refresh_token},
            timeout=10.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Authentication service is unavailable") from exc
    if refreshed.status_code != 200:
        response.delete_cookie(
            key=SUPABASE_REFRESH_COOKIE,
            path="/api/v1/auth/session",
            secure=settings.app_env.strip().lower() == "production",
            httponly=True,
            samesite="none" if settings.app_env.strip().lower() == "production" else "lax",
        )
        raise HTTPException(status_code=401, detail="Session expired. Sign in again.")
    data = refreshed.json()
    access_token = str(data.get("access_token", ""))
    next_refresh = str(data.get("refresh_token", ""))
    if not access_token or not next_refresh:
        raise HTTPException(status_code=502, detail="Authentication service returned an invalid session")
    user = _resolve_supabase_user(access_token, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Could not validate refreshed identity")
    _set_refresh_cookie(response, next_refresh)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return {"access_token": access_token, "expires_in": data.get("expires_in", 3600)}


@router.post("/auth/session/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout_supabase_session(
    request: Request,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(legacy_bearer)],
    refresh_token: Annotated[str | None, Cookie(alias=SUPABASE_REFRESH_COOKIE)] = None,
):
    _validate_session_origin(request)
    if credentials is not None and settings.supabase_url and settings.supabase_anon_key:
        try:
            httpx.post(
                f"{settings.supabase_url.rstrip('/')}/auth/v1/logout",
                headers={
                    "apikey": settings.supabase_anon_key,
                    "Authorization": f"Bearer {credentials.credentials}",
                },
                timeout=8.0,
            )
        except httpx.HTTPError:
            pass
    response.delete_cookie(
        key=SUPABASE_REFRESH_COOKIE,
        path="/api/v1/auth/session",
        secure=settings.app_env.strip().lower() == "production",
        httponly=True,
        samesite="none" if settings.app_env.strip().lower() == "production" else "lax",
    )


@router.get("/auth/me", response_model=UserOut)
def me(user: CurrentUser):
    return user


@router.get("/users")
def list_users():
    raise HTTPException(
        status_code=410,
        detail="Global user administration has been retired. Use the organisation members API.",
    )


@router.post("/users", status_code=410)
def create_user():
    raise HTTPException(
        status_code=410,
        detail="Use the organisation invitation API to add members.",
    )


@router.patch("/users/{user_id}/role", status_code=410)
def update_user_role(user_id: UUID):
    raise HTTPException(
        status_code=410,
        detail="Use PATCH /organisations/members/{user_id}/role.",
    )


@router.patch("/users/{user_id}/active", status_code=410)
def set_user_active(user_id: UUID):
    raise HTTPException(
        status_code=410,
        detail="Use PATCH /organisations/members/{user_id}/status.",
    )
