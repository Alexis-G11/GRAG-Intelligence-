import logging
import io
import zipfile
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import CurrentOrganisation, CurrentUser, DbSession, require_roles
from app.core.config import settings
from app.core.rate_limit import enforce_rate_limit
from app.models import Document, IngestionJob, Organisation, User
from sqlalchemy import func, select
from app.services.audit import record_audit_event
from app.services.documents import (
    create_document,
    delete_document_record,
    get_document,
    list_documents,
)
from app.services.graph import delete_document_graph
from app.services.storage import delete_object, store_upload
from app.workers.ingestion import ingest_document

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/documents", tags=["documents"])

ALLOWED_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "text/plain",
    "text/markdown",
    "text/html",
    "text/csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

MAX_FILE_SIZE = 30 * 1024 * 1024


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    status: str
    collection_id: UUID | None
    created_at: datetime


class BulkUploadItem(BaseModel):
    filename: str
    document: DocumentOut | None = None
    error: str | None = None


def _validate_upload(file: UploadFile, content: bytes) -> str:
    filename = file.filename or "document"
    content_type = (file.content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    expected_types = {
        "pdf": {"application/pdf"},
        "docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
        "txt": {"text/plain"},
        "md": {"text/markdown", "text/plain"},
        "html": {"text/html"},
        "htm": {"text/html"},
        "csv": {"text/csv", "application/csv", "text/plain"},
        "xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
    }
    if suffix not in expected_types:
        raise HTTPException(status_code=415, detail=f"Unsupported file extension: {filename}")
    if not content:
        raise HTTPException(status_code=400, detail=f"Empty file: {filename}")
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail=f"File exceeds 30 MB: {filename}")
    if content_type not in expected_types[suffix] and content_type != "application/octet-stream":
        raise HTTPException(status_code=415, detail=f"File type does not match its extension: {filename}")

    # Do not trust the browser-supplied MIME type. Verify container formats and
    # ensure text uploads are actually decodable text before storing them.
    if suffix == "pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail=f"Invalid PDF file: {filename}")
    if suffix in {"docx", "xlsx"}:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                required_member = "word/document.xml" if suffix == "docx" else "xl/workbook.xml"
                members = archive.infolist()
                if required_member not in archive.namelist():
                    raise ValueError("Missing expected Office document part")
                if len(members) > 10_000 or sum(item.file_size for item in members) > 150 * 1024 * 1024:
                    raise ValueError("Office document expands beyond safe processing limits")
                if archive.testzip() is not None:
                    raise ValueError("Corrupt Office document archive")
        except (zipfile.BadZipFile, ValueError, OSError):
            raise HTTPException(status_code=415, detail=f"Invalid Office document: {filename}")
    if suffix in {"txt", "md", "html", "htm", "csv"}:
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HTTPException(status_code=415, detail=f"File must contain valid UTF-8 text: {filename}")
        if b"\x00" in content:
            raise HTTPException(status_code=415, detail=f"Binary content is not allowed: {filename}")
    return content_type


def _save_one(
    db: Session,
    file: UploadFile,
    content: bytes,
    collection_id: UUID | None,
    user: User,
    organisation_id: UUID,
):
    content_type = _validate_upload(file, content)
    # Serialize quota checks per organisation so simultaneous uploads cannot overrun it.
    db.scalar(select(Organisation.id).where(Organisation.id == organisation_id).with_for_update())
    used_bytes = db.scalar(
        select(func.coalesce(func.sum(Document.size_bytes), 0)).where(
            Document.organisation_id == organisation_id
        )
    ) or 0
    if used_bytes + len(content) > settings.max_organisation_storage_bytes:
        raise HTTPException(
            status_code=413,
            detail="This organisation has reached its document storage quota.",
        )
    key = None
    try:
        key, checksum = store_upload(
            organisation_id,
            file.filename or "document",
            content,
        )
        document = create_document(
            db,
            organisation_id=organisation_id,
            filename=file.filename or "document",
            content_type=content_type,
            storage_key=key,
            checksum=checksum,
            size_bytes=len(content),
            collection_id=collection_id,
            uploaded_by=user.id,
        )
        try:
            record_audit_event(
                db,
                organisation_id=organisation_id,
                actor_user_id=user.id,
                action="document.uploaded",
                target_type="document",
                target_id=str(document.id),
                details={"filename": document.filename, "size_bytes": document.size_bytes},
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Could not write upload audit event for document %s", document.id)
        return document
    except Exception:
        if key:
            try:
                delete_object(key)
            except Exception:
                logger.exception("Failed to clean up uploaded file after document creation failed: %s", key)
        raise


@router.get("", response_model=list[DocumentOut])
def documents_list(
    db: DbSession,
    _user: CurrentUser,
    context: CurrentOrganisation,
    limit: int = 50,
    offset: int = 0,
):
    return list_documents(
        db,
        context.id,
        min(max(limit, 1), 100),
        max(offset, 0),
    )


@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    db: DbSession,
    user: Annotated[User, Depends(require_roles("administrator", "manager", "analyst"))],
    context: CurrentOrganisation,
    file: Annotated[UploadFile, File()],
    collection_id: Annotated[UUID | None, Form()] = None,
):
    enforce_rate_limit(
        "document-upload",
        f"{context.id}:{user.id}",
        limit=30,
        window_seconds=3600,
    )
    content = await file.read(MAX_FILE_SIZE + 1)
    try:
        document = _save_one(db, file, content, collection_id, user, context.id)
        try:
            ingest_document.delay(str(document.id), str(context.id))
        except Exception:
            logger.exception("Could not schedule document ingestion for document %s", document.id)
            document.status = "queued"
            db.commit()
        return document
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Document upload failed for file %s", file.filename)
        raise HTTPException(
            status_code=503,
            detail="Document storage or database is unavailable",
        ) from exc


@router.post("/bulk-upload", response_model=list[BulkUploadItem], status_code=207)
async def bulk_upload(
    db: DbSession,
    user: Annotated[User, Depends(require_roles("administrator", "manager", "analyst"))],
    context: CurrentOrganisation,
    files: Annotated[list[UploadFile], File()],
    collection_id: Annotated[UUID | None, Form()] = None,
):
    if not files:
        raise HTTPException(status_code=400, detail="Select at least one file")
    enforce_rate_limit(
        "document-upload",
        f"{context.id}:{user.id}",
        limit=30,
        window_seconds=3600,
    )
    if len(files) > 50:
        raise HTTPException(status_code=413, detail="Maximum 50 files per batch")

    results = []
    for file in files:
        content = await file.read(MAX_FILE_SIZE + 1)
        try:
            document = _save_one(db, file, content, collection_id, user, context.id)
            try:
                ingest_document.delay(str(document.id), str(context.id))
            except Exception:
                logger.exception("Could not schedule document ingestion for document %s", document.id)
                document.status = "queued"
                db.commit()
            results.append(BulkUploadItem(filename=file.filename or "document", document=document))
        except HTTPException as exc:
            results.append(BulkUploadItem(filename=file.filename or "document", error=str(exc.detail)))
        except ValueError as exc:
            results.append(BulkUploadItem(filename=file.filename or "document", error=str(exc)))
        except Exception:
            logger.exception("Bulk upload failed for file %s", file.filename or "document")
            results.append(BulkUploadItem(filename=file.filename or "document", error="Storage or database error"))
    return results


@router.post("/reindex", status_code=status.HTTP_202_ACCEPTED)
def reindex_organisation_documents(
    db: DbSession,
    context: CurrentOrganisation,
    _user: Annotated[User, Depends(require_roles("administrator", "manager"))],
):
    documents = db.scalars(
        select(Document).where(Document.organisation_id == context.id)
    ).all()
    if not documents:
        return {"queued": 0, "message": "This organisation has no documents to reindex."}

    record_audit_event(
        db,
        organisation_id=context.id,
        actor_user_id=_user.id,
        action="documents.reindex_queued",
        target_type="organisation",
        target_id=str(context.id),
        details={"document_count": len(documents)},
    )
    for document in documents:
        document.status = "queued"
        document.processing_error = None
        db.add(
            IngestionJob(
                organisation_id=context.id,
                document_id=document.id,
                stage="queued",
            )
        )
    db.commit()

    queued = 0
    for document in documents:
        try:
            ingest_document.delay(str(document.id), str(context.id))
            queued += 1
        except Exception:
            logger.exception("Could not schedule reindex for document %s", document.id)
    return {"queued": queued, "total": len(documents)}


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_document(
    document_id: UUID,
    db: DbSession,
    context: CurrentOrganisation,
    _user: Annotated[User, Depends(require_roles("administrator", "manager"))],
):
    document = get_document(db, context.id, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    key = document.storage_key
    text_key = document.extracted_text_key
    try:
        delete_document_graph(context.id, str(document.id))
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Could not safely remove the document from the knowledge graph",
        ) from exc

    record_audit_event(
        db,
        organisation_id=context.id,
        actor_user_id=_user.id,
        action="document.deleted",
        target_type="document",
        target_id=str(document.id),
        details={"filename": document.filename},
    )
    delete_document_record(db, document)
    try:
        delete_object(key)
        if text_key:
            delete_object(text_key)
    except Exception:
        logger.exception(
            "Failed to remove stored files for document %s. Orphaned objects may require cleanup.",
            document_id,
        )
