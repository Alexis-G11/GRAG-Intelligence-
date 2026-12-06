from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models import Organisation, OrganisationMembership, User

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
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
        if payload.get("type") != "access":
            raise unauthorized
        user_id = UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized
    user = db.get(User, user_id)
    if user is None or not user.is_active or not user.email_verified:
        raise unauthorized
    return user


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
            # Do not reveal whether an organisation exists when the user is not a member.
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
    return OrganisationContext(organisation=organisation, membership=membership)


CurrentOrganisation = Annotated[OrganisationContext, Depends(get_current_organisation)]


def require_roles(*roles: str) -> Callable:
    def role_dependency(user: CurrentUser, context: CurrentOrganisation) -> User:
        if context.role not in roles:
            raise HTTPException(
                status_code=403, detail="You do not have permission to perform this action"
            )
        return user

    return role_dependency
