
import logging

from pydantic import ValidationError
from sqlalchemy import select, text

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import User
from app.schemas.auth import RegisterRequest

logger = logging.getLogger(__name__)

# Coordinates bootstrap across multiple API instances using PostgreSQL.
BOOTSTRAP_LOCK_ID = 741852963


def ensure_bootstrap_admin() -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": BOOTSTRAP_LOCK_ID},
        )

        existing_admin = db.scalar(
            select(User.id)
            .where(User.role == "administrator")
            .limit(1)
        )

        if existing_admin is not None:
            logger.info("Bootstrap administrator already exists. Skipping creation.")
            return

        email = settings.bootstrap_admin_email.strip().lower()
        full_name = settings.bootstrap_admin_name.strip()
        password = settings.bootstrap_admin_password

        if not email or not full_name or not password:
            raise RuntimeError(
                "No administrator exists. Configure "
                "BOOTSTRAP_ADMIN_EMAIL, BOOTSTRAP_ADMIN_NAME, "
                "and BOOTSTRAP_ADMIN_PASSWORD before starting the API."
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
                "The configured bootstrap email already belongs to another "
                "account, but no administrator exists. Resolve this conflict "
                "before starting the API."
            )

        administrator = User(
            email=str(payload.email).lower(),
            full_name=payload.full_name,
            password_hash=hash_password(payload.password),
            role="administrator",
            is_active=True,
            email_verified=True,
        )

        db.add(administrator)
        db.flush()

        logger.info("Bootstrap administrator created successfully.")
