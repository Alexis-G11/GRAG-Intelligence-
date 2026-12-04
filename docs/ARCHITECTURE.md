# Architecture

## Deployment model
The first release is a self-hosted application for one organisation per deployment. It is not SaaS. No subscription plans, billing, customer tenant provisioning, or payment workflows.

## Responsibilities
- PostgreSQL: users, roles, document metadata, collections, ingestion jobs, audit events, settings, and provenance.
- Object storage: original files and derived artifacts.
- Neo4j: extracted entities, typed relationships, document/chunk links, and vector indexes.
- Redis: task queue and short-lived coordination.
- API: authentication, authorization, document lifecycle, search, graph access, assistant orchestration, audit trail.
- Workers: parsing, OCR adapters, chunking, embeddings, extraction, graph writes, re-indexing.

## Database choices
PostgreSQL is the application system of record. Supabase is optional only if selected as the PostgreSQL host. MongoDB is not required and would duplicate responsibilities without a clear use case. Neo4j handles graph and vector retrieval. Avoid duplicate authoritative records.

## Evidence and retrieval
Every extracted fact and relationship must retain document, document version, chunk, and page/section provenance. Preserve conflicting facts with source attribution. The planned retrieval pipeline combines lexical search, vector similarity, graph traversal, and reranking. Generated answers must cite evidence and abstain when the corpus cannot support a claim.

## Security
One organisation owns each deployment. API permissions, not UI visibility, enforce access. Files are private by default. Secrets stay in deployment configuration and never in frontend code.
