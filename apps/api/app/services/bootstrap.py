import logging

from pydantic import ValidationError
from sqlalchemy import select, text

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import Organisation, OrganisationMembership, User
from app.schemas.auth import RegisterRequest

logger = logging.getLogger(__name__)

BOOTSTRAP_LOCK_ID = 741852963
DEFAULT_WORKSPACE_SLUG = "grag-default-workspace"


def _ensure_default_workspace_membership(db, administrator: User) -> None:
    organisation = db.scalar(
        select(Organisation).where(Organisation.slug == DEFAULT_WORKSPACE_SLUG)
    )
    if organisation is None:
        organisation = Organisation(
            name="GRAG Default Workspace",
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

        email = settings.bootstrap_admin_email.strip().lower()
        full_name = settings.bootstrap_admin_name.strip()
        password = settings.bootstrap_admin_password
        if not email or not full_name or not password:
            if settings.app_env.strip().lower() == "production":
                logger.info(
                    "No legacy bootstrap administrator configured. "
                    "The configured first verified Supabase user can receive Platform Super Admin access."
                )
                return
            raise RuntimeError(
                "No Platform Super Administrator exists. Configure BOOTSTRAP_ADMIN_EMAIL, "
                "BOOTSTRAP_ADMIN_NAME, and BOOTSTRAP_ADMIN_PASSWORD before starting the API."
            )

        if not settings.platform_super_admin_email:
            raise RuntimeError(
                "PLATFORM_SUPER_ADMIN_EMAIL must match BOOTSTRAP_ADMIN_EMAIL "
                "so the bootstrap account is assigned the Platform Super Admin role."
            )
        if email != settings.platform_super_admin_email.strip().lower():
            raise RuntimeError(
                "BOOTSTRAP_ADMIN_EMAIL must match PLATFORM_SUPER_ADMIN_EMAIL. "
                "The bootstrap account is reserved for the platform owner."
            )

        try:
            payload = RegisterRequest(
                email=email,
                full_name=full_name,
                password=password,
            )
        except ValidationError as exc:
            raise RuntimeError(
                "Bootstrap administrator configuration is invalid. "
                "Check the email, name, and password requirements."
            ) from exc

        existing_user = db.scalar(
            select(User.id).where(User.email == str(payload.email))
        )
        if existing_user is not None:
            raise RuntimeError(
                "The configured platform bootstrap email already belongs to an account, "
                "but that account is not a Platform Super Administrator. "
                "Link and promote the existing account through the verified Supabase identity flow."
            )

        administrator = User(
            email=str(payload.email).lower(),
            full_name=payload.full_name,
            password_hash=hash_password(payload.password),
            role="administrator",
            platform_role="super_admin",
            is_active=True,
            email_verified=True,
        )
        db.add(administrator)
        db.flush()
        _ensure_default_workspace_membership(db, administrator)
        logger.info("Platform Super Administrator created and assigned to the platform workspace.")
