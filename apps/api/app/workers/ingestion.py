import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete

from app.core.config import settings
from app.db.session import SessionLocal, set_current_organisation
from app.models import Document, DocumentChunk, IngestionJob
from app.services.extractors import chunk_pages, extract_document
from app.services.graph import (
    ensure_graph_schema,
    upsert_document_chunks,
    upsert_extracted_knowledge,
)
from app.services.knowledge_extraction import extract_entities_and_relations
from app.services.llm import create_embeddings, describe_ai_error
from app.services.storage import get_object_bytes, put_text_object
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _extract_one(chunk: dict) -> tuple[str, dict | None]:
    try:
        return chunk["id"], extract_entities_and_relations(chunk["content"])
    except Exception as exc:  # noqa: BLE001
        # Passages are already searchable; a rate-limited or failed entity
        # extraction only means fewer graph links for this chunk.
        logger.warning("Entity extraction skipped for chunk %s: %s", chunk["id"], describe_ai_error(exc))
        return chunk["id"], None


def extract_all(chunks: list[dict]) -> list[tuple[str, dict]]:
    """Run entity extraction for several passages at once (EXTRACTION_CONCURRENCY)."""
    workers = max(1, min(int(settings.extraction_concurrency), 8, len(chunks) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_extract_one, chunks))
    return [(chunk_id, extraction) for chunk_id, extraction in results if extraction is not None]


@celery_app.task(
    name="app.workers.ingestion.ingest_document",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
)
def ingest_document(self, document_id: str, organisation_id: str) -> dict:
    tenant_id = UUID(organisation_id)
    with SessionLocal() as db:
        set_current_organisation(db, tenant_id)
        document = db.query(Document).filter(
            Document.id == document_id,
            Document.organisation_id == tenant_id,
        ).first()
        if document is None:
            return {"status": "missing", "document_id": document_id}
        job = (
            db.query(IngestionJob)
            .filter(
                IngestionJob.document_id == document.id,
                IngestionJob.organisation_id == tenant_id,
            )
            .order_by(IngestionJob.created_at.desc())
            .first()
        )
        if job is None:
            job = IngestionJob(
                organisation_id=document.organisation_id,
                document_id=document.id,
                stage="queued",
            )
            db.add(job)
            db.flush()
        job.stage = "extracting"
        job.attempts += 1
        job.started_at = datetime.now(UTC)
        document.status = "processing"
        document.processing_error = None
        db.commit()
        filename, content_type = document.filename, document.content_type
        storage_key, checksum = document.storage_key, document.checksum_sha256

    try:
        raw = get_object_bytes(storage_key)
        pages = extract_document(filename, content_type, raw)
        chunks = chunk_pages(pages)
        if not chunks:
            raise ValueError(
                "No readable text was found. If this is a scanned PDF, check OCR support and Tesseract installation."
            )
        extracted = "\n\n".join(page["content"] for page in pages if page["content"])
        text_key = f"organisations/{organisation_id}/extracted/{document_id}.txt"
        put_text_object(text_key, extracted)

        vectors = []
        for start in range(0, len(chunks), 64):
            vectors.extend(
                create_embeddings([chunk["content"] for chunk in chunks[start : start + 64]])
            )
        if len(vectors) != len(chunks):
            raise RuntimeError("Embedding provider returned an unexpected number of vectors")

        ensure_graph_schema()
        with SessionLocal() as db:
            set_current_organisation(db, tenant_id)
            db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
            graph_chunks = []
            for chunk, vector in zip(chunks, vectors):
                row = DocumentChunk(
                    document_id=document_id,
                    ordinal=chunk["ordinal"],
                    page_number=chunk["page_number"],
                    section=chunk["section"],
                    content=chunk["content"],
                    token_count=chunk["token_count"],
                )
                db.add(row)
                db.flush()
                graph_chunks.append(
                    {
                        "id": str(row.id),
                        "ordinal": row.ordinal,
                        "page_number": row.page_number,
                        "content": row.content,
                        "embedding": vector,
                    }
                )
            db.commit()

        # Remove the old graph document and its old chunks before writing a fresh version.
        from app.services.graph import delete_document_graph

        delete_document_graph(organisation_id, document_id)
        upsert_document_chunks(
            organisation_id,
            {"id": document_id, "filename": filename, "checksum": checksum},
            graph_chunks,
        )
        for chunk_id, extraction in extract_all(graph_chunks):
            upsert_extracted_knowledge(organisation_id, document_id, chunk_id, extraction)

        with SessionLocal() as db:
            set_current_organisation(db, tenant_id)
            document = db.query(Document).filter(
                Document.id == document_id,
                Document.organisation_id == tenant_id,
            ).first()
            job = (
                db.query(IngestionJob)
                .filter(
                    IngestionJob.document_id == document_id,
                    IngestionJob.organisation_id == tenant_id,
                )
                .order_by(IngestionJob.created_at.desc())
                .first()
            )
            if document:
                document.extracted_text_key = text_key
                document.status = "indexed"
                document.processing_error = None
            if job:
                job.stage = "completed"
                job.completed_at = datetime.now(UTC)
                job.error_message = None
            db.commit()
        return {"status": "indexed", "document_id": document_id, "chunks": len(chunks)}
    except Exception as exc:
        with SessionLocal() as db:
            set_current_organisation(db, tenant_id)
            document = db.query(Document).filter(
                Document.id == document_id,
                Document.organisation_id == tenant_id,
            ).first()
            job = (
                db.query(IngestionJob)
                .filter(
                    IngestionJob.document_id == document_id,
                    IngestionJob.organisation_id == tenant_id,
                )
                .order_by(IngestionJob.created_at.desc())
                .first()
            )
            if document:
                document.status = "failed"
                document.processing_error = describe_ai_error(exc)[:2000]
            if job:
                job.error_message = describe_ai_error(exc)[:2000]
                job.completed_at = None
                job.stage = "retrying" if self.request.retries < self.max_retries else "failed"
            if document:
                document.status = "queued" if self.request.retries < self.max_retries else "failed"
            db.commit()
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        raise
