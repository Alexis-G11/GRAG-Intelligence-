import logging

from sqlalchemy import select, text

from app.db.session import SessionLocal
from app.models import Organisation, OrganisationMembership, User

logger = logging.getLogger(__name__)

BOOTSTRAP_LOCK_ID = 741852963
DEFAULT_WORKSPACE_SLUG = "grag-default-workspace"


def _ensure_default_workspace_membership(db, administrator: User) -> None:
    organisation = db.scalar(
        select(Organisation).where(Organisation.slug == DEFAULT_WORKSPACE_SLUG)
    )
    if organisation is None:
        organisation = Organisation(
            name="GEORAG Default Workspace",
            slug=DEFAULT_WORKSPACE_SLUG,
            created_by=administrator.id,
            status="active",
        )
        db.add(organisation)
        db.flush()
    membership = db.scalar(
        select(OrganisationMembership).where(
            OrganisationMembership.organisation_id == organisation.id,
            OrganisationMembership.user_id == administrator.id,
        )
    )
    if membership is None:
        db.add(
            OrganisationMembership(
                organisation_id=organisation.id,
                user_id=administrator.id,
                role="administrator",
                status="active",
            )
        )


def ensure_bootstrap_admin() -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": BOOTSTRAP_LOCK_ID},
        )

        # Platform bootstrap is independent of organisation-level administrator
        # memberships. A customer organisation admin must never suppress creation
        # of the configured platform owner account.
        existing_platform_admin = db.scalar(
            select(User)
            .where(User.platform_role == "super_admin")
            .order_by(User.created_at)
            .limit(1)
        )
        if existing_platform_admin is not None:
            _ensure_default_workspace_membership(db, existing_platform_admin)
            logger.info("Platform Super Administrator already exists. Workspace membership verified.")
            return

        # Supabase Auth is the only identity provider. The verified Supabase user
        # whose email matches PLATFORM_SUPER_ADMIN_EMAIL receives Platform Super
        # Admin access on first sign-in; this function then adds the default
        # workspace membership on the next start.
        logger.info(
            "No Platform Super Administrator yet. Sign in through Supabase with "
            "PLATFORM_SUPER_ADMIN_EMAIL to create it."
        )
