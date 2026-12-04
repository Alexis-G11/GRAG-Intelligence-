# Delivery roadmap

1. Foundation: local services, API/web shells, configuration, health checks, CI.
2. Identity and access: login, sessions, password reset, admin bootstrap, roles, permissions, audit events.
3. Documents: individual/bulk upload, validation, object storage, collections, versions, processing states, retention.
4. Ingestion: PDF, DOCX, TXT, HTML and CSV extraction; OCR adapter; normalisation; chunking; retries.
5. Knowledge extraction: entity/relation schemas, model adapters, entity resolution, confidence, provenance.
6. Graph and embeddings: Neo4j writes, vector index lifecycle, re-indexing, integrity checks.
7. Search: lexical + vector + graph retrieval, filters, snippets, facets, reranking, citations.
8. GraphRAG assistant: multi-hop planning, evidence gathering, answer synthesis, citations, history, abstention.
9. Visual exploration: graph explorer, document-to-entity navigation, evidence panels, collection analytics.
10. Production readiness: evaluation, security review, backups/restore, monitoring, deployment, performance.

A screen is not a completed feature. Each milestone requires working API behavior, persistence, tests, and configuration documentation.
