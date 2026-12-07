from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Collection, Document, IngestionJob


def list_documents(
    db: Session,
    organisation_id: UUID,
    limit: int = 50,
    offset: int = 0,
) -> list[Document]:
    statement = (
        select(Document)
        .where(Document.organisation_id == organisation_id)
        .order_by(Document.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(statement).all())


def get_document(
    db: Session,
    organisation_id: UUID,
    document_id: UUID,
) -> Document | None:
    statement = select(Document).where(
        Document.id == document_id,
        Document.organisation_id == organisation_id,
    )
    return db.scalar(statement)


def create_document(
    db: Session,
    *,
    organisation_id: UUID,
    filename: str,
    content_type: str,
    storage_key: str,
    checksum: str,
    size_bytes: int,
    collection_id: UUID | None = None,
    uploaded_by: UUID | None = None,
) -> Document:
    if collection_id is not None:
        collection = db.scalar(
            select(Collection).where(
                Collection.id == collection_id,
                Collection.organisation_id == organisation_id,
            )
        )
        if collection is None:
            raise ValueError("Collection not found")
    document = Document(
        organisation_id=organisation_id,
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
    db.add(
        IngestionJob(
            organisation_id=organisation_id,
            document_id=document.id,
            stage="queued",
        )
    )
    db.commit()
    db.refresh(document)
    return document


def delete_document_record(db: Session, document: Document) -> str:
    key = document.storage_key
    db.delete(document)
    db.commit()
    return key
