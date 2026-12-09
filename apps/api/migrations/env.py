import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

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
            unlock_tables_without_policies(connection)


# Supabase can switch on row-level security for every new table automatically. GEORAG
# only isolates tenant tables, and those always carry explicit policies; a table with
# RLS on but no policy would silently block the restricted app role (DATABASE_URL).
# Turn RLS off again on such tables after every upgrade. Idempotent; tables with
# policies are never touched. Supabase's public API roles stay revoked (0007).
UNLOCK_TABLES_WITHOUT_POLICIES = """
DO $$
DECLARE t record;
BEGIN
  FOR t IN
    SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relrowsecurity
      AND NOT EXISTS (
        SELECT 1 FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = c.relname
      )
  LOOP
    EXECUTE format('ALTER TABLE public.%I DISABLE ROW LEVEL SECURITY', t.relname);
  END LOOP;
END $$;
"""


def unlock_tables_without_policies(connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    connection.execute(text(UNLOCK_TABLES_WITHOUT_POLICIES))


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
