# Security baseline

## Before production use
- Set a unique high-entropy JWT_SECRET and strong PostgreSQL, Neo4j, and object-storage passwords.
- Keep the API behind HTTPS and a reverse proxy; do not expose PostgreSQL, Neo4j Bolt, Redis, or MinIO administration publicly.
- Restrict CORS to the exact web origin.
- Back up PostgreSQL, Neo4j, and document object storage, and test restores.
- Configure rate limiting at the reverse proxy for login and upload endpoints.
- Keep provider API keys only in server-side environment variables or a secret manager.
- Review retention and deletion behavior before storing confidential records.
- Use antivirus/malware scanning and content-disarm policies for untrusted uploads before broad organisational use.
- Run dependency and container vulnerability scans on every release.

## Current security limitations
Refresh tokens are stored hashed in PostgreSQL, and passwords use Argon2id. Access tokens are short-lived JWTs. The current API returns refresh tokens in the JSON response; production browser deployment should move refresh tokens into Secure, HttpOnly, SameSite cookies and add CSRF protection. Login throttling, password reset, MFA, audit logging, and a formal secrets rotation workflow remain release blockers.

This project is an internal development build. Do not use it with sensitive production documents until these controls and a security review are complete.
