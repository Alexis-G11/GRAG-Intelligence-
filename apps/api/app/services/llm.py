import json
import logging
import re
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class LLMNotConfigured(RuntimeError):
    pass


class AIProviderError(RuntimeError):
    """The AI provider rejected or failed a request. The message is safe to show users."""


class AIRateLimited(AIProviderError):
    """HTTP 429 that did not clear after waiting: the per-minute limit is still busy."""

    retry_in_seconds = 90


class AIDailyQuotaExhausted(AIRateLimited):
    """The provider's free daily quota is used up; it resets once a day."""

    @property
    def retry_in_seconds(self) -> int:  # type: ignore[override]
        return seconds_until_daily_reset()


def seconds_until_daily_reset(now: datetime | None = None) -> int:
    """Gemini's requests-per-day quota resets at midnight US Pacific time."""
    pacific = ZoneInfo("America/Los_Angeles")
    local = (now or datetime.now(UTC)).astimezone(pacific)
    reset = (local + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return max(60, int((reset - local).total_seconds()))


class RateLimiter:
    """Keep calls under a per-minute request and token budget (sliding 60 s window).

    Free AI tiers reject bursts with HTTP 429, so background work waits here
    instead of sending requests that are bound to fail.
    """

    def __init__(self, requests_per_minute, tokens_per_minute=None, window: float = 60.0):
        self._rpm = requests_per_minute
        self._tpm = tokens_per_minute
        self.window = window
        self._events: deque[tuple[float, int, int]] = deque()
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def _limits(self) -> tuple[int, int]:
        rpm = self._rpm() if callable(self._rpm) else self._rpm
        tpm = self._tpm() if callable(self._tpm) else self._tpm
        return max(0, int(rpm or 0)), max(0, int(tpm or 0))

    def wait_time(self, requests: int = 1, tokens: int = 0, now: float | None = None) -> float:
        """Seconds to wait before this call fits the budget (0 = go now). Caller holds the lock."""
        now = time.monotonic() if now is None else now
        while self._events and now - self._events[0][0] >= self.window:
            self._events.popleft()
        if now < self._blocked_until:
            return self._blocked_until - now
        rpm, tpm = self._limits()
        used_requests = sum(event[1] for event in self._events)
        used_tokens = sum(event[2] for event in self._events)
        fits_requests = not rpm or used_requests + requests <= rpm
        fits_tokens = not tpm or used_tokens + tokens <= tpm
        if (fits_requests and fits_tokens) or not self._events:
            return 0.0
        # Wait until enough of the oldest calls have left the window.
        freed_requests = freed_tokens = 0
        for started, req, tok in self._events:
            freed_requests += req
            freed_tokens += tok
            ok_requests = not rpm or used_requests - freed_requests + requests <= rpm
            ok_tokens = not tpm or used_tokens - freed_tokens + tokens <= tpm
            if ok_requests and ok_tokens:
                return max(0.05, started + self.window - now)
        return max(0.05, self._events[-1][0] + self.window - now)

    def acquire(self, requests: int = 1, tokens: int = 0) -> float:
        """Block until the call fits, record it, and return how long we waited."""
        waited = 0.0
        while True:
            with self._lock:
                delay = self.wait_time(requests, tokens)
                if delay <= 0:
                    self._events.append((time.monotonic(), requests, tokens))
                    return waited
            time.sleep(min(delay, 5.0))
            waited += min(delay, 5.0)

    def back_off(self, seconds: float) -> None:
        """The provider said 'slow down': pause every caller sharing this budget."""
        with self._lock:
            self._blocked_until = max(self._blocked_until, time.monotonic() + seconds)


def _provider_error(exc: httpx.HTTPError, what: str) -> AIProviderError:
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        hint = {
            400: "the request was rejected; check the API key, the model name and that it supports this request",
            401: "the API key was rejected; check LLM_API_KEY",
            403: "the API key is not allowed to use this model; check LLM_API_KEY and the model name",
            404: "the model or address was not found; check LLM_MODEL, EMBEDDING_MODEL and LLM_BASE_URL",
            429: "the provider's rate limit or credit quota was reached; check billing on your AI provider account",
        }.get(code, "the provider is having problems; try again in a few minutes")
        if code == 429:
            hint += " (free tiers allow only a few requests per minute; wait a minute and retry)"
        return AIProviderError(f"AI {what} failed (HTTP {code}): {hint}.")
    if isinstance(exc, httpx.TimeoutException):
        return AIProviderError(f"AI {what} timed out; try again in a moment.")
    return AIProviderError(f"AI {what} failed: could not reach LLM_BASE_URL ({type(exc).__name__}).")


def describe_ai_error(exc: BaseException) -> str:
    if isinstance(exc, (LLMNotConfigured, AIProviderError)):
        return str(exc)
    return str(exc) or type(exc).__name__


def _parse_json_content(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise AIProviderError("The AI model did not return a readable answer; try again.")
        value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise AIProviderError("The AI model did not return a readable answer; try again.")
    return value


GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4
# Background work (document indexing) can afford to wait out a busy minute.
BACKGROUND_MAX_ATTEMPTS = 6
BACKGROUND_MAX_WAIT = 65.0
INTERACTIVE_MAX_WAIT = 20.0
# Gemini accepts at most 100 texts per batchEmbedContents call.
MAX_EMBEDDING_BATCH = 100

embedding_limiter = RateLimiter(
    lambda: settings.embedding_requests_per_minute,
    lambda: settings.embedding_tokens_per_minute,
)
extraction_limiter = RateLimiter(lambda: settings.extraction_requests_per_minute)


def estimate_tokens(text: str) -> int:
    """Rough token count (about 4 characters per token) used only for pacing."""
    return max(1, len(text) // 4 + 1)


def _parse_rate_limit(response: httpx.Response) -> tuple[float | None, bool]:
    """Return (seconds the provider asks us to wait, whether a per-day quota is used up)."""
    delay: float | None = None
    header = response.headers.get("retry-after", "").strip()
    if header.replace(".", "", 1).isdigit():
        delay = float(header)
    daily = False
    try:
        error = (response.json() or {}).get("error") or {}
    except (ValueError, AttributeError):
        error = {}
    for detail in error.get("details") or []:
        if not isinstance(detail, dict):
            continue
        kind = str(detail.get("@type", ""))
        if kind.endswith("RetryInfo"):
            match = re.match(r"^\s*([0-9.]+)s\s*$", str(detail.get("retryDelay", "")))
            if match:
                delay = float(match.group(1))
        elif kind.endswith("QuotaFailure"):
            for violation in detail.get("violations") or []:
                quota = f"{violation.get('quotaId', '')} {violation.get('quotaMetric', '')}"
                if re.search(r"per_?day|perday", quota, re.IGNORECASE):
                    daily = True
    return delay, daily


def is_gemini() -> bool:
    return settings.llm_provider.strip().lower() in {"gemini", "google", "google-gemini"}


def _base_url() -> str:
    base = settings.llm_base_url.rstrip("/")
    if is_gemini() and "generativelanguage.googleapis.com" not in base:
        return GEMINI_BASE_URL
    return base


def _model_path(model: str) -> str:
    return model.removeprefix("models/")


def _post(
    url: str,
    *,
    headers: dict,
    body: dict,
    what: str,
    background: bool = False,
    limiter: RateLimiter | None = None,
) -> dict:
    """POST with retries for rate limits and temporary provider errors.

    HTTP 429 waits for the delay the provider asks for (Gemini sends it in the
    error body as RetryInfo.retryDelay). A used-up daily quota is not retried
    here: it raises AIDailyQuotaExhausted so the caller can try again tomorrow.
    """
    attempts = BACKGROUND_MAX_ATTEMPTS if background else MAX_ATTEMPTS
    max_wait = BACKGROUND_MAX_WAIT if background else INTERACTIVE_MAX_WAIT
    for attempt in range(1, attempts + 1):
        try:
            response = httpx.post(url, headers=headers, json=body, timeout=90)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code == 429:
                asked, daily = _parse_rate_limit(exc.response)
                if daily:
                    logger.warning("AI %s: the provider's daily quota is used up", what)
                    raise AIDailyQuotaExhausted(
                        f"AI {what} paused: the free Gemini daily quota is used up. It resets at "
                        "midnight US Pacific time and GEORAG retries automatically after that "
                        "(or press Reindex then)."
                    ) from exc
                if attempt < attempts:
                    delay = min(asked if asked is not None else 2 ** attempt * 4, max_wait) + 1
                    if limiter is not None:
                        limiter.back_off(delay)
                    logger.info("AI %s got HTTP 429; waiting %.0fs (attempt %s)", what, delay, attempt)
                    time.sleep(delay)
                    continue
                logger.warning("AI %s still rate limited after %s attempts", what, attempts)
                if not background:
                    raise _provider_error(exc, what) from exc
                raise AIRateLimited(
                    f"AI {what} is waiting for the free tier's per-minute limit (HTTP 429). "
                    "GEORAG retries automatically in a minute or two."
                ) from exc
            if code in RETRYABLE_STATUS and attempt < attempts:
                retry_after = exc.response.headers.get("retry-after", "")
                delay = float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 2 ** attempt * 2
                logger.info("AI %s got HTTP %s; retrying in %.0fs", what, code, min(delay, 40))
                time.sleep(min(delay, 40))
                continue
            logger.warning("AI %s failed: HTTP %s", what, code)
            raise _provider_error(exc, what) from exc
        except httpx.HTTPError as exc:
            if attempt < attempts and isinstance(exc, httpx.TransportError):
                time.sleep(2 ** attempt)
                continue
            logger.warning("AI %s failed: %s", what, type(exc).__name__)
            raise _provider_error(exc, what) from exc
    raise AIProviderError(f"AI {what} failed after {attempts} attempts.")


def _gemini_headers() -> dict:
    return {"x-goog-api-key": settings.llm_api_key, "Content-Type": "application/json"}


def _gemini_thinking_config(model: str) -> dict | None:
    """Keep Gemini's built-in reasoning short: it is most of the waiting time."""
    level = settings.llm_thinking_level.strip().lower()
    if level in {"", "off", "default", "none"}:
        return None
    if "2.5" in model:
        # Gemini 2.5 uses a token budget; 0 turns thinking off (not allowed on Pro).
        return None if "pro" in model else {"thinkingBudget": 0}
    return {"thinkingLevel": level}


def chat_json(
    system_prompt: str,
    user_prompt: str,
    *,
    model: str | None = None,
    background: bool = False,
) -> dict[str, Any]:
    """background=True (document indexing) paces calls under EXTRACTION_REQUESTS_PER_MINUTE
    and waits out rate limits; interactive answers fail fast instead."""
    model = (model or settings.llm_model).strip()
    if not settings.llm_api_key or not model:
        raise LLMNotConfigured(
            "Configure LLM_API_KEY and LLM_MODEL to enable automatic knowledge extraction and answer generation."
        )
    if is_gemini():
        generation_config: dict[str, Any] = {"temperature": 0, "responseMimeType": "application/json"}
        thinking = _gemini_thinking_config(model)
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": generation_config,
        }
        url = f"{_base_url()}/models/{_model_path(model)}:generateContent"
        limiter = extraction_limiter if background else None
        what = "entity extraction" if background else "answer generation"

        def send() -> dict:
            if limiter is not None:
                limiter.acquire(1, estimate_tokens(system_prompt + user_prompt))
            return _post(
                url, headers=_gemini_headers(), body=body, what=what,
                background=background, limiter=limiter,
            )

        if thinking:
            generation_config["thinkingConfig"] = thinking
            try:
                data = send()
            except AIProviderError as exc:
                if "HTTP 400" not in str(exc):
                    raise
                # This model does not accept the thinking setting; ask again without it.
                logger.info("Model %s rejected thinkingConfig; retrying without it", model)
                generation_config.pop("thinkingConfig", None)
                data = send()
        else:
            data = send()
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise AIProviderError(
                f"Gemini returned no answer{f' (blocked: {reason})' if reason else ''}; try rephrasing."
            )
        parts = (candidates[0].get("content") or {}).get("parts") or []
        content = "".join(part.get("text", "") for part in parts if not part.get("thought"))
        if not content:
            raise AIProviderError("The AI model returned an empty answer; try again.")
        return _parse_json_content(content)

    if background:
        extraction_limiter.acquire(1, estimate_tokens(system_prompt + user_prompt))
    data = _post(
        f"{_base_url()}/chat/completions",
        background=background,
        limiter=extraction_limiter if background else None,
        headers={"Authorization": f"Bearer {settings.llm_api_key}"},
        body={
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        what="answer generation",
    )
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AIProviderError("The AI model returned an empty answer; try again.") from exc
    return _parse_json_content(content)


def _embedding_batches(texts: list[str]) -> list[list[str]]:
    """Split texts so each request fits the per-minute token budget and batch size."""
    token_budget = int(settings.embedding_tokens_per_minute or 0)
    size_cap = max(1, min(MAX_EMBEDDING_BATCH, int(settings.embedding_batch_size or MAX_EMBEDDING_BATCH)))
    request_cap = int(settings.embedding_requests_per_minute or 0)
    if request_cap:
        # Free tiers may count every text in a batch as one request.
        size_cap = max(1, min(size_cap, request_cap))
    batches: list[list[str]] = []
    current: list[str] = []
    current_tokens = 0
    for text in texts:
        tokens = estimate_tokens(text)
        too_big = token_budget and current and current_tokens + tokens > token_budget
        if current and (len(current) >= size_cap or too_big):
            batches.append(current)
            current, current_tokens = [], 0
        current.append(text)
        current_tokens += tokens
    if current:
        batches.append(current)
    return batches


def create_embeddings(texts: list[str], *, for_query: bool = False) -> list[list[float]]:
    """Embed texts. Document indexing (for_query=False) is split into batches and paced
    under EMBEDDING_REQUESTS_PER_MINUTE / EMBEDDING_TOKENS_PER_MINUTE so free tiers
    are not overrun; a search query is a single fast call."""
    if not settings.llm_api_key or not settings.embedding_model:
        raise LLMNotConfigured(
            "Configure LLM_API_KEY and EMBEDDING_MODEL to enable vector retrieval."
        )
    if for_query:
        return _embed_batch(texts, for_query=True)
    vectors: list[list[float]] = []
    for batch in _embedding_batches(texts):
        waited = embedding_limiter.acquire(len(batch), sum(estimate_tokens(t) for t in batch))
        if waited >= 1:
            logger.info("Embedding: waited %.0fs to stay under the free-tier per-minute limit", waited)
        vectors.extend(_embed_batch(batch, for_query=False))
    return vectors


def _embed_batch(texts: list[str], *, for_query: bool) -> list[list[float]]:
    expected = int(settings.embedding_dimensions)
    background = not for_query
    limiter = None if for_query else embedding_limiter
    if is_gemini():
        model = _model_path(settings.embedding_model)
        data = _post(
            f"{_base_url()}/models/{model}:batchEmbedContents",
            headers=_gemini_headers(),
            body={
                "requests": [
                    {
                        "model": f"models/{model}",
                        "content": {"parts": [{"text": text}]},
                        "taskType": "RETRIEVAL_QUERY" if for_query else "RETRIEVAL_DOCUMENT",
                        "outputDimensionality": expected,
                    }
                    for text in texts
                ]
            },
            what="embedding",
            background=background,
            limiter=limiter,
        )
        vectors = [item.get("values") or [] for item in data.get("embeddings") or []]
    else:
        data = _post(
            f"{_base_url()}/embeddings",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            body={"model": settings.embedding_model, "input": texts},
            what="embedding",
            background=background,
            limiter=limiter,
        )
        vectors = [item["embedding"] for item in sorted(data["data"], key=lambda row: row["index"])]
    if len(vectors) != len(texts):
        raise AIProviderError("The embedding provider returned an unexpected number of vectors.")
    if vectors and len(vectors[0]) != expected:
        raise AIProviderError(
            f"EMBEDDING_MODEL returns {len(vectors[0])}-number vectors but EMBEDDING_DIMENSIONS is {expected}. "
            f"Set EMBEDDING_DIMENSIONS={len(vectors[0])} (or pick a {expected}-dimension model)."
        )
    return vectors
