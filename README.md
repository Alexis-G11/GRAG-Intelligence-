# GRAG Intelligence

A private document-intelligence platform powered by graph-enhanced retrieval. It is intended for a single organisation's controlled deployment, not a multi-tenant SaaS subscription product.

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
4. The API runs Alembic migrations before starting.
5. Start the web app from `apps/web` with `npm install && npm run dev`.

The API uses local PostgreSQL in Docker by default. For local testing against Supabase PostgreSQL instead, set `DATABASE_URL` to your Supabase PostgreSQL connection string and do not use the local PostgreSQL service as the API database.

## Scanned PDF OCR

PDF extraction prefers embedded text. When a page has no usable text layer, OCR runs automatically when `OCR_ENABLED=true` (the default). The API rasterizes only those pages and uses Tesseract at 180 DPI. To bound processing time, each page has a 20-second OCR timeout and no more than 50 pages per document are OCR-processed. Split larger scanned PDFs into smaller files. The Docker image installs the Tesseract executable; local API development also requires Tesseract to be installed. Set `OCR_ENABLED=false` to disable OCR.

## Document upload validation

The API accepts PDF, DOCX, XLSX, TXT, Markdown, HTML, and CSV files. It does not rely on the browser-provided MIME type alone: PDFs must contain a PDF header, Office files must be valid OOXML ZIP containers with the expected document/workbook parts, and text formats are checked for binary NUL bytes. The stored filename is reduced to a safe basename and the MIME type is set from the validated extension.

Each file is capped by `MAX_UPLOAD_BYTES` (30 MiB by default). DOCX/XLSX archives are also bounded to 5,000 entries and 150 MiB expanded size to reduce archive-bomb risk. The private Supabase Storage bucket's file-size limit should be kept at least as high as `MAX_UPLOAD_BYTES`; the default bucket created by the API is 30 MB.

## Hosted deployment

### Supabase
- Create a Supabase project.
- Copy the PostgreSQL connection string and set it as `DATABASE_URL` on both Render services.
- Set `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `SUPABASE_STORAGE_BUCKET` on both Render services.
- Create a private Storage bucket named `grag-documents`, or allow the API startup routine to create it using the service-role key.
- Never expose the service-role key to the browser or a `VITE_` variable.

### Render
Create an API web service and a separate Celery worker from `apps/api`. Both require the same database, Neo4j, Redis, Supabase Storage, JWT and AI environment variables. Run `alembic upgrade head` as the API's pre-deploy or startup migration step. Start the API with `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Start the worker with the repository's Celery application command.

### Vercel
Set the project root to `apps/web`, build with `npm run build`, and publish `dist`. Set the frontend API base URL to the deployed Render API URL and configure the production frontend origin in the API's `WEB_ORIGIN`.


## Authentication and account access

- The sign-in screen includes a **Create Account** action directly below the sign-in button.
- New users register with their full name, email address, password, and password confirmation.
- Passwords must be at least 12 characters and include uppercase, lowercase, a number, and a special character. Passwords are hashed with Argon2; plaintext passwords are never stored.
- New accounts receive a one-time email verification link that expires after 24 hours.
- This is a private, single-organisation deployment. Verified self-registered accounts remain pending until an administrator activates them, and receive the least-privileged `viewer` role by default.
- Create the first administrator with `docker compose run --rm api grag-admin create-admin --email admin@example.com --name "System Administrator"`. The CLI prompts for a strong password.
- Configure SMTP on the API service before enabling registration: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, and `SMTP_USE_TLS`. Set `WEB_ORIGIN` to the public frontend URL so verification links return to the correct application.
- Administrators can review verified accounts under **Users & Access** and activate approved users.

## Environment variables

See `.env.example`. Production secrets must be set in the hosting providers' secret/environment-variable dashboards, not committed to Git.

## Release checks

Before using real company documents, verify database migrations, login and role permissions, private object upload/download/delete, OCR and document extraction, background job retries, graph indexing, vector and keyword retrieval, answer citations, tenant/data access boundaries, backups, and production CORS. A successful frontend build alone does not establish production readiness.

## Security

Never commit `.env`, credentials, real documents, or production data. Keep Supabase service-role credentials exclusively on the backend. Use strong unique production secrets, TLS, backups, monitoring, and an access-control review before launch.
