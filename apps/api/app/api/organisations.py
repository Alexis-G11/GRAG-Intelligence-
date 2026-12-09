import logging
import re
import secrets
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentOrganisation, CurrentUser, DbSession, require_roles
from app.core.config import settings
from app.core.rate_limit import enforce_rate_limit
from app.core.security import hash_password
from app.models import AuditEvent, Organisation, OrganisationMembership, User
from app.services.audit import record_audit_event
from app.services.workspaces import create_workspace

router = APIRouter(prefix="/organisations", tags=["organisations"])
logger = logging.getLogger(__name__)
ALLOWED_MEMBER_ROLES = {"manager", "analyst", "viewer"}


class OrganisationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    slug: str
    status: str
    role: str | None = None


class OrganisationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)


class MemberInvite(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=160)
    role: str = Field(default="viewer")


class MemberRoleUpdate(BaseModel):
    role: str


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
            id=org.id, name=org.name, slug=org.slug, status=org.status, role=role
        )
        for org, role in rows
    ]


@router.get("/current", response_model=OrganisationOut)
def current_organisation(context: CurrentOrganisation):
    org = context.organisation
    return OrganisationOut(
        id=org.id, name=org.name, slug=org.slug, status=org.status, role=context.role
    )


@router.post("", response_model=OrganisationOut, status_code=201)
def create_organisation(payload: OrganisationCreate, user: CurrentUser, db: DbSession):
    name = payload.name.strip()
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Organisation name is required")
    if not re.search(r"[A-Za-z0-9]", name):
        raise HTTPException(status_code=422, detail="Organisation name must contain letters or numbers")
    organisation = create_workspace(db, user, name)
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


@router.post("/members/invite", status_code=202)
def invite_member(
    payload: MemberInvite,
    db: DbSession,
    context: CurrentOrganisation,
    _admin: Annotated[User, Depends(require_roles("administrator"))],
):
    enforce_rate_limit(
        "organisation-invite",
        f"{context.id}:{_admin.id}",
        limit=20,
        window_seconds=3600,
    )
    if payload.role not in ALLOWED_MEMBER_ROLES:
        raise HTTPException(status_code=422, detail="Choose manager, analyst, or viewer")
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail="Supabase invitations are not configured")
    email = str(payload.email).lower()
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        membership = db.scalar(
            select(OrganisationMembership).where(
                OrganisationMembership.organisation_id == context.id,
                OrganisationMembership.user_id == existing.id,
            )
        )
        if membership is not None:
            raise HTTPException(status_code=409, detail="This person is already a member")
        if existing.supabase_user_id is None or not existing.email_verified:
            raise HTTPException(
                status_code=409,
                detail="This account must complete verified Supabase account linking before joining another workspace.",
            )
        db.add(
            OrganisationMembership(
                organisation_id=context.id,
                user_id=existing.id,
                role=payload.role,
                status="active",
            )
        )
        record_audit_event(
            db,
            organisation_id=context.id,
            actor_user_id=_admin.id,
            action="member.added",
            target_type="user",
            target_id=str(existing.id),
            details={"email": email, "role": payload.role},
        )
        db.commit()
        return {"message": "Existing account added to this organisation", "email": email, "role": payload.role}
    try:
        response = httpx.post(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/invite",
            headers={
                "apikey": settings.supabase_service_role_key,
                "Authorization": f"Bearer {settings.supabase_service_role_key}",
                "Content-Type": "application/json",
            },
            json={
                "email": email,
                "data": {"full_name": payload.full_name.strip()},
            },
            timeout=12.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Supabase invitation service is unavailable") from exc
    if response.status_code not in (200, 201):
        try:
            failure = response.json()
        except ValueError:
            failure = {}
        error_code = str(failure.get("error_code") or "") if isinstance(failure, dict) else ""
        logger.warning(
            "Supabase invite failed: status=%s error_code=%s", response.status_code, error_code or "-"
        )
        if error_code in {"email_exists", "user_already_exists"} or response.status_code == 422:
            raise HTTPException(
                status_code=409,
                detail=(
                    "This email already has an account. Ask them to sign in to GEORAG once, "
                    "then invite them again to add them to this workspace."
                ),
            )
        if response.status_code == 429 or error_code.startswith("over_"):
            raise HTTPException(
                status_code=429,
                detail="Too many emails were sent recently. Please try the invitation again later.",
            )
        raise HTTPException(status_code=502, detail="Supabase could not send the invitation")
    try:
        identity = response.json()
        supabase_id = UUID(identity["id"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=502, detail="Supabase returned an invalid invitation response")

    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(secrets.token_urlsafe(48)),
        role="viewer",
        platform_role="user",
        supabase_user_id=supabase_id,
        is_active=True,
        email_verified=False,
    )
    db.add(user)
    try:
        db.flush()
        db.add(
            OrganisationMembership(
                organisation_id=context.id,
                user_id=user.id,
                role=payload.role,
                status="invited",
            )
        )
        record_audit_event(
            db,
            organisation_id=context.id,
            actor_user_id=_admin.id,
            action="member.invited",
            target_type="user",
            target_id=str(user.id),
            details={"email": email, "role": payload.role},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Invitation could not be saved") from exc
    return {"message": "Invitation sent", "email": email, "role": payload.role}


@router.patch("/members/{user_id}/role")
def update_member_role(
    user_id: UUID,
    payload: MemberRoleUpdate,
    db: DbSession,
    context: CurrentOrganisation,
    admin: Annotated[User, Depends(require_roles("administrator"))],
):
    if payload.role not in ALLOWED_MEMBER_ROLES | {"administrator"}:
        raise HTTPException(status_code=422, detail="Invalid organisation role")
    membership = db.scalar(
        select(OrganisationMembership).where(
            OrganisationMembership.organisation_id == context.id,
            OrganisationMembership.user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=404, detail="Organisation member not found")
    if user_id == admin.id and payload.role != "administrator":
        raise HTTPException(status_code=409, detail="You cannot remove your own administrator role")
    if membership.role == "administrator" and payload.role != "administrator" and membership.status == "active":
        active_admins = db.scalars(
            select(OrganisationMembership)
            .where(
                OrganisationMembership.organisation_id == context.id,
                OrganisationMembership.role == "administrator",
                OrganisationMembership.status == "active",
            )
            .with_for_update()
        ).all()
        if len(active_admins) <= 1:
            raise HTTPException(
                status_code=409,
                detail="This is the organisation's last active administrator. Promote another member first.",
            )
    previous_role = membership.role
    membership.role = payload.role
    record_audit_event(
        db,
        organisation_id=context.id,
        actor_user_id=admin.id,
        action="member.role_changed",
        target_type="user",
        target_id=str(user_id),
        details={"previous_role": previous_role, "new_role": payload.role},
    )
    db.commit()
    return {"user_id": str(user_id), "role": membership.role, "status": membership.status}


@router.get("/audit-events")
def list_audit_events(
    db: DbSession,
    context: CurrentOrganisation,
    _admin: Annotated[User, Depends(require_roles("administrator", "manager"))],
    limit: int = 100,
):
    rows = db.scalars(
        select(AuditEvent)
        .where(AuditEvent.organisation_id == context.id)
        .order_by(AuditEvent.created_at.desc())
        .limit(min(max(limit, 1), 250))
    ).all()
    return [
        {
            "id": str(row.id),
            "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "details": row.details,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.patch("/members/{user_id}/status")
def update_member_status(
    user_id: UUID,
    active: bool,
    db: DbSession,
    context: CurrentOrganisation,
    admin: Annotated[User, Depends(require_roles("administrator"))],
):
    if user_id == admin.id and not active:
        raise HTTPException(status_code=409, detail="You cannot suspend your own membership")
    membership = db.scalar(
        select(OrganisationMembership).where(
            OrganisationMembership.organisation_id == context.id,
            OrganisationMembership.user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=404, detail="Organisation member not found")
    if not active and membership.role == "administrator" and membership.status == "active":
        active_admins = db.scalars(
            select(OrganisationMembership)
            .where(
                OrganisationMembership.organisation_id == context.id,
                OrganisationMembership.role == "administrator",
                OrganisationMembership.status == "active",
            )
            .with_for_update()
        ).all()
        if len(active_admins) <= 1:
            raise HTTPException(
                status_code=409,
                detail="This is the organisation's last active administrator. Promote another member first.",
            )
    previous_status = membership.status
    membership.status = "active" if active else "suspended"
    record_audit_event(
        db,
        organisation_id=context.id,
        actor_user_id=admin.id,
        action="member.status_changed",
        target_type="user",
        target_id=str(user_id),
        details={"previous_status": previous_status, "new_status": membership.status},
    )
    db.commit()
    return {"user_id": str(user_id), "status": membership.status}
