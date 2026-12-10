from datetime import UTC, datetime

import httpx
import pytest

from app.services import llm


def _gemini(monkeypatch):
    monkeypatch.setattr(llm.settings, "llm_provider", "gemini")
    monkeypatch.setattr(llm.settings, "llm_base_url", "https://generativelanguage.googleapis.com/v1beta")
    monkeypatch.setattr(llm.settings, "llm_api_key", "test-key")
    monkeypatch.setattr(llm.settings, "llm_model", "gemini-test-flash")
    monkeypatch.setattr(llm.settings, "embedding_model", "gemini-embedding-001")
    monkeypatch.setattr(llm.settings, "embedding_dimensions", 8)
    monkeypatch.setattr(llm.settings, "embedding_requests_per_minute", 80)
    monkeypatch.setattr(llm.settings, "embedding_tokens_per_minute", 24000)
    monkeypatch.setattr(llm.settings, "embedding_batch_size", 100)
    monkeypatch.setattr(llm, "embedding_limiter", llm.RateLimiter(1000, 0))


def _quota_429(url, *, daily=False, delay="7s"):
    details = [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]
    quota = "GenerateRequestsPerDayPerProjectPerModel-FreeTier" if daily else "EmbedContentRequestsPerMinutePerProjectPerModel-FreeTier"
    details.append({"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota}]})
    request = httpx.Request("POST", url)
    return httpx.Response(429, request=request, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": details}})


def test_large_documents_are_split_under_the_token_budget(monkeypatch):
    _gemini(monkeypatch)
    sizes = []

    def fake_post(url, headers, json, timeout):
        sizes.append(len(json["requests"]))
        return httpx.Response(200, request=httpx.Request("POST", url), json={"embeddings": [{"values": [0.1] * 8}] * len(json["requests"])})

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    texts = ["word " * 440] * 150  # ~2200 characters each, like a real passage
    vectors = llm.create_embeddings(texts)
    assert len(vectors) == 150
    budget_per_batch = 24000 // llm.estimate_tokens(texts[0])
    assert max(sizes) <= budget_per_batch
    assert sum(sizes) == 150


def test_rate_limit_waits_for_the_delay_gemini_asks_for(monkeypatch):
    _gemini(monkeypatch)
    calls, sleeps = [], []

    def fake_post(url, headers, json, timeout):
        calls.append(1)
        if len(calls) == 1:
            return _quota_429(url, delay="7s")
        return httpx.Response(200, request=httpx.Request("POST", url), json={"embeddings": [{"values": [0.1] * 8}]})

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    monkeypatch.setattr(llm.time, "sleep", lambda s: sleeps.append(s))
    assert len(llm.create_embeddings(["hello"])) == 1
    assert sleeps and 7 <= sleeps[0] <= 9


def test_daily_quota_is_reported_plainly_without_burning_retries(monkeypatch):
    _gemini(monkeypatch)
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append(1)
        return _quota_429(url, daily=True)

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    with pytest.raises(llm.AIDailyQuotaExhausted, match="daily quota"):
        llm.create_embeddings(["hello"])
    assert len(calls) == 1


def test_persistent_per_minute_limit_becomes_a_retryable_error(monkeypatch):
    _gemini(monkeypatch)
    monkeypatch.setattr(llm.httpx, "post", lambda url, headers, json, timeout: _quota_429(url))
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    with pytest.raises(llm.AIRateLimited) as caught:
        llm.create_embeddings(["hello"])
    assert not isinstance(caught.value, llm.AIDailyQuotaExhausted)
    assert caught.value.retry_in_seconds > 0


def test_limiter_makes_callers_wait_when_the_minute_is_full():
    limiter = llm.RateLimiter(2, 100)
    with limiter._lock:
        assert limiter.wait_time(1, 10, now=1000.0) == 0
        limiter._events.append((1000.0, 1, 10))
        limiter._events.append((1001.0, 1, 10))
        assert limiter.wait_time(1, 10, now=1002.0) == pytest.approx(58.0)
        assert limiter.wait_time(1, 10, now=1061.0) == 0


def test_limiter_token_budget():
    limiter = llm.RateLimiter(0, 100)
    with limiter._lock:
        limiter._events.append((0.0, 1, 90))
        assert limiter.wait_time(1, 20, now=10.0) == pytest.approx(50.0)
        assert limiter.wait_time(1, 10, now=10.0) == 0


def test_daily_reset_is_midnight_pacific():
    # 07:00 UTC on a December day is 23:00 Pacific: reset is about an hour away.
    seconds = llm.seconds_until_daily_reset(datetime(2026, 12, 10, 7, 0, tzinfo=UTC))
    assert 60 * 60 <= seconds <= 66 * 60


def test_embedding_cache_resumes_after_a_rate_limit(monkeypatch):
    from app.workers import ingestion

    monkeypatch.setattr(ingestion, "embedding_cache", ingestion._EmbeddingCache())
    monkeypatch.setattr(ingestion, "EMBEDDING_SLICE", 2)
    sent = []

    def fake_create(texts):
        sent.extend(texts)
        if "c" in texts:
            raise llm.AIRateLimited("busy")
        return [[float(len(t))] for t in texts]

    monkeypatch.setattr(ingestion, "create_embeddings", fake_create)
    with pytest.raises(llm.AIRateLimited):
        ingestion.embed_chunks(["a", "bb", "c", "dd"])
    sent.clear()
    monkeypatch.setattr(ingestion, "create_embeddings", lambda texts: sent.extend(texts) or [[1.0] for _ in texts])
    vectors = ingestion.embed_chunks(["a", "bb", "c", "dd"])
    assert sent == ["c", "dd"]
    assert vectors[:2] == [[1.0], [2.0]]


def test_extraction_stops_once_the_daily_quota_is_used(monkeypatch):
    from app.workers import ingestion

    calls = []

    def fake_extract(text):
        calls.append(text)
        raise llm.AIDailyQuotaExhausted("used up")

    monkeypatch.setattr(ingestion, "extract_entities_and_relations", fake_extract)
    monkeypatch.setattr(ingestion.settings, "extraction_concurrency", 1)
    chunks = [{"id": str(i), "content": f"p{i}"} for i in range(10)]
    assert ingestion.extract_all(chunks) == []
    assert len(calls) == 1
