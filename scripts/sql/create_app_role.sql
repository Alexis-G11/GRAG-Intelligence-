-- Run once in the Supabase SQL editor (or psql as the database owner) BEFORE the
-- first Render deploy. It creates the restricted role the API and worker use, so
-- PostgreSQL row-level security is enforced (no SUPERUSER, no BYPASSRLS).
--
-- 1. Replace CHANGE_ME_STRONG_PASSWORD with a long random password
--    (for example: openssl rand -hex 32). Do not commit the edited file.
-- 2. Run the whole script.
-- 3. Use this role in DATABASE_URL on Render; keep the owner (postgres) connection
--    only in MIGRATION_DATABASE_URL.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'grag_app') THEN
        CREATE ROLE grag_app LOGIN PASSWORD 'CHANGE_ME_STRONG_PASSWORD'
            NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO grag_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO grag_app;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO grag_app;

-- Tables created by later migrations (run as the owner) are granted automatically.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO grag_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO grag_app;

-- Check: both columns must be false.
SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'grag_app';
