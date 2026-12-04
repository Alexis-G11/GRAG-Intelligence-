from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.services.documents import create_document, delete_document_record, get_document, list_documents
from app.services.storage import delete_object, store_upload

router = APIRouter(prefix="/documents", tags=["documents"])
DbSession = Annotated[Session, Depends(get_db)]
ALLOWED_TYPES = {
    "application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword", "text/plain", "text/markdown", "text/html", "text/csv",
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
    created_at: object

@router.get("", response_model=list[DocumentOut])
def documents_list(db: DbSession, limit: int = 50, offset: int = 0):
    return list_documents(db, min(max(limit, 1), 100), max(offset, 0))

@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    db: DbSession,
    file: Annotated[UploadFile, File()],
    collection_id: Annotated[UUID | None, Form()] = None,
):
    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=415, detail="This file type is not supported yet")
    content = await file.read(MAX_FILE_SIZE + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="Maximum upload size is 30 MB")
    key = None
    try:
        key, checksum = store_upload(file.filename or "document", content)
        document = create_document(
            db, filename=file.filename or "document", content_type=content_type,
            storage_key=key, checksum=checksum, size_bytes=len(content),
            collection_id=collection_id,
        )
        return document
    except ValueError as exc:
        if key:
            delete_object(key)
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception:
        if key:
            try:
                delete_object(key)
            except Exception:
                pass
        raise HTTPException(status_code=503, detail="Document storage or database is unavailable")

@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_document(document_id: UUID, db: DbSession):
    document = get_document(db, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    key = delete_document_record(db, document)
    try:
        delete_object(key)
    except Exception:
        # The record is removed; orphan cleanup will be handled by a maintenance job.
        pass
    return None
