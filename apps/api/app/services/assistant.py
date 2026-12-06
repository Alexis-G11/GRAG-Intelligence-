from uuid import UUID

from app.services.llm import chat_json
from app.services.retrieval import hybrid_retrieve

ANSWER_SYSTEM = """You are a careful document research assistant. Answer only from the supplied evidence. Every material factual claim must have one or more citations using [S1], [S2], etc. If evidence is incomplete, say what is unknown. Never invent citations, document contents, page numbers, dates, or relationships. Distinguish direct evidence from inference. Return JSON with keys answer, insufficient_evidence, and used_sources (an array of source labels)."""


def answer_question(organisation_id: UUID, question: str) -> dict:
    sources = hybrid_retrieve(organisation_id, question, limit=10)
    if not sources:
        return {
            "answer": "I could not find supporting passages in the indexed documents.",
            "insufficient_evidence": True,
            "sources": [],
        }
    evidence = []
    for index, source in enumerate(sources, start=1):
        label = f"S{index}"
        evidence.append(
            {
                "label": label,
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
    used = set(response.get("used_sources", []))
    return {
        "answer": response.get("answer", ""),
        "insufficient_evidence": bool(response.get("insufficient_evidence", False)),
        "sources": [item for item in evidence if item["label"] in used],
    }
