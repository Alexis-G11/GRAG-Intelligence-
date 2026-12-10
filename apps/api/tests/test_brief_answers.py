from uuid import uuid4

import httpx

from app.services import assistant, llm

PASSAGE = (
    "GRAG stores every upload in a private workspace. "
    "The retention period for audit logs is 90 days. "
    "Administrators can invite members by email."
)


def _evidence(monkeypatch, response):
    monkeypatch.setattr(assistant, "workspace_has_indexed_passages", lambda _org: True)
    monkeypatch.setattr(
        assistant,
        "hybrid_retrieve",
        lambda *_a, **_k: [
            {"chunk_id": "c1", "document_id": "d1", "filename": "policy.docx", "page_number": 1, "content": PASSAGE, "score": 0.9}
        ],
    )
    monkeypatch.setattr(assistant, "chat_json", lambda *_a, **_k: response)


def test_only_quotes_that_appear_verbatim_in_the_document_are_kept(monkeypatch):
    _evidence(
        monkeypatch,
        {
            "answer": "The retention period for audit logs is 90 days [S1].",
            "quotes": [
                {"source": "S1", "text": "The retention period for audit logs is 90 days."},
                {"source": "S1", "text": "Audit logs are kept for three months."},  # paraphrase: dropped
            ],
            "insufficient_evidence": False,
            "used_sources": ["S1"],
        },
    )
    result = assistant.answer_question(uuid4(), "How long are audit logs kept?")
    assert [quote["text"] for quote in result["quotes"]] == ["The retention period for audit logs is 90 days."]
    assert result["sources"][0]["excerpt"] == "The retention period for audit logs is 90 days."


def test_not_in_documents_returns_no_sources(monkeypatch):
    _evidence(
        monkeypatch,
        {"answer": "The documents do not say.", "quotes": [], "insufficient_evidence": True, "used_sources": ["S1"]},
    )
    result = assistant.answer_question(uuid4(), "What is the CEO's salary?")
    assert result["insufficient_evidence"] is True
    assert result["sources"] == [] and result["quotes"] == []


def test_search_returns_the_matching_sentence_verbatim_without_the_ai(monkeypatch):
    _evidence(monkeypatch, None)
    monkeypatch.setattr(assistant, "chat_json", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("AI called")))
    results = assistant.search_passages(uuid4(), "retention audit logs")
    assert results[0]["excerpt"] == "The retention period for audit logs is 90 days."
    assert results[0]["filename"] == "policy.docx"


def test_gemini_requests_low_thinking_and_falls_back_if_rejected(monkeypatch):
    monkeypatch.setattr(llm.settings, "llm_provider", "gemini")
    monkeypatch.setattr(llm.settings, "llm_api_key", "test-key")
    monkeypatch.setattr(llm.settings, "llm_model", "gemini-test-flash")
    monkeypatch.setattr(llm.settings, "llm_thinking_level", "low")
    monkeypatch.setattr(llm.time, "sleep", lambda _s: None)
    bodies = []

    def fake_post(url, headers, json, timeout):
        bodies.append(json["generationConfig"].copy())
        request = httpx.Request("POST", url)
        if "thinkingConfig" in json["generationConfig"]:
            return httpx.Response(400, request=request)
        return httpx.Response(200, request=request, json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    assert llm.chat_json("s", "u") == {"ok": True}
    assert bodies[0]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert "thinkingConfig" not in bodies[1]


def test_extraction_model_and_parallel_extraction(monkeypatch):
    from app.services import knowledge_extraction
    from app.workers import ingestion

    seen_models = []
    monkeypatch.setattr(knowledge_extraction.settings, "extraction_model", "gemini-fast-lite")
    monkeypatch.setattr(
        knowledge_extraction,
        "chat_json",
        lambda _s, _u, model=None, **_k: seen_models.append(model) or {"entities": [{"name": "GRAG", "type": "Product"}], "relationships": []},
    )
    chunks = [{"id": f"c{i}", "content": f"passage {i}"} for i in range(6)]
    chunks[2]["content"] = "FAIL"

    real = ingestion.extract_entities_and_relations

    def flaky(text):
        if text == "FAIL":
            raise RuntimeError("rate limited")
        return real(text)

    monkeypatch.setattr(ingestion, "extract_entities_and_relations", flaky)
    results = ingestion.extract_all(chunks)
    assert [chunk_id for chunk_id, _ in results] == ["c0", "c1", "c3", "c4", "c5"]
    assert set(seen_models) == {"gemini-fast-lite"}
