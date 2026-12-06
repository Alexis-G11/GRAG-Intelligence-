# GRAG Intelligence

A multi-tenant document-intelligence platform powered by graph-enhanced retrieval. Each organisation has an isolated workspace, membership roles, private document storage and organisation-scoped AI retrieval.

## Architecture

- **Web:** React + TypeScript + Vite, deployed to Vercel.
- **API:** FastAPI, deployed to Render.
- **Background processing:** Celery worker on Render, with Redis as the broker.
- **Relational database:** PostgreSQL. Use local PostgreSQL for development or Supabase PostgreSQL for hosted deployment. SQLAlchemy and Alembic manage the schema.
- **Knowledge graph and vector index:** Neo4j, preferably a managed Neo4j Aura database in production.
- **Document storage:** private Supabase Storage bucket, accessed only by the backend using the Supabase service-role key.
- **AI:** configurable LLM and embedding provider.

Supabase Storage is used for original uploads and extracted text artifacts. Supabase PostgreSQL stores application records. These are separate Supabase services and require their respective connection settings.

## Local development

1. Copy `.env.example` to `.env`.
2. Set `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` for the private document bucket.
3. Start local PostgreSQL, Neo4j and Redis with `docker compose up --build`.
4. Apply migrations explicitly after confirming a database backup exists: `docker compose run --rm api alembic upgrade head`.
5. Start the API and worker with `docker compose up -d --build`.
6. Start the web app from `apps/web` with `npm install && npm run dev`.

The API uses local PostgreSQL in Docker by default. For local testing against Supabase PostgreSQL instead, set `DATABASE_URL` to your Supabase PostgreSQL connection string and do not use the local PostgreSQL service as the API database.

## Hosted deployment

### Supabase
- Create a Supabase project and enable email/password authentication with email confirmation.
- Set the Supabase Auth Site URL and allowed redirect URLs to the exact deployed frontend origin (and the local Vite origin for development).
- Copy the PostgreSQL connection string and set it as `DATABASE_URL` on both Render services.
- Set `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, and `SUPABASE_STORAGE_BUCKET` on both Render services. Configure `PLATFORM_SUPER_ADMIN_EMAIL` to the verified email reserved for the platform owner.
- Create a private Storage bucket named `grag-documents`, or allow the API startup routine to create it using the service-role key.
- Never expose the service-role key to the browser or a `VITE_` variable.

### Render
Create an API web service and a separate Celery worker from `apps/api`. Both require the same database, Neo4j, Redis, Supabase Storage, JWT and AI environment variables. Run `alembic upgrade head` as an explicit pre-deploy migration step only after taking and verifying a database backup. Do not hide migration execution inside the API start command. Start the API with `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Start the worker with the repository's Celery application command.

### Vercel
Set the project root to `apps/web`, build with `npm run build`, and publish `dist`. Set `VITE_API_URL` to the deployed Render API URL, `VITE_SUPABASE_URL` to the Supabase project URL, and `VITE_SUPABASE_ANON_KEY` to the Supabase publishable/anon key. Configure the production frontend origin in the API's `WEB_ORIGIN`. The service-role key must never be added to Vercel.


## Authentication and account access

- The sign-in screen includes a **Create Account** action directly below the sign-in button.
- New users register with their full name, email address, password, and password confirmation.
- Passwords must be at least 12 characters and include uppercase, lowercase, a number, and a special character. Passwords are hashed with Argon2; plaintext passwords are never stored.
- New accounts receive a one-time email verification link that expires after 24 hours.
- Supabase Auth is the primary identity provider for SaaS sign-in, signup, email verification and password handling. The API provisions a local profile only after validating the bearer token with Supabase. New verified users must create or join an organisation before accessing its data. Existing custom-auth endpoints remain temporarily available for legacy installations during migration.
- Create the first administrator with `docker compose run --rm api grag-admin create-admin --email admin@example.com --name "System Administrator"`. The CLI prompts for a strong password.
- Configure SMTP on the API service before enabling registration: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, and `SMTP_USE_TLS`. Set `WEB_ORIGIN` to the public frontend URL so verification links return to the correct application.
- Organisation administrators can invite members through Supabase Auth and manage membership roles and status. The Platform Super Admin is configured separately through `PLATFORM_SUPER_ADMIN_EMAIL`.

## Environment variables

See `.env.example`. Production secrets must be set in the hosting providers' secret/environment-variable dashboards, not committed to Git.

## Versioned releases and installation

- Create and push a version tag such as `v1.0.0` to publish a source archive and matching SHA-256 checksum through GitHub Releases.
- Verify an archive with `sha256sum -c grag-intelligence-v1.0.0.tar.gz.sha256` from the directory containing both release files.
- For a Docker Compose deployment, copy `.env.example` to `.env`, configure every required secret and service URL, then run `bash scripts/install.sh`. The script validates Compose configuration and creates a PostgreSQL dump before starting the API, which applies pending Alembic migrations.
- Keep release archives and database backups outside the application container and maintain an independent off-site backup.

## Release checks

Before production, run the migration on a verified backup, validate Supabase signup/confirmation/login/invitation, test two organisations with deliberately overlapping document and entity names, verify PostgreSQL/Neo4j/storage isolation, test worker retries and deletion, inspect CI results, configure TLS/CORS/secrets, and perform restore drills. The tenancy migration must not be applied until the complete application batch and tests have been reviewed. A successful frontend build alone does not establish production readiness.

## Security

Never commit `.env`, credentials, real documents, or production data. Keep Supabase service-role credentials exclusively on the backend. Use strong unique production secrets, TLS, backups, monitoring, and an access-control review before launch.
