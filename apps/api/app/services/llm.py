import json
import logging
import re
import time
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class LLMNotConfigured(RuntimeError):
    pass


class AIProviderError(RuntimeError):
    """The AI provider rejected or failed a request. The message is safe to show users."""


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


def is_gemini() -> bool:
    return settings.llm_provider.strip().lower() in {"gemini", "google", "google-gemini"}


def _base_url() -> str:
    base = settings.llm_base_url.rstrip("/")
    if is_gemini() and "generativelanguage.googleapis.com" not in base:
        return GEMINI_BASE_URL
    return base


def _model_path(model: str) -> str:
    return model.removeprefix("models/")


def _post(url: str, *, headers: dict, body: dict, what: str) -> dict:
    """POST with retries for rate limits and temporary provider errors."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = httpx.post(url, headers=headers, json=body, timeout=90)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS:
                retry_after = exc.response.headers.get("retry-after", "")
                delay = float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 2 ** attempt * 2
                logger.info("AI %s got HTTP %s; retrying in %.0fs", what, code, min(delay, 40))
                time.sleep(min(delay, 40))
                continue
            logger.warning("AI %s failed: HTTP %s", what, code)
            raise _provider_error(exc, what) from exc
        except httpx.HTTPError as exc:
            if attempt < MAX_ATTEMPTS and isinstance(exc, httpx.TransportError):
                time.sleep(2 ** attempt)
                continue
            logger.warning("AI %s failed: %s", what, type(exc).__name__)
            raise _provider_error(exc, what) from exc
    raise AIProviderError(f"AI {what} failed after {MAX_ATTEMPTS} attempts.")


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


def chat_json(system_prompt: str, user_prompt: str, *, model: str | None = None) -> dict[str, Any]:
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
        if thinking:
            generation_config["thinkingConfig"] = thinking
            try:
                data = _post(url, headers=_gemini_headers(), body=body, what="answer generation")
            except AIProviderError as exc:
                if "HTTP 400" not in str(exc):
                    raise
                # This model does not accept the thinking setting; ask again without it.
                logger.info("Model %s rejected thinkingConfig; retrying without it", model)
                generation_config.pop("thinkingConfig", None)
                data = _post(url, headers=_gemini_headers(), body=body, what="answer generation")
        else:
            data = _post(url, headers=_gemini_headers(), body=body, what="answer generation")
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

    data = _post(
        f"{_base_url()}/chat/completions",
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


def create_embeddings(texts: list[str], *, for_query: bool = False) -> list[list[float]]:
    if not settings.llm_api_key or not settings.embedding_model:
        raise LLMNotConfigured(
            "Configure LLM_API_KEY and EMBEDDING_MODEL to enable vector retrieval."
        )
    expected = int(settings.embedding_dimensions)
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
        )
        vectors = [item.get("values") or [] for item in data.get("embeddings") or []]
    else:
        data = _post(
            f"{_base_url()}/embeddings",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            body={"model": settings.embedding_model, "input": texts},
            what="embedding",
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
