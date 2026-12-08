import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal, set_current_organisation
from app.models import Document, IngestionJob, Organisation

logger = logging.getLogger(__name__)

QUEUE_UNAVAILABLE_MESSAGE = (
    "Worker queue is unavailable. The document is stored and remains queued; "
    "it will be processed automatically when the worker is available."
)
# Older builds stored this wording; documents carrying it are re-queued too.
LEGACY_QUEUE_UNAVAILABLE_MESSAGE = (
    "Worker queue is unavailable. The document is stored and remains queued; "
    "retry ingestion when the worker is available."
)


def publish_ingestion(document_id, organisation_id) -> str:
    """Publish one ingestion task to the configured broker. Raises if unreachable."""
    from app.workers.ingestion import ingest_document

    task = ingest_document.apply_async(
        args=[str(document_id), str(organisation_id)], retry=False
    )
    return task.id


def enqueue_document_ingestion(
    db: Session,
    document: Document,
    organisation_id,
) -> str | None:
    """Persist a tenant-scoped queued job before publishing it to Celery."""
    job = db.scalar(
        select(IngestionJob)
        .where(
            IngestionJob.document_id == document.id,
            IngestionJob.organisation_id == organisation_id,
        )
        .order_by(IngestionJob.created_at.desc())
    )
    if job is None:
        job = IngestionJob(
            organisation_id=organisation_id,
            document_id=document.id,
            stage="queued",
        )
        db.add(job)

    document.status = "queued"
    document.processing_error = None
    job.stage = "queued"
    job.error_message = None
    db.commit()

    try:
        return publish_ingestion(document.id, organisation_id)
    except Exception:
        logger.exception("Could not publish ingestion for document %s", document.id)
        document.status = "queued"
        document.processing_error = QUEUE_UNAVAILABLE_MESSAGE
        job.stage = "queued"
        job.error_message = QUEUE_UNAVAILABLE_MESSAGE
        db.commit()
        return None


def requeue_stuck_documents() -> int:
    """Publish documents that were saved while the queue was unreachable."""
    with SessionLocal() as db:
        organisation_ids = list(db.scalars(select(Organisation.id)).all())
    count = 0
    for organisation_id in organisation_ids:
        with SessionLocal() as db:
            set_current_organisation(db, organisation_id)
            waiting = db.scalars(
                select(Document).where(
                    Document.organisation_id == organisation_id,
                    Document.status == "queued",
                    Document.processing_error.in_(
                        [QUEUE_UNAVAILABLE_MESSAGE, LEGACY_QUEUE_UNAVAILABLE_MESSAGE]
                    ),
                )
            ).all()
            for document in waiting:
                if enqueue_document_ingestion(db, document, organisation_id) is not None:
                    count += 1
    return count
