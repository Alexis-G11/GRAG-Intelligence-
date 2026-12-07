"""Remove Supabase Data API access to application tables.

Supabase exposes the public schema through its REST (PostgREST) API to the
`anon` and `authenticated` roles, using the browser-visible anon key. GRAG only
reads these tables through its own FastAPI backend, so those roles must not be
able to read or write them directly. On plain PostgreSQL (local Docker, CI) the
roles do not exist and this migration does nothing.

Revision ID: 0007_lock_down_supabase_api
Revises: 0006_audit_events
"""
import sqlalchemy as sa
from alembic import op

revision = "0007_lock_down_supabase_api"
down_revision = "0006_audit_events"
branch_labels = None
depends_on = None


_LOCK_DOWN = """
DO $$
DECLARE
    api_role text;
BEGIN
    FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
            EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', api_role);
            EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', api_role);
            EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM %I', api_role);
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I', api_role
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I', api_role
            );
        END IF;
    END LOOP;
END
$$;
"""


def upgrade() -> None:
    op.execute(sa.text(_LOCK_DOWN))


def downgrade() -> None:
    # Re-granting browser access to application tables would be unsafe; do nothing.
    pass
