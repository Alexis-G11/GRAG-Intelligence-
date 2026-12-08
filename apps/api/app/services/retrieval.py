import logging
import re
from uuid import UUID

from sqlalchemy import or_, select

from app.db.session import SessionLocal, set_current_organisation
from app.models import Document, DocumentChunk
from app.services.graph import search_graph_chunks
from app.services.llm import create_embeddings

logger = logging.getLogger(__name__)

_STOPWORDS = {
    "about", "after", "also", "been", "between", "could", "does", "from", "have", "into",
    "only", "other", "over", "should", "that", "their", "there", "these", "they", "this",
    "what", "when", "where", "which", "while", "with", "would", "your", "were", "will",
}


def query_keywords(query: str, max_terms: int = 6) -> list[str]:
    """Pick distinctive words from a question for the keyword (lexical) search."""
    words = re.findall(r"[\w][\w\-']{3,}", query.casefold())
    seen: list[str] = []
    for word in sorted(words, key=len, reverse=True):
        if word not in _STOPWORDS and word not in seen:
            seen.append(word)
        if len(seen) >= max_terms:
            break
    return seen


def _like_pattern(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def hybrid_retrieve(
    organisation_id: UUID,
    query: str,
    limit: int = 8,
) -> list[dict]:
    vector = create_embeddings([query], for_query=True)[0]
    try:
        graph_hits = search_graph_chunks(organisation_id, vector, limit)
    except Exception:
        # Keep answering from the Postgres passages if the graph is unavailable.
        logger.exception("Knowledge graph search failed; using keyword retrieval only")
        graph_hits = []
    keywords = query_keywords(query)
    with SessionLocal() as db:
        set_current_organisation(db, organisation_id)
        lexical_rows = []
        if keywords:
            lexical_rows = db.scalars(
                select(DocumentChunk)
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(
                    Document.organisation_id == organisation_id,
                    or_(*[
                        DocumentChunk.content.ilike(_like_pattern(term), escape="\\")
                        for term in keywords
                    ]),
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
