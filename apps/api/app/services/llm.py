import json
from typing import Any

import httpx

from app.core.config import settings


class LLMNotConfigured(RuntimeError):
    pass


def chat_json(system_prompt: str, user_prompt: str) -> dict[str, Any]:
    if not settings.llm_api_key or not settings.llm_model:
        raise LLMNotConfigured(
            "Configure LLM_API_KEY and LLM_MODEL to enable automatic knowledge extraction and answer generation."
        )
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
    data = response.json()
    return json.loads(data["choices"][0]["message"]["content"])


def create_embeddings(texts: list[str]) -> list[list[float]]:
    if not settings.llm_api_key or not settings.embedding_model:
        raise LLMNotConfigured(
            "Configure LLM_API_KEY and EMBEDDING_MODEL to enable vector retrieval."
        )
    response = httpx.post(
        f"{settings.llm_base_url.rstrip('/')}/embeddings",
        headers={"Authorization": f"Bearer {settings.llm_api_key}"},
        json={"model": settings.embedding_model, "input": texts},
        timeout=90,
    )
    response.raise_for_status()
    payload = response.json()
    return [item["embedding"] for item in sorted(payload["data"], key=lambda row: row["index"])]
