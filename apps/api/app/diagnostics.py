"""Check the AI provider, knowledge graph and worker queue without printing secrets.

Run inside the API container:  docker compose exec api python -m app.diagnostics
"""
import time
from urllib.parse import urlparse

from app.core.config import settings


def _line(ok: bool, name: str, detail: str) -> bool:
    print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")
    return ok


def check_ai() -> bool:
    from app.services.llm import chat_json, create_embeddings, describe_ai_error

    from app.services.llm import _base_url

    host = urlparse(_base_url()).hostname or _base_url()
    print(
        f"AI provider: {settings.llm_provider} ({host}) | chat model: {settings.llm_model or '(not set)'} | "
        f"embedding model: {settings.embedding_model or '(not set)'} | "
        f"EMBEDDING_DIMENSIONS={settings.embedding_dimensions} | "
        f"API key set: {'yes' if settings.llm_api_key else 'no'}"
    )
    ok = True
    try:
        vector = create_embeddings(["GRAG diagnostics"])[0]
        _line(True, "Embeddings", f"{len(vector)} dimensions")
    except Exception as exc:
        ok = _line(False, "Embeddings", describe_ai_error(exc))
    try:
        started = time.monotonic()
        result = chat_json('Reply with JSON {"ok": true}.', "ping")
        _line(True, "Chat model", f"answered {result} in {time.monotonic() - started:.1f}s")
    except Exception as exc:
        ok = _line(False, "Chat model", describe_ai_error(exc))
    if settings.extraction_model:
        try:
            started = time.monotonic()
            chat_json('Reply with JSON {"ok": true}.', "ping", model=settings.extraction_model)
            _line(True, "Extraction model", f"{settings.extraction_model} answered in {time.monotonic() - started:.1f}s")
        except Exception as exc:
            _line(False, "Extraction model", f"{settings.extraction_model}: {describe_ai_error(exc)} (the chat model is used instead)")
    return ok


def check_graph() -> bool:
    try:
        from app.services.graph import ensure_graph_schema, get_driver

        ensure_graph_schema()
        with get_driver() as driver:
            records, _, _ = driver.execute_query(
                "SHOW INDEXES YIELD name, options WHERE name = 'chunk_embedding' RETURN options"
            )
        dims = (records[0]["options"].get("indexConfig") or {}).get("vector.dimensions") if records else None
        return _line(True, "Knowledge graph", f"vector index ready ({dims} dimensions)")
    except Exception as exc:
        return _line(False, "Knowledge graph", str(exc)[:300])


def check_queue() -> bool:
    try:
        from app.workers.celery_app import celery_app

        replies = celery_app.control.inspect(timeout=3).ping() or {}
        if not replies:
            return _line(False, "Worker queue", "Redis is reachable but no worker answered; check `docker compose logs worker`")
        return _line(True, "Worker queue", f"{len(replies)} worker(s) answering")
    except Exception as exc:
        return _line(False, "Worker queue", str(exc)[:300])


def main() -> int:
    results = [check_queue(), check_graph(), check_ai()]
    print("All checks passed." if all(results) else "Some checks failed; see FAIL lines above.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
