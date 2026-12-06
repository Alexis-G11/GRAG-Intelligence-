from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def set_current_organisation(db: Session, organisation_id: UUID) -> None:
    db.execute(
        text("SELECT set_config('app.current_organisation_id', :organisation_id, false)"),
        {"organisation_id": str(organisation_id)},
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
            db.execute(text("SELECT set_config('app.current_organisation_id', '', false)"))
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()
