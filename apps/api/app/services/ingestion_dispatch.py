from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, IngestionJob
from app.workers.ingestion import ingest_document

QUEUE_UNAVAILABLE_MESSAGE = (
    "Worker queue is unavailable. The document is stored and remains queued; "
    "retry ingestion when the worker is available."
)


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
        task = ingest_document.delay(str(document.id), str(organisation_id))
    except Exception:
        document.status = "queued"
        document.processing_error = QUEUE_UNAVAILABLE_MESSAGE
        job.stage = "queued"
        job.error_message = QUEUE_UNAVAILABLE_MESSAGE
        db.commit()
        return None

    return getattr(task, "id", None)
