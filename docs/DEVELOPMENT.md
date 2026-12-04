# Local development guide

## Requirements
- Python 3.11 or newer
- Node.js 20 or newer
- Docker Desktop
- Git

## Environment
Copy `.env.example` to `.env`. Change every development password before exposing any service outside your computer. Do not commit `.env`.

## Start infrastructure
From the repository root run `docker compose up -d`. This starts PostgreSQL, Neo4j, Redis, and MinIO. The compose file is for local development, not a production deployment configuration.

## API
```bash
cd apps/api
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
```

API docs: http://localhost:8000/docs

## Web application
In a second terminal:
```bash
cd apps/web
cp .env.example .env
npm install
npm run dev
```

Web app: http://localhost:5173

## Current limits
The first milestone contains the application shell, API health endpoints, initial relational schema, and document/collection API scaffolding. Authentication, role enforcement, background parsing, OCR, embedding generation, graph extraction, retrieval, and answer generation are not yet implemented. Do not upload confidential material until authentication, access control, and deployment security are complete.
