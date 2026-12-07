import json
import logging
import re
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
            400: "the request was rejected; check the model name and that it supports this request",
            401: "the API key was rejected; check LLM_API_KEY",
            403: "the API key is not allowed to use this model; check LLM_API_KEY and the model name",
            404: "the model or address was not found; check LLM_MODEL, EMBEDDING_MODEL and LLM_BASE_URL",
            429: "the provider's rate limit or credit quota was reached; check billing on your AI provider account",
        }.get(code, "the provider is having problems; try again in a few minutes")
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


def chat_json(system_prompt: str, user_prompt: str) -> dict[str, Any]:
    if not settings.llm_api_key or not settings.llm_model:
        raise LLMNotConfigured(
            "Configure LLM_API_KEY and LLM_MODEL to enable automatic knowledge extraction and answer generation."
        )
    try:
        response = httpx.post(
            f"{settings.llm_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json={
                "model": settings.llm_model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=90,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("Chat completion failed: %s", exc)
        raise _provider_error(exc, "answer generation") from exc
    data = response.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AIProviderError("The AI model returned an empty answer; try again.") from exc
    return _parse_json_content(content)


def create_embeddings(texts: list[str]) -> list[list[float]]:
    if not settings.llm_api_key or not settings.embedding_model:
        raise LLMNotConfigured(
            "Configure LLM_API_KEY and EMBEDDING_MODEL to enable vector retrieval."
        )
    try:
        response = httpx.post(
            f"{settings.llm_base_url.rstrip('/')}/embeddings",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json={"model": settings.embedding_model, "input": texts},
            timeout=90,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("Embedding request failed: %s", exc)
        raise _provider_error(exc, "embedding") from exc
    payload = response.json()
    vectors = [item["embedding"] for item in sorted(payload["data"], key=lambda row: row["index"])]
    expected = int(settings.embedding_dimensions)
    if vectors and len(vectors[0]) != expected:
        raise AIProviderError(
            f"EMBEDDING_MODEL returns {len(vectors[0])}-number vectors but EMBEDDING_DIMENSIONS is {expected}. "
            f"Set EMBEDDING_DIMENSIONS={len(vectors[0])} (or pick a {expected}-dimension model)."
        )
    return vectors
