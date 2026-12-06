from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Collection, Document, IngestionJob


def list_documents(db: Session, limit: int = 50, offset: int = 0) -> list[Document]:
    statement = select(Document).order_by(Document.created_at.desc()).limit(limit).offset(offset)
    return list(db.scalars(statement).all())


def get_document(db: Session, document_id: UUID) -> Document | None:
    return db.get(Document, document_id)


def create_document(
    db: Session,
    *,
    filename: str,
    content_type: str,
    storage_key: str,
    checksum: str,
    size_bytes: int,
    collection_id: UUID | None = None,
    uploaded_by: UUID | None = None,
) -> Document:
    if collection_id is not None and db.get(Collection, collection_id) is None:
        raise ValueError("Collection not found")
    document = Document(
        filename=filename,
        content_type=content_type,
        storage_key=storage_key,
        checksum_sha256=checksum,
        size_bytes=size_bytes,
        collection_id=collection_id,
        uploaded_by=uploaded_by,
        status="queued",
    )
    db.add(document)
    db.flush()
    db.add(IngestionJob(document_id=document.id, stage="queued"))
    db.commit()
    db.refresh(document)
    return document


def delete_document_record(db: Session, document: Document) -> str:
    key = document.storage_key
    db.delete(document)
    db.commit()
    return key
