import re
import secrets

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.session import set_current_organisation
from app.models import Organisation, OrganisationMembership, User
from app.services.audit import record_audit_event


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:80]


def unique_slug(db: Session, name: str) -> str:
    base = slugify(name) or "workspace"
    slug = base
    while db.scalar(select(Organisation.id).where(Organisation.slug == slug)) is not None:
        slug = f"{base[:73]}-{secrets.token_hex(3)}"
    return slug


def create_workspace(db: Session, user: User, name: str, *, personal: bool = False) -> Organisation:
    """Create an organisation with `user` as its administrator. Caller commits."""
    organisation = Organisation(
        name=name, slug=unique_slug(db, name), created_by=user.id, status="active"
    )
    db.add(organisation)
    db.flush()
    set_current_organisation(db, organisation.id)
    db.add(
        OrganisationMembership(
            organisation_id=organisation.id,
            user_id=user.id,
            role="administrator",
            status="active",
        )
    )
    record_audit_event(
        db,
        organisation_id=organisation.id,
        actor_user_id=user.id,
        action="organisation.created",
        target_type="organisation",
        target_id=str(organisation.id),
        details={"name": name, "slug": organisation.slug, "personal": personal},
    )
    return organisation


def personal_workspace_name(user: User) -> str:
    first = (user.full_name or "").strip().split(" ")[0] or user.email.split("@")[0]
    return f"{first}'s workspace"[:160]


def ensure_personal_workspace(db: Session, user: User) -> None:
    """Give a user with no active workspace a personal one, so individuals can use
    GEORAG straight after sign-up. A personal workspace is an organisation of one,
    so tenant isolation is unchanged."""

    def has_workspace() -> bool:
        return (
            db.scalar(
                select(OrganisationMembership.id)
                .join(Organisation, Organisation.id == OrganisationMembership.organisation_id)
                .where(
                    OrganisationMembership.user_id == user.id,
                    OrganisationMembership.status == "active",
                    Organisation.status == "active",
                )
                .limit(1)
            )
            is not None
        )

    if has_workspace():
        return
    # Serialise first sign-in requests for the same user so only one workspace is made.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"ws:{user.id}"})
    if has_workspace():
        db.commit()
        return
    create_workspace(db, user, personal_workspace_name(user), personal=True)
    db.commit()
    # Do not let this workspace's tenant context leak into the rest of the request.
    db.info.pop("organisation_id", None)
