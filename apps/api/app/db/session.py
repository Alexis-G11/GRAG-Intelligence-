from uuid import UUID

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@event.listens_for(Session, "after_begin")
def _apply_tenant_context(session, _transaction, connection) -> None:
    organisation_id = session.info.get("organisation_id")
    if organisation_id:
        connection.execute(
            text("SELECT set_config('app.current_organisation_id', :organisation_id, true)"),
            {"organisation_id": organisation_id},
        )


def set_current_organisation(db: Session, organisation_id: UUID) -> None:
    # Store the tenant on the ORM session. The after_begin hook applies it
    # transaction-locally after every commit, preventing pooled-connection leakage.
    db.info["organisation_id"] = str(organisation_id)
    db.execute(
        text("SELECT set_config('app.current_organisation_id', :organisation_id, true)"),
        {"organisation_id": str(organisation_id)},
    )



def validate_database_role() -> None:
    if settings.app_env.strip().lower() != "production":
        return
    with engine.connect() as connection:
        role = connection.execute(
            text(
                "SELECT rolsuper, rolbypassrls FROM pg_roles "
                "WHERE rolname = current_user"
            )
        ).one_or_none()
    if role is None or role.rolsuper or role.rolbypassrls:
        raise RuntimeError(
            "Production DATABASE_URL must use a non-superuser PostgreSQL role "
            "without BYPASSRLS so tenant row-level security is enforced."
        )

def get_db():
    db = SessionLocal()
    try:
        db.execute(text("SELECT set_config('app.current_organisation_id', '', false)"))
        db.commit()
        yield db
    finally:
        try:
            db.rollback()
            db.info.pop("organisation_id", None)
            db.execute(text("SELECT set_config('app.current_organisation_id', '', false)"))
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()
