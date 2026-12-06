from uuid import UUID

from sqlalchemy import select

from app.db.session import SessionLocal, set_current_organisation
from app.models import Document, DocumentChunk
from app.services.graph import search_graph_chunks
from app.services.llm import create_embeddings


def hybrid_retrieve(
    organisation_id: UUID,
    query: str,
    limit: int = 8,
) -> list[dict]:
    vector = create_embeddings([query])[0]
    graph_hits = search_graph_chunks(organisation_id, vector, limit)
    with SessionLocal() as db:
        set_current_organisation(db, organisation_id)
        lexical_rows = db.scalars(
            select(DocumentChunk)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                Document.organisation_id == organisation_id,
                DocumentChunk.content.ilike(f"%{query[:100]}%"),
            )
            .limit(limit)
        ).all()
        lexical_hits = []
        for row in lexical_rows:
            document = db.scalar(
                select(Document).where(
                    Document.id == row.document_id,
                    Document.organisation_id == organisation_id,
                )
            )
            if document is None:
                continue
            lexical_hits.append(
                {
                    "chunk_id": str(row.id),
                    "document_id": str(row.document_id),
                    "content": row.content,
                    "page_number": row.page_number,
                    "filename": document.filename,
                    "score": 0.35,
                }
            )
    merged = {}
    for hit in graph_hits + lexical_hits:
        key = hit["chunk_id"]
        if key not in merged or float(hit.get("score") or 0) > float(merged[key].get("score") or 0):
            merged[key] = hit
    return sorted(
        merged.values(),
        key=lambda row: float(row.get("score") or 0),
        reverse=True,
    )[:limit]
