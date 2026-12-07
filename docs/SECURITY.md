# Security baseline

## Implemented controls

- Supabase Auth access tokens are validated against the Supabase Auth user endpoint. The sign-in screen supports password-reset requests and a recovery-token-protected password update flow.
- Legacy API sign-in/account-linking, organisation invitations and document uploads use shared Redis-backed rate limits. In production, rate-limit storage failures fail closed rather than silently disabling protection. A local user profile is provisioned only after the identity and verified email are confirmed.
- Existing accounts are linked only through a signed-in legacy session plus a verified Supabase identity with the same email address. Email-string matching alone is never used for automatic linking.
- Production disables legacy JWT authentication. The legacy account-linking endpoint remains available for controlled migration.
- Organisation membership is checked on every organisation-scoped API request. The selected workspace is supplied with `X-Organisation-ID`.
- Collection, document, ingestion-job, retrieval, graph, member-management and storage operations are scoped to the active organisation.
- Neo4j document/chunk properties and entity keys include organisation scope. Graph expansion requires tenant-matched nodes and relationships.
- Organisation administrators manage only their own memberships. Platform Super Admin endpoints use a separate server-configured email allowlist role.
- Supabase document storage must be private; API startup fails if the configured bucket is public.
- Production startup requires Supabase Auth, private storage credentials, a platform administrator email, a strong JWT secret for migration tooling, and an HTTPS frontend origin.
- API and worker containers run as an unprivileged Linux user.
- Organisation-scoped audit events record workspace creation, invitations, membership role/status changes, document uploads/deletions, reindex actions and platform workspace suspension/reactivation. Audit records have their own PostgreSQL RLS policy.
- Versioned source releases include SHA-256 checksums. The Docker installation script takes a PostgreSQL backup before starting migration-capable containers.

## Required production controls and remaining limitations

- **Database-level tenant enforcement:** PostgreSQL Row Level Security is enabled and forced on collections, documents, ingestion jobs and document chunks. The API sets a transaction-local organisation context after verifying membership. Production startup rejects PostgreSQL superuser or BYPASSRLS roles. Use a dedicated non-superuser application/migration role and test policies against the exact hosted database provider.
- **Neo4j vector search scale:** vector candidates are retrieved from a shared index and filtered by organisation before returning results. This prevents cross-tenant results from being returned, but a very large tenant population may reduce recall. Evaluate a filterable vector index or tenant-aware index strategy at scale.
- **Browser token storage:** Supabase refresh tokens are now stored in Secure, HttpOnly, SameSite=None cookies on the API origin, with origin and custom-header checks on refresh/logout. Short-lived access tokens remain in session storage. Production browser testing must confirm cookies work across the deployed frontend/API origins; use custom domains under the same registrable domain or a same-origin API proxy to avoid third-party-cookie blocking.
- **MFA:** enforce MFA for Platform Super Admin accounts and consider requiring it for organisation administrators.
- **Abuse protection:** API-side Redis rate limits now cover legacy login/account linking, organisation invitations and uploads. Production startup validates Redis availability and the API/worker fail closed if required controls cannot be initialized. Supabase Auth must retain its own signup, login and password-recovery limits; add edge-level bot protection/WAF rules and monitor rate-limit events before public launch.
- **Audit trail coverage:** the initial audit trail is in place, but sign-in failures, password recovery, exports, storage access, API key changes and all administrative read actions are not yet captured.
- **Account recovery:** the frontend password-reset flow is implemented against Supabase Auth, but it still requires real email-delivery testing. Email-change verification and invitation expiry/revocation remain to be implemented or configured.
- **Upload safety:** uploads now validate file extensions, MIME consistency, PDF signatures, Office ZIP contents, UTF-8 text and expanded Office archive limits. A configurable per-organisation storage quota is enforced with a database row lock to prevent concurrent uploads from exceeding it. Malware scanning, content-disarm policies, per-organisation storage quotas and quarantine/review remain required before accepting confidential customer data at scale.
- **Operational resilience:** back up and test restores for PostgreSQL, Neo4j and Supabase Storage. Add centralized logs, alerting, error tracking, retention policies, secrets rotation and dependency/container scanning.
- **Migration validation:** the organisation migration is intentionally forward-only. Test it against a copy of the production database and verify the backup restore before applying it to production.

## Deployment rules

- Keep `.env`, Supabase service-role credentials, database passwords, AI provider keys and JWT secrets out of Git and browser builds.
- Never place the Supabase service-role key in a `VITE_*` variable.
- Expose the API only over HTTPS behind a reverse proxy or managed ingress. Do not expose PostgreSQL, Neo4j Bolt, Redis or storage administration publicly.
- Restrict CORS to the exact production frontend origin.
- Do not merge the multi-tenancy branch into `main` or apply its migration until the complete validation checklist has passed.
