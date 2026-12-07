# GRAG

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
2. Set `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_SERVICE_ROLE_KEY` for Auth and the private document bucket.
3. Start local PostgreSQL, Neo4j and Redis with `docker compose up -d postgres neo4j redis`.
4. Apply migrations explicitly after confirming a database backup exists: `docker compose run --rm api alembic upgrade head`.
5. Start the API and worker with `docker compose up -d --build`.
6. Start the web app from `apps/web` with `npm install && npm run dev`.

The API uses local PostgreSQL in Docker by default. For local testing against Supabase PostgreSQL instead, set `DATABASE_URL` to your Supabase PostgreSQL connection string and do not use the local PostgreSQL service as the API database.

## Scanned PDF OCR

PDF extraction prefers embedded text. When a page has no usable text layer, OCR runs automatically when `OCR_ENABLED=true` (the default). The API rasterizes only those pages and uses Tesseract at 180 DPI. To bound processing time, each page has a 20-second OCR timeout and no more than 50 pages per document are OCR-processed. Split larger scanned PDFs into smaller files. The Docker image installs the Tesseract executable; local API development also requires Tesseract to be installed. Set `OCR_ENABLED=false` to disable OCR.

## Document upload validation

The API accepts PDF, DOCX, XLSX, TXT, Markdown, HTML, and CSV files. It does not rely on the browser-provided MIME type alone: PDFs must contain a PDF header, Office files must be valid OOXML ZIP containers with the expected document/workbook parts, and text formats are checked for binary NUL bytes. The stored filename is reduced to a safe basename and the MIME type is set from the validated extension.

Each file is capped by `MAX_UPLOAD_BYTES` (30 MiB by default). DOCX/XLSX archives are also bounded to 5,000 entries and 150 MiB expanded size to reduce archive-bomb risk. The private Supabase Storage bucket's file-size limit should be kept at least as high as `MAX_UPLOAD_BYTES`.

## Hosted deployment

Step-by-step setup, including which key goes in which dashboard, is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Render services are defined in `render.yaml`; Vercel settings are in `apps/web/vercel.json`.

### Supabase
- Create a Supabase project and enable email/password authentication with email confirmation.
- Set the Supabase Auth Site URL and allowed redirect URLs to the exact deployed frontend origin (and the local Vite origin for development).
- Copy the PostgreSQL connection string and set it as `DATABASE_URL` on both Render services. Use the psycopg SQLAlchemy URL (the API normalizes standard `postgresql://` URLs) and require TLS with `sslmode=require`. Production also requires a TLS Redis URL (`rediss://`, or the provider's private `.internal` URL), a TLS Neo4j URI (`neo4j+s://` or `bolt+s://`), and HTTPS for the LLM endpoint.
- Set `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, and `SUPABASE_STORAGE_BUCKET` on both Render services. Configure `PLATFORM_SUPER_ADMIN_EMAIL` to the verified email reserved for the platform owner.
- Create a private Storage bucket named `grag-documents`, or allow the API startup routine to create it using the service-role key.
- Never expose the service-role key to the browser or a `VITE_` variable.

### Render
Create an API web service and a separate Celery worker from `apps/api`. Set `APP_ENV=production` on both services. Both require the same database, Neo4j, Redis, Supabase Auth/Storage, JWT and AI environment variables. Run `alembic upgrade head` as an explicit pre-deploy migration step only after taking and verifying a database backup. Do not hide migration execution inside the API start command. Start the API with `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Start the worker with the repository's Celery application command.

### Vercel
Set the project root to `apps/web`, build with `npm run build`, and publish `dist`. Set `VITE_API_URL` to the deployed Render API URL, `VITE_SUPABASE_URL` to the Supabase project URL, and `VITE_SUPABASE_ANON_KEY` to the Supabase publishable/anon key. Configure the production frontend origin in the API's `WEB_ORIGIN`. For reliable HttpOnly refresh cookies, use custom frontend/API domains under the same registrable domain (for example, `app.example.com` and `api.example.com`) or proxy `/api` through the frontend origin. Separate Vercel and Render default hostnames may be treated as third-party cookies and blocked by browsers. The service-role key must never be added to Vercel.


## Authentication and account access

- The sign-in screen includes a **Create Account** action directly below the sign-in button.
- New users register with their full name, email address, password, and password confirmation.
- Supabase Auth handles password storage, password verification and email confirmation. The application never stores a user's Supabase password.
- Supabase Auth is the primary identity provider for SaaS sign-in, signup, email verification and password handling. The API provisions a local profile only after validating the bearer token with Supabase. New verified users must create or join an organisation before accessing its data.
- Existing users should create/confirm a Supabase account using the same email address, then sign in. If a legacy account is detected, the frontend asks for the previous GRAG password and links the verified identities. Email matching alone never links accounts.
- Configure a custom SMTP provider in Supabase Auth for production verification and invitation emails. Set the Site URL and allowed redirect URLs to the frontend origin.
- `PLATFORM_SUPER_ADMIN_EMAIL` is the server-side allowlist for the initial platform owner. That person must sign up through Supabase Auth and verify the email address.
- Organisation administrators can invite members through Supabase Auth and manage membership roles and status. The Platform Super Admin is configured separately through `PLATFORM_SUPER_ADMIN_EMAIL`.

## Environment variables

See `.env.example`. Production secrets must be set in the hosting providers' secret/environment-variable dashboards, not committed to Git.

## Versioned releases and installation

- Create and push a version tag such as `v1.0.0` to publish a source archive and matching SHA-256 checksum through GitHub Releases.
- Verify an archive with `sha256sum -c grag-intelligence-v1.0.0.tar.gz.sha256` from the directory containing both release files.
- For a Docker Compose deployment, copy `.env.example` to `.env`, configure every required secret and service URL, then run `bash scripts/install.sh`. The script validates Compose configuration, creates a PostgreSQL dump, explicitly applies Alembic migrations, and only then starts the API and worker.
- Keep release archives and database backups outside the application container and maintain an independent off-site backup.

## Ingestion queue failures

An uploaded document is saved before its ingestion task is sent to Celery. If the broker is unavailable, the document remains in the `queued` state and the API records a visible processing error on the document and ingestion-job record. The Documents page and Activity page display that error. Once the worker queue is available again, an administrator, manager, or analyst can retry the document through `POST /api/v1/ingestion/{document_id}/retry`.

## Release checks

Before production, pause the Celery worker and drain or discard old queued ingestion tasks before applying the tenancy migration. Run the migration on a verified backup, then use **Reindex workspace** once per legacy organisation so existing Neo4j documents and chunks receive tenant labels. Validate Supabase signup/confirmation/login/invitation, test two organisations with deliberately overlapping document and entity names, verify PostgreSQL/Neo4j/storage isolation, test worker retries and deletion, inspect CI results, configure TLS/CORS/secrets, and perform restore drills. The tenancy migration must not be applied until the complete application batch and tests have been reviewed. A successful frontend build alone does not establish production readiness.

## Security

The API uses Secure HttpOnly refresh-token cookies, origin checks for refresh/logout, Redis-backed rate limits, per-organisation storage quotas, file-signature validation, and production startup checks for encrypted service connections. CI runs database/RLS integration tests, frontend builds, container builds, and dependency vulnerability audits.


Never commit `.env`, credentials, real documents, or production data. Keep Supabase service-role credentials exclusively on the backend. Use strong unique production secrets, TLS, backups, monitoring, and an access-control review before launch.
