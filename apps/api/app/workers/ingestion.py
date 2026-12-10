import hashlib
import logging
import threading
from array import array
from collections import OrderedDict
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
from app.services.llm import (
    AIDailyQuotaExhausted,
    AIRateLimited,
    create_embeddings,
    describe_ai_error,
)
from app.services.storage import get_object_bytes, put_text_object
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

# A task that keeps hitting the free tier's limits is retried for up to a day
# (the daily quota resets once a day); other errors are retried 3 times.
RATE_LIMIT_MAX_RETRIES = 40
# Redis redelivers unacknowledged tasks after an hour, so never schedule further out.
MAX_RETRY_COUNTDOWN = 50 * 60
OTHER_ERROR_MAX_RETRIES = 3
EMBEDDING_SLICE = 100
_EMBEDDING_CACHE_MAX = 4000


class _EmbeddingCache:
    """Vectors already paid for, kept (as compact float32) across retries in this worker,
    so a retry after a rate limit continues where it stopped instead of starting over."""

    def __init__(self, max_items: int = _EMBEDDING_CACHE_MAX):
        self.max_items = max_items
        self._items: OrderedDict[str, array] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(text: str) -> str:
        identity = f"{settings.embedding_model}|{settings.embedding_dimensions}|{text}"
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def get(self, text: str) -> list[float] | None:
        with self._lock:
            found = self._items.get(self.key(text))
            if found is None:
                return None
            self._items.move_to_end(self.key(text))
            return found.tolist()

    def put(self, text: str, vector: list[float]) -> None:
        with self._lock:
            self._items[self.key(text)] = array("f", vector)
            self._items.move_to_end(self.key(text))
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)


embedding_cache = _EmbeddingCache()


def embed_chunks(texts: list[str]) -> list[list[float]]:
    """Embed every passage, reusing vectors from earlier attempts and saving progress
    after each slice so a rate-limit pause never throws finished work away."""
    vectors: list[list[float] | None] = [embedding_cache.get(text) for text in texts]
    missing = [index for index, vector in enumerate(vectors) if vector is None]
    if len(missing) < len(texts):
        logger.info("Embedding: reusing %s of %s passages from an earlier attempt", len(texts) - len(missing), len(texts))
    for start in range(0, len(missing), EMBEDDING_SLICE):
        indexes = missing[start : start + EMBEDDING_SLICE]
        fresh = create_embeddings([texts[index] for index in indexes])
        if len(fresh) != len(indexes):
            raise RuntimeError("Embedding provider returned an unexpected number of vectors")
        for index, vector in zip(indexes, fresh):
            embedding_cache.put(texts[index], vector)
            vectors[index] = vector
        logger.info("Embedding: %s of %s passages done", min(start + EMBEDDING_SLICE, len(missing)), len(missing))
    return [vector for vector in vectors if vector is not None]


def _extract_one(chunk: dict, stop: threading.Event | None = None) -> tuple[str, dict | None]:
    if stop is not None and stop.is_set():
        return chunk["id"], None
    try:
        return chunk["id"], extract_entities_and_relations(chunk["content"])
    except AIDailyQuotaExhausted as exc:
        # No point asking again today: skip the remaining passages quickly.
        if stop is not None and not stop.is_set():
            logger.warning("Entity extraction stopped for the rest of this document: %s", exc)
            stop.set()
        return chunk["id"], None
    except Exception as exc:  # noqa: BLE001
        # Passages are already searchable; a rate-limited or failed entity
        # extraction only means fewer graph links for this chunk.
        logger.warning("Entity extraction skipped for chunk %s: %s", chunk["id"], describe_ai_error(exc))
        return chunk["id"], None


def extract_all(chunks: list[dict]) -> list[tuple[str, dict]]:
    """Run entity extraction for several passages at once (EXTRACTION_CONCURRENCY),
    paced under EXTRACTION_REQUESTS_PER_MINUTE."""
    workers = max(1, min(int(settings.extraction_concurrency), 8, len(chunks) or 1))
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda chunk: _extract_one(chunk, stop), chunks))
    return [(chunk_id, extraction) for chunk_id, extraction in results if extraction is not None]


@celery_app.task(
    name="app.workers.ingestion.ingest_document",
    bind=True,
    max_retries=RATE_LIMIT_MAX_RETRIES,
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

        vectors = embed_chunks([chunk["content"] for chunk in chunks])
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
        rate_limited = isinstance(exc, AIRateLimited)
        limit = RATE_LIMIT_MAX_RETRIES if rate_limited else OTHER_ERROR_MAX_RETRIES
        will_retry = self.request.retries < limit
        countdown = min(int(exc.retry_in_seconds), MAX_RETRY_COUNTDOWN) if rate_limited else 60
        message = describe_ai_error(exc)
        if rate_limited and will_retry:
            message = f"{message} Next try in about {max(1, round(countdown / 60))} min."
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
                document.processing_error = message[:2000]
                document.status = "queued" if will_retry else "failed"
            if job:
                job.error_message = message[:2000]
                job.completed_at = None
                job.stage = "retrying" if will_retry else "failed"
            db.commit()
        if will_retry:
            raise self.retry(exc=exc, countdown=countdown)
        raise
