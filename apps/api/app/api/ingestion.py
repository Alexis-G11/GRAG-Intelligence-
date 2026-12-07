from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from app.api.deps import CurrentOrganisation, CurrentUser, DbSession, require_roles
from app.models import Document, IngestionJob, User
from app.workers.ingestion import ingest_document

router = APIRouter(prefix="/ingestion", tags=["ingestion"])


@router.post("/{document_id}/retry", status_code=202)
def retry_ingestion(
    document_id: UUID,
    db: DbSession,
    context: CurrentOrganisation,
    _user: Annotated[User, Depends(require_roles("administrator", "manager", "analyst"))],
):
    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.organisation_id == context.id,
        )
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    document.status = "queued"
    document.processing_error = None
    job = IngestionJob(
        organisation_id=context.id,
        document_id=document.id,
        stage="queued",
    )
    db.add(job)
    db.commit()
    try:
        task = ingest_document.delay(str(document.id), str(context.id))
        return {"document_id": str(document.id), "task_id": task.id, "status": "queued"}
    except Exception as exc:
        job.stage = "queued"
        job.error_message = "Worker queue unavailable; retry this job when the worker is online."
        db.commit()
        raise HTTPException(
            status_code=503, detail="Worker queue is unavailable; document remains queued."
        ) from exc


@router.get("/jobs")
def ingestion_jobs(
    db: DbSession,
    _user: CurrentUser,
    context: CurrentOrganisation,
    limit: int = 50,
):
    rows = db.scalars(
        select(IngestionJob)
        .where(IngestionJob.organisation_id == context.id)
        .order_by(IngestionJob.created_at.desc())
        .limit(min(max(limit, 1), 100))
    ).all()
    return [
        {
            "id": str(row.id),
            "document_id": str(row.document_id),
            "stage": row.stage,
            "attempts": row.attempts,
            "error_message": row.error_message,
            "created_at": row.created_at,
            "completed_at": row.completed_at,
        }
        for row in rows
    ]
