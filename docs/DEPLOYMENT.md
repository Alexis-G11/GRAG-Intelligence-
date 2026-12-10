# Deploying GRAG

Target: **Vercel** (web) · **Render** (API, Celery worker, private Key Value/Redis) ·
**Supabase** (Auth, private Storage, PostgreSQL) · **Neo4j Aura** (graph + vectors) ·
Google Gemini (default) or any OpenAI-compatible LLM provider.

Everything in this repo is configuration. You only paste secrets into the provider
dashboards. Never commit `.env` files or keys.

## 1. Keys and where they go

| Key | Where to get it | Render API | Render worker | Vercel | Local `.env` |
| --- | --- | --- | --- | --- | --- |
| `SUPABASE_URL` | Supabase > Project Settings > API | yes | yes | as `VITE_SUPABASE_URL` | yes |
| `SUPABASE_ANON_KEY` | Supabase > API > anon / publishable key | yes | yes | as `VITE_SUPABASE_ANON_KEY` | yes |
| `SUPABASE_SERVICE_ROLE_KEY` | Supabase > API > service_role / secret key | yes | yes | **never** | yes |
| `DATABASE_URL` | Supabase > Connect > Session pooler, user `grag_app.<project-ref>` (step 3) | yes | yes | no | local Docker value |
| `MIGRATION_DATABASE_URL` | Supabase > Connect > Session pooler, user `postgres.<project-ref>` | yes | no | no | empty |
| `NEO4J_URI` | Aura console, `neo4j+s://xxxx.databases.neo4j.io` | yes | yes | no | `bolt://localhost:7687` |
| `NEO4J_PASSWORD` | Aura credentials file shown once at creation | yes | yes | no | your local password |
| `LLM_API_KEY` | Google AI Studio (aistudio.google.com/apikey) for Gemini, or your OpenAI-compatible provider | yes | yes | no | yes |
| `LLM_MODEL`, `EMBEDDING_MODEL` | provider model names, e.g. `gemini-3.6-flash` and `gemini-embedding-001` (Gemini embeddings are requested at `EMBEDDING_DIMENSIONS`, default 1536) | yes | yes | no | yes |
| `EMBEDDING_REQUESTS_PER_MINUTE`, `EMBEDDING_TOKENS_PER_MINUTE`, `EXTRACTION_REQUESTS_PER_MINUTE` | optional pacing so indexing stays under the Gemini free tier (defaults 80, 24000, 12; `0` = no limit). Raise them on a paid tier | optional | optional | no | optional |
| `PLATFORM_SUPER_ADMIN_EMAIL` | your own email (not secret) | yes | yes | no | yes |
| `WEB_ORIGIN` | the Vercel URL, e.g. `https://grag.vercel.app` (no trailing slash) | yes | yes | no | `http://localhost:5173` |
| `VITE_API_URL` | the Render API URL, e.g. `https://grag-api.onrender.com` | no | no | yes | `http://localhost:8000` |
| `REDIS_URL` | filled automatically by the blueprint | auto | auto | no | local Docker value |
| `JWT_SECRET` | generated automatically by the blueprint | auto | auto | no | any long random string |

Both URLs in `DATABASE_URL` and `MIGRATION_DATABASE_URL` must end with `?sslmode=require`.

## 2. Supabase Auth (same pattern as a standard Supabase app)

1. **Authentication > Sign In / Providers > Email:** enable email sign-up and **Confirm email**.
2. **Authentication > Emails > SMTP Settings:** turn on custom SMTP and enter your email
   provider's host, port, username, password and sender address. The built-in mailer only
   sends a few emails per hour, which caused the "email rate limit exceeded" error.
3. **Authentication > Rate Limits:** raise "emails sent per hour" once custom SMTP is on.
4. **Authentication > URL Configuration:** Site URL = your Vercel URL. Redirect URLs:
   your Vercel URL and `http://localhost:5173`.
5. Keep the default email templates (`{{ .ConfirmationURL }}`). The app handles the
   confirmation, password-reset and invitation links they produce, including expired links.

## 3. Supabase database

1. **Storage:** nothing to do; the API creates the private `grag-documents` bucket.
2. **SQL editor:** open `scripts/sql/create_app_role.sql`, replace the password placeholder
   with a long random value (`openssl rand -hex 32`), run it. Do not commit the edited copy.
3. Migrations run automatically on each Render deploy (`preDeployCommand`) as the owner
   (`MIGRATION_DATABASE_URL`). Migration `0007` removes Supabase Data API (`anon`,
   `authenticated`) access to the app tables, because only the backend may read them.
4. Take a backup before every deploy that includes a migration (Supabase > Database > Backups).

## 4. Neo4j Aura

Create an AuraDB instance (5.x), save the credentials file, use its `neo4j+s://` URI.
The API creates constraints and the vector index on first start.

## 5. Render

1. New > **Blueprint** > this repository. Render reads `render.yaml` and asks for each
   secret marked `sync: false`. Paste the values from the table above.
2. Change `region` in `render.yaml` first if your Supabase project is not in Europe (Frankfurt).
3. Deploys are manual (`autoDeploy: false`): press **Manual Deploy** after merging.
4. Check `https://<api>/api/v1/health` returns `{"status":"ok"}` and `/api/v1/ready` shows
   all five dependencies `ok`.

## 6. Vercel

1. Import the repository, set **Root Directory** to `apps/web` (framework Vite; `vercel.json`
   sets the build).
2. Environment variables: `VITE_API_URL`, `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`.
3. After the first deploy, put the final Vercel URL in Render `WEB_ORIGIN` and Supabase Site URL.

**Sessions across domains:** the refresh cookie is set by the API. On default
`*.vercel.app` and `*.onrender.com` domains some browsers block it as third-party, so users
sign in again when the 1-hour access token ends. For seamless sessions, use custom domains
under one domain, e.g. `app.example.com` (Vercel) and `api.example.com` (Render).

## 7. Production acceptance checks

Do not call the deployment production-ready until each passes and is recorded:
health and ready OK · sign-up email arrives and confirms · sign-in, sign-out, page reload ·
password reset email and new password · Platform Super Admin sees Platform Admin ·
create organisation, invite a member (invite email, member sets a password) ·
upload the test document, ingestion completes, graph shows entities · AI answer with
citations · a second organisation cannot see the first one's documents, search or graph ·
document deletion appears in Activity.
