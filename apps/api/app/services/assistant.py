import re
from uuid import UUID

from sqlalchemy import select

from app.db.session import SessionLocal, set_current_organisation
from app.models import Document, DocumentChunk
from app.services.llm import chat_json
from app.services.retrieval import hybrid_retrieve, query_keywords

NO_DOCUMENTS_ANSWER = (
    "There are no processed documents in this workspace yet. Upload a document on the "
    "Documents page and wait until its status shows Indexed, then ask again."
)


def workspace_has_indexed_passages(organisation_id: UUID) -> bool:
    with SessionLocal() as db:
        set_current_organisation(db, organisation_id)
        return (
            db.scalar(
                select(DocumentChunk.id)
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(Document.organisation_id == organisation_id)
                .limit(1)
            )
            is not None
        )


ANSWER_SYSTEM = """You answer questions strictly from the supplied document evidence.
Rules:
- Be brief and direct: at most 2 short sentences, or up to 4 short bullet points for lists. No introductions, background or explanations.
- Use the document's own wording. Copy the relevant words exactly; do not paraphrase or summarise in different words.
- Put a citation like [S1] after each statement.
- In "quotes", copy the exact sentence(s) from the evidence that support the answer, character for character, at most 3.
- If the evidence does not answer the question, set insufficient_evidence to true and answer exactly: "The documents do not say."
Return JSON: {"answer": string, "quotes": [{"source": "S1", "text": string}], "insufficient_evidence": boolean, "used_sources": ["S1"]}"""

ANSWER_SOURCES = 6
SEARCH_RESULTS = 5


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return [part.strip() for part in parts if part and part.strip()]


def best_excerpt(content: str, question: str, max_sentences: int = 2, max_chars: int = 400) -> str:
    """Return the sentence(s) of a passage that best match the question, verbatim."""
    sentences = _sentences(content)
    if not sentences:
        return ""
    keywords = query_keywords(question, max_terms=8)
    scored = [
        (sum(1 for word in keywords if word in sentence.casefold()), index)
        for index, sentence in enumerate(sentences)
    ]
    best = sorted(scored, key=lambda item: (-item[0], item[1]))[:max_sentences]
    if not best or best[0][0] == 0:
        chosen = [0]
    else:
        chosen = sorted(index for score, index in best if score > 0)
    excerpt = " ".join(sentences[index] for index in chosen)
    return excerpt if len(excerpt) <= max_chars else excerpt[: max_chars - 1].rstrip() + "…"


def _verified_quotes(raw_quotes, evidence_by_label: dict) -> list[dict]:
    """Keep only quotes that really appear in the cited passage."""
    verified = []
    for item in raw_quotes if isinstance(raw_quotes, list) else []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("source", "")).strip("[] ")
        text = str(item.get("text", "")).strip().strip('"').strip()
        source = evidence_by_label.get(label)
        if source and len(text) >= 8 and _normalise(text) in _normalise(source["content"]):
            verified.append({"source": label, "text": text})
    return verified[:3]


def answer_question(organisation_id: UUID, question: str) -> dict:
    if not workspace_has_indexed_passages(organisation_id):
        return {"answer": NO_DOCUMENTS_ANSWER, "insufficient_evidence": True, "sources": [], "quotes": []}
    sources = hybrid_retrieve(organisation_id, question, limit=ANSWER_SOURCES)
    if not sources:
        return {
            "answer": "The documents do not say.",
            "insufficient_evidence": True,
            "sources": [],
            "quotes": [],
        }
    evidence = []
    for index, source in enumerate(sources, start=1):
        evidence.append(
            {
                "label": f"S{index}",
                "filename": source.get("filename"),
                "document_id": source.get("document_id"),
                "page_number": source.get("page_number"),
                "chunk_id": source.get("chunk_id"),
                "content": source["content"],
            }
        )
    prompt = f"QUESTION:\n{question}\n\nEVIDENCE:\n" + "\n\n".join(
        f"[{item['label']}] {item['filename'] or item['document_id']} page {item['page_number']}: {item['content']}"
        for item in evidence
    )
    response = chat_json(ANSWER_SYSTEM, prompt)
    by_label = {item["label"]: item for item in evidence}
    quotes = _verified_quotes(response.get("quotes"), by_label)
    used = {str(label).strip("[] ") for label in response.get("used_sources", []) or []}
    used |= {quote["source"] for quote in quotes}
    insufficient = bool(response.get("insufficient_evidence", False))
    cited = []
    for item in evidence:
        if item["label"] not in used:
            continue
        own_quotes = [quote["text"] for quote in quotes if quote["source"] == item["label"]]
        cited.append({**item, "excerpt": " … ".join(own_quotes) or best_excerpt(item["content"], question)})
    return {
        "answer": str(response.get("answer", "")).strip() or "The documents do not say.",
        "insufficient_evidence": insufficient,
        "sources": [] if insufficient else cited,
        "quotes": [] if insufficient else quotes,
    }


def search_passages(organisation_id: UUID, query: str) -> list[dict]:
    """Fast evidence search: the best matching passages, verbatim, without AI writing."""
    if not workspace_has_indexed_passages(organisation_id):
        return []
    results = []
    for index, source in enumerate(hybrid_retrieve(organisation_id, query, limit=SEARCH_RESULTS), start=1):
        results.append(
            {
                "label": f"S{index}",
                "filename": source.get("filename"),
                "document_id": source.get("document_id"),
                "page_number": source.get("page_number"),
                "chunk_id": source.get("chunk_id"),
                "content": source["content"],
                "excerpt": best_excerpt(source["content"], query),
                "score": float(source.get("score") or 0),
            }
        )
    return results
