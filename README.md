# GRAG Intelligence

A self-hosted document intelligence workbench powered by GraphRAG. The first release is for one organisation's private deployment, not a SaaS subscription platform.

## Product principles
- Private, organisation-controlled deployment.
- Individual and bulk document ingestion.
- Traditional keyword/semantic search and conversational multi-hop question answering.
- Answers grounded in source passages with citations and page/section provenance.
- Knowledge graph exploration for extracted entities and relationships.
- Administrator-managed users and permissions.
- No billing, subscriptions, or SaaS customer provisioning.

## Architecture
- Web: React + TypeScript + Vite.
- API: FastAPI + Pydantic.
- Application database: PostgreSQL (SQLAlchemy + Alembic).
- Graph and vector retrieval: Neo4j.
- Object storage: S3-compatible storage (MinIO locally).
- Background jobs: Redis + Celery.
- AI integrations: configurable provider adapters. No provider key is committed.

Supabase or MongoDB are not required by default. PostgreSQL is the system of record; Neo4j stores graph relationships and vector indexes. Add another database only for a clearly defined need.

## Local development
1. Copy `.env.example` to `.env` and replace development secrets.
2. Start infrastructure: `docker compose up -d`.
3. API: `cd apps/api && python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]" && uvicorn app.main:app --reload`.
4. Web app: `cd apps/web && npm install && npm run dev`.

API docs: `http://localhost:8000/docs`; web app: `http://localhost:5173`.

## Implementation status
The foundation is being delivered in stages. Health endpoints and the application shell are not completed ingestion, authentication, graph extraction, hybrid retrieval, or grounded answering. Those features require working persistence, tests, and provider configuration.

## Security
Never commit `.env`, credentials, real documents, or production data. Configure authentication, access controls, backups, encryption, retention, and audit logging before using real organisational documents.
