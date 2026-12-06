import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentOrganisation, CurrentUser, DbSession, require_roles
from app.models import Organisation, OrganisationMembership, User

router = APIRouter(prefix="/organisations", tags=["organisations"])


class OrganisationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    slug: str
    status: str
    role: str | None = None


class OrganisationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not slug:
        raise HTTPException(status_code=422, detail="Organisation name must contain letters or numbers")
    return slug[:80]


@router.get("", response_model=list[OrganisationOut])
def list_my_organisations(user: CurrentUser, db: DbSession):
    rows = db.execute(
        select(Organisation, OrganisationMembership.role)
        .join(OrganisationMembership, OrganisationMembership.organisation_id == Organisation.id)
        .where(
            OrganisationMembership.user_id == user.id,
            OrganisationMembership.status == "active",
            Organisation.status == "active",
        )
        .order_by(Organisation.name)
    ).all()
    return [
        OrganisationOut(
            id=organisation.id,
            name=organisation.name,
            slug=organisation.slug,
            status=organisation.status,
            role=role,
        )
        for organisation, role in rows
    ]


@router.get("/current", response_model=OrganisationOut)
def current_organisation(context: CurrentOrganisation):
    organisation = context.organisation
    return OrganisationOut(
        id=organisation.id,
        name=organisation.name,
        slug=organisation.slug,
        status=organisation.status,
        role=context.role,
    )


@router.post("", response_model=OrganisationOut, status_code=201)
def create_organisation(payload: OrganisationCreate, user: CurrentUser, db: DbSession):
    name = payload.name.strip()
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Organisation name is required")
    base_slug = _slugify(name)
    slug = base_slug
    suffix = 2
    while db.scalar(select(Organisation.id).where(Organisation.slug == slug)) is not None:
        slug = f"{base_slug[:75]}-{suffix}"
        suffix += 1

    organisation = Organisation(name=name, slug=slug, created_by=user.id, status="active")
    db.add(organisation)
    db.flush()
    db.add(
        OrganisationMembership(
            organisation_id=organisation.id,
            user_id=user.id,
            role="administrator",
            status="active",
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Could not create organisation; please retry") from exc
    db.refresh(organisation)
    return OrganisationOut(
        id=organisation.id,
        name=organisation.name,
        slug=organisation.slug,
        status=organisation.status,
        role="administrator",
    )


@router.get("/members")
def list_members(
    db: DbSession,
    context: CurrentOrganisation,
    _admin: Annotated[User, Depends(require_roles("administrator", "manager"))],
):
    rows = db.execute(
        select(User, OrganisationMembership.role, OrganisationMembership.status)
        .join(OrganisationMembership, OrganisationMembership.user_id == User.id)
        .where(OrganisationMembership.organisation_id == context.id)
        .order_by(User.full_name)
    ).all()
    return [
        {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": role,
            "status": membership_status,
        }
        for user, role, membership_status in rows
    ]
