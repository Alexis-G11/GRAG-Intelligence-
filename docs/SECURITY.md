# Security baseline

## Implemented controls

- Supabase Auth access tokens are validated against the Supabase Auth user endpoint. A local user profile is provisioned only after the identity and verified email are confirmed.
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
- **Browser token storage:** access and refresh tokens currently live in browser session storage. A hardened production deployment should move refresh tokens to Secure, HttpOnly, SameSite cookies with CSRF protection.
- **MFA:** enforce MFA for Platform Super Admin accounts and consider requiring it for organisation administrators.
- **Abuse protection:** add rate limiting for signup, login, invitations, password recovery and uploads, plus bot protection where appropriate.
- **Audit trail coverage:** the initial audit trail is in place, but sign-in failures, password recovery, exports, storage access, API key changes and all administrative read actions are not yet captured.
- **Account recovery:** configure and test password reset, account recovery, email-change verification and invitation expiry/revocation.
- **Upload safety:** add malware scanning, file signature validation, content-disarm policies and quotas before accepting confidential customer data at scale.
- **Operational resilience:** back up and test restores for PostgreSQL, Neo4j and Supabase Storage. Add centralized logs, alerting, error tracking, retention policies, secrets rotation and dependency/container scanning.
- **Migration validation:** the organisation migration is intentionally forward-only. Test it against a copy of the production database and verify the backup restore before applying it to production.

## Deployment rules

- Keep `.env`, Supabase service-role credentials, database passwords, AI provider keys and JWT secrets out of Git and browser builds.
- Never place the Supabase service-role key in a `VITE_*` variable.
- Expose the API only over HTTPS behind a reverse proxy or managed ingress. Do not expose PostgreSQL, Neo4j Bolt, Redis or storage administration publicly.
- Restrict CORS to the exact production frontend origin.
- Do not merge the multi-tenancy branch into `main` or apply its migration until the complete validation checklist has passed.
