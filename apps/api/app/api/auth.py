import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_roles
from app.core.config import settings
from app.core.rate_limit import apply_auth_rate_limit
from app.core.security import create_access_token, create_refresh_token, hash_password, hash_refresh_token, verify_password
from app.models import AuthSession, EmailVerification, User
from app.services.email import email_delivery_configured, send_verification_email
from app.schemas.auth import LoginRequest, LogoutRequest, RefreshRequest, RegisterRequest, RegisterResponse, TokenResponse, UserCreate, UserOut, VerifyEmailRequest

router = APIRouter(tags=["authentication"])
ALLOWED_ROLES = {"administrator", "manager", "analyst", "viewer"}


@router.post("/auth/register", response_model=RegisterResponse, status_code=202)
def register(payload: RegisterRequest, request: Request, db: DbSession):
    apply_auth_rate_limit(request, action="register", identity=str(payload.email))
    if not email_delivery_configured():
        raise HTTPException(
            status_code=503,
            detail="Account registration is temporarily unavailable because email delivery is not configured.",
        )

    email = str(payload.email).lower()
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
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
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
    token_identity = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    apply_auth_rate_limit(request, action="verify-email", identity=token_identity)
    token_hash = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    verification = db.scalar(
        select(EmailVerification)
        .where(EmailVerification.token_hash == token_hash)
        .with_for_update()
    )
    now = datetime.now(timezone.utc)
    if (
        verification is None
        or verification.used_at is not None
        or verification.expires_at <= now
    ):
        raise HTTPException(status_code=400, detail="This verification link is invalid or has expired.")

    user = db.get(User, verification.user_id)
    if user is None:
        raise HTTPException(status_code=400, detail="This verification link is invalid or has expired.")

    user.email_verified = True
    verification.used_at = now
    db.commit()
    return {"message": "Email verified. Your account is now awaiting administrator approval."}


def issue_session(db: Session, user: User) -> TokenResponse:
    refresh = create_refresh_token()
    db.add(AuthSession(
        user_id=user.id,
        refresh_token_hash=hash_refresh_token(refresh),
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days),
    ))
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
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    if not user.email_verified:
        raise HTTPException(status_code=403, detail="Please verify your email address before signing in.")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Your account is awaiting administrator approval.")
    return issue_session(db, user)


@router.post("/auth/refresh", response_model=TokenResponse)
def refresh_tokens(payload: RefreshRequest, request: Request, db: DbSession):
    apply_auth_rate_limit(request, action="refresh", identity=hash_refresh_token(payload.refresh_token))
    token_hash = hash_refresh_token(payload.refresh_token)
    session = db.scalar(
        select(AuthSession)
        .where(AuthSession.refresh_token_hash == token_hash)
        .with_for_update()
    )
    now = datetime.now(timezone.utc)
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
    session = db.scalar(select(AuthSession).where(
        AuthSession.refresh_token_hash == hash_refresh_token(payload.refresh_token)
    ))
    if session and session.revoked_at is None:
        session.revoked_at = datetime.now(timezone.utc)
        db.commit()
    return None


@router.get("/auth/me", response_model=UserOut)
def me(user: CurrentUser):
    return user


@router.get("/users", response_model=list[UserOut])
def list_users(
    db: DbSession,
    _admin: Annotated[User, Depends(require_roles("administrator"))],
):
    return list(db.scalars(select(User).order_by(User.created_at)).all())


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreate,
    db: DbSession,
    _admin: Annotated[User, Depends(require_roles("administrator"))],
):
    email = payload.email.lower()
    if payload.role not in ALLOWED_ROLES or payload.role == "administrator":
        raise HTTPException(status_code=422, detail="Choose a permitted non-administrator role")
    if not payload.full_name.strip():
        raise HTTPException(status_code=422, detail="Full name is required")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="A user with this email already exists")
    user = User(email=email, full_name=payload.full_name.strip(), password_hash=hash_password(payload.password), role=payload.role)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.patch("/users/{user_id}/role", response_model=UserOut)
def update_user_role(
    user_id: UUID,
    role: str,
    db: DbSession,
    admin: Annotated[User, Depends(require_roles("administrator"))],
):
    if role not in ALLOWED_ROLES:
        raise HTTPException(status_code=422, detail="Invalid role")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == admin.id and role != "administrator":
        raise HTTPException(status_code=409, detail="You cannot remove your own administrator role")
    user.role = role
    db.commit()
    db.refresh(user)
    return user


@router.patch("/users/{user_id}/active", response_model=UserOut)
def set_user_active(
    user_id: UUID,
    active: bool,
    db: DbSession,
    admin: Annotated[User, Depends(require_roles("administrator"))],
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == admin.id and not active:
        raise HTTPException(status_code=409, detail="You cannot deactivate your own account")
    user.is_active = active
    db.commit()
    db.refresh(user)
    return user
