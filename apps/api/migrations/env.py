import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import settings
from app.db.base import Base
from app.models import (  # noqa: F401
    AuditEvent,
    AuthSession,
    Collection,
    Document,
    DocumentChunk,
    EmailVerification,
    IngestionJob,
    Organisation,
    OrganisationMembership,
    User,
)

config = context.config
# Migrations may run as the schema owner (MIGRATION_DATABASE_URL) while the app and
# worker connect as a restricted role (DATABASE_URL) without SUPERUSER or BYPASSRLS.
_migration_url = os.environ.get("MIGRATION_DATABASE_URL", "").strip() or settings.database_url
for _prefix in ("postgres://", "postgresql://"):
    if _migration_url.startswith(_prefix):
        _migration_url = _migration_url.replace(_prefix, "postgresql+psycopg://", 1)
config.set_main_option("sqlalchemy.url", _migration_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=_migration_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
