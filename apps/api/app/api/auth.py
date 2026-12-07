from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbSession, _resolve_supabase_user
from app.core.config import settings
from app.core.rate_limit import apply_auth_rate_limit
from app.core.security import hash_refresh_token
from app.schemas.auth import UserOut

# Supabase Auth is the only sign-in method. It handles sign-up, email confirmation,
# password storage and password reset; this API never sees or stores user passwords.
router = APIRouter(tags=["authentication"])
supabase_bearer = HTTPBearer(auto_error=False)
SUPABASE_REFRESH_COOKIE = "grag_supabase_refresh"


class SupabaseSessionExchange(BaseModel):
    # Supabase refresh tokens are short opaque strings (often about 12 characters).
    # Supabase itself validates the token when it is exchanged.
    refresh_token: str = Field(min_length=1, max_length=512)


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
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(supabase_bearer)],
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
