import httpx
import pytest

from app.services import llm


def _status_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://example.invalid/v1/embeddings")
    return httpx.HTTPStatusError("boom", request=request, response=httpx.Response(code, request=request))


@pytest.mark.parametrize("code, hint", [(401, "LLM_API_KEY"), (404, "LLM_MODEL"), (429, "quota")])
def test_provider_errors_are_explained_in_plain_language(code, hint):
    error = llm._provider_error(_status_error(code), "embedding")
    assert f"HTTP {code}" in str(error)
    assert hint in str(error)


def test_chat_json_accepts_fenced_json():
    assert llm._parse_json_content('```json\n{"answer": "hi"}\n```') == {"answer": "hi"}
    assert llm._parse_json_content('Sure! {"answer": "hi"} Thanks') == {"answer": "hi"}


def test_embedding_dimension_mismatch_is_reported(monkeypatch):
    monkeypatch.setattr(llm.settings, "llm_api_key", "test-key")
    monkeypatch.setattr(llm.settings, "embedding_model", "test-embedding")
    monkeypatch.setattr(llm.settings, "embedding_dimensions", 1536)

    def fake_post(*_args, **_kwargs):
        request = httpx.Request("POST", "https://example.invalid/v1/embeddings")
        return httpx.Response(200, request=request, json={"data": [{"index": 0, "embedding": [0.1] * 3072}]})

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    with pytest.raises(llm.AIProviderError, match="EMBEDDING_DIMENSIONS=3072"):
        llm.create_embeddings(["hello"])


def test_assistant_answers_without_ai_call_when_workspace_is_empty(monkeypatch):
    from uuid import uuid4

    from app.services import assistant

    monkeypatch.setattr(assistant, "workspace_has_indexed_passages", lambda _org: False)
    monkeypatch.setattr(assistant, "hybrid_retrieve", lambda *_a, **_k: pytest.fail("AI was called"))
    result = assistant.answer_question(uuid4(), "What is in my documents?")
    assert result["insufficient_evidence"] is True
    assert "Upload a document" in result["answer"]


def test_settings_ignore_stray_spaces_in_env_values(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-small ")
    monkeypatch.setenv("LLM_MODEL", " gpt-4.1-mini")
    loaded = Settings()
    assert loaded.embedding_model == "text-embedding-3-small"
    assert loaded.llm_model == "gpt-4.1-mini"
