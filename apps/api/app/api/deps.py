import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import get_db, set_current_organisation
from app.models import Organisation, OrganisationMembership, User
from app.services.workspaces import ensure_personal_workspace

bearer = HTTPBearer(auto_error=False)
DbSession = Annotated[Session, Depends(get_db)]


@dataclass(frozen=True)
class OrganisationContext:
    organisation: Organisation
    membership: OrganisationMembership

    @property
    def id(self) -> UUID:
        return self.organisation.id

    @property
    def role(self) -> str:
        return self.membership.role


def _resolve_supabase_user(access_token: str, db: Session) -> User | None:
    if not settings.supabase_url or not settings.supabase_anon_key:
        return None
    try:
        response = httpx.get(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/user",
            headers={
                "apikey": settings.supabase_anon_key,
                "Authorization": f"Bearer {access_token}",
            },
            timeout=8.0,
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Authentication service is unavailable")
    if response.status_code != 200:
        return None
    try:
        identity = response.json()
        supabase_id = UUID(identity["id"])
        email = str(identity["email"]).strip().lower()
    except (ValueError, KeyError, TypeError):
        return None
    if not email or not (identity.get("email_confirmed_at") or identity.get("confirmed_at")):
        raise HTTPException(status_code=403, detail="Verify your email address before continuing")

    user = db.scalar(select(User).where(User.supabase_user_id == supabase_id))
    if user is None:
        existing_email = db.scalar(select(User).where(User.email == email))
        if existing_email is not None and existing_email.supabase_user_id is None:
            # A profile created before Supabase Auth (or by an invitation that has not
            # been accepted yet) is attached to the Supabase identity automatically.
            # This is safe only because Supabase has confirmed the user controls this
            # email address (checked above), so keep "Confirm email" enabled in Supabase.
            existing_email.supabase_user_id = supabase_id
            existing_email.email_verified = True
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
            user = db.scalar(select(User).where(User.supabase_user_id == supabase_id))
            if user is None:
                raise HTTPException(status_code=409, detail="Could not sign you in. Please try again.")
        elif existing_email is not None:
            raise HTTPException(
                status_code=409,
                detail="This email is already used by another sign-in. Contact your administrator.",
            )
    if user is None:
        metadata = identity.get("user_metadata") or {}
        full_name = str(metadata.get("full_name") or metadata.get("name") or email.split("@")[0])[:160]
        platform_role = (
            "super_admin"
            if settings.platform_super_admin_email
            and email == settings.platform_super_admin_email.strip().lower()
            else "user"
        )
        user = User(
            email=email,
            full_name=full_name,
            password_hash=hash_password(secrets.token_urlsafe(48)),
            role="viewer",
            platform_role=platform_role,
            supabase_user_id=supabase_id,
            is_active=True,
            email_verified=True,
        )
        try:
            db.add(user)
            db.commit()
            db.refresh(user)
        except IntegrityError:
            db.rollback()
            user = db.scalar(select(User).where(User.supabase_user_id == supabase_id))
            if user is None:
                raise HTTPException(status_code=409, detail="Could not provision your account")
    else:
        if not user.is_active:
            raise HTTPException(status_code=403, detail="Your account is disabled")
        email_owner = db.scalar(
            select(User.id).where(User.email == email, User.id != user.id)
        )
        if email_owner is not None:
            raise HTTPException(
                status_code=409,
                detail="Your verified email is already associated with another account.",
            )
        user.email = email
        user.email_verified = True
    if settings.platform_super_admin_email and email == settings.platform_super_admin_email.strip().lower():
        user.platform_role = "super_admin"
    invited_memberships = db.scalars(
        select(OrganisationMembership).where(
            OrganisationMembership.user_id == user.id,
            OrganisationMembership.status == "invited",
        )
    ).all()
    for membership in invited_memberships:
        membership.status = "active"
    user.email_verified = True
    db.commit()
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Your account is disabled")
    ensure_personal_workspace(db, user)
    return user


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: DbSession,
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized

    # Supabase Auth is the only accepted identity.
    supabase_user = _resolve_supabase_user(credentials.credentials, db)
    if supabase_user is not None:
        return supabase_user

    raise unauthorized


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_current_organisation(
    user: CurrentUser,
    db: DbSession,
    organisation_id: Annotated[UUID | None, Header(alias="X-Organisation-ID")] = None,
) -> OrganisationContext:
    memberships_query = (
        select(OrganisationMembership)
        .join(Organisation, Organisation.id == OrganisationMembership.organisation_id)
        .where(
            OrganisationMembership.user_id == user.id,
            OrganisationMembership.status == "active",
            Organisation.status == "active",
        )
        .order_by(Organisation.name)
    )
    if organisation_id is not None:
        membership = db.scalar(
            memberships_query.where(OrganisationMembership.organisation_id == organisation_id)
        )
        if membership is None:
            raise HTTPException(status_code=404, detail="Organisation not found")
    else:
        memberships = list(db.scalars(memberships_query).all())
        if len(memberships) == 0:
            raise HTTPException(status_code=403, detail="No active organisation membership")
        if len(memberships) > 1:
            raise HTTPException(
                status_code=400,
                detail="Select an organisation using the X-Organisation-ID header",
            )
        membership = memberships[0]

    organisation = db.get(Organisation, membership.organisation_id)
    if organisation is None or organisation.status != "active":
        raise HTTPException(status_code=404, detail="Organisation not found")
    set_current_organisation(db, organisation.id)
    return OrganisationContext(organisation=organisation, membership=membership)


CurrentOrganisation = Annotated[OrganisationContext, Depends(get_current_organisation)]


def require_roles(*roles: str) -> Callable:
    def role_dependency(user: CurrentUser, context: CurrentOrganisation) -> User:
        if context.role not in roles:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to perform this action",
            )
        return user

    return role_dependency
