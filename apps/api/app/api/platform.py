from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession
from app.db.session import set_current_organisation
from app.models import Organisation, OrganisationMembership, User
from app.services.audit import record_audit_event

router = APIRouter(prefix="/platform", tags=["platform administration"])


def require_platform_super_admin(user: CurrentUser) -> User:
    if user.platform_role != "super_admin":
        raise HTTPException(status_code=403, detail="Platform Super Admin access required")
    return user


PlatformSuperAdmin = Annotated[User, Depends(require_platform_super_admin)]


class OrganisationStatusUpdate(BaseModel):
    status: str


@router.get("/organisations")
def list_platform_organisations(
    db: DbSession,
    _admin: PlatformSuperAdmin,
):
    rows = db.execute(
        select(Organisation, User.email)
        .outerjoin(User, User.id == Organisation.created_by)
        .order_by(Organisation.created_at.desc())
    ).all()
    return [
        {
            "id": str(org.id),
            "name": org.name,
            "slug": org.slug,
            "status": org.status,
            "created_by_email": email,
            "created_at": org.created_at,
        }
        for org, email in rows
    ]


@router.patch("/organisations/{organisation_id}/status")
def update_platform_organisation_status(
    organisation_id: UUID,
    payload: OrganisationStatusUpdate,
    db: DbSession,
    admin: PlatformSuperAdmin,
):
    if payload.status not in {"active", "suspended"}:
        raise HTTPException(status_code=422, detail="Status must be active or suspended")
    organisation = db.get(Organisation, organisation_id)
    if organisation is None:
        raise HTTPException(status_code=404, detail="Organisation not found")
    previous_status = organisation.status
    set_current_organisation(db, organisation.id)
    organisation.status = payload.status
    record_audit_event(
        db,
        organisation_id=organisation.id,
        actor_user_id=admin.id,
        action="platform.organisation_status_changed",
        target_type="organisation",
        target_id=str(organisation.id),
        details={"previous_status": previous_status, "new_status": payload.status},
    )
    db.commit()
    return {"id": str(organisation.id), "status": organisation.status}


@router.get("/overview")
def platform_overview(db: DbSession, _admin: PlatformSuperAdmin):
    return {
        "organisations": db.scalar(select(func.count()).select_from(Organisation)) or 0,
        "users": db.scalar(select(func.count()).select_from(User)) or 0,
        "memberships": db.scalar(select(func.count()).select_from(OrganisationMembership)) or 0,
        "active_organisations": db.scalar(select(func.count()).select_from(Organisation).where(Organisation.status == "active")) or 0,
    }
