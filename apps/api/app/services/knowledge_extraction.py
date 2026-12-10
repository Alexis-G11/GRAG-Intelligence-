import re
from typing import Any

from app.core.config import settings
from app.services.llm import AIProviderError, chat_json

ENTITY_SYSTEM = """Extract factual entities and relationships from this passage. Return JSON with entities [{name,type,description}] and relationships [{source,target,type,description}]. Include only explicit supported facts. Do not invent facts or infer unstated relationships."""


def canonical_entity_key(name: str, entity_type: str) -> str:
    normal = re.sub(r"[^a-z0-9]+", " ", name.casefold()).strip()
    return f"{entity_type.casefold().strip()}::{normal}"


def extract_entities_and_relations(text: str) -> dict[str, Any]:
    try:
        result = chat_json(
            ENTITY_SYSTEM, text[:12000], model=settings.extraction_model or None, background=True
        )
    except AIProviderError as exc:
        # A mistyped or unavailable EXTRACTION_MODEL falls back to the main model.
        if not settings.extraction_model or not any(code in str(exc) for code in ("HTTP 400", "HTTP 404")):
            raise
        result = chat_json(ENTITY_SYSTEM, text[:12000], background=True)
    entities = []
    lookup = {}
    for item in result.get("entities", []):
        name = str(item.get("name", "")).strip()
        kind = str(item.get("type", "Concept")).strip()[:80]
        if not name:
            continue
        key = canonical_entity_key(name, kind)
        lookup[name.casefold()] = key
        if not any(entity["key"] == key for entity in entities):
            entities.append(
                {
                    "key": key,
                    "name": name[:240],
                    "type": kind,
                    "description": str(item.get("description", ""))[:1200],
                }
            )
    relationships = []
    for item in result.get("relationships", []):
        source = str(item.get("source", "")).strip()
        target = str(item.get("target", "")).strip()
        relation = str(item.get("type", "RELATED_TO")).strip().upper()
        source_key = lookup.get(source.casefold())
        target_key = lookup.get(target.casefold())
        if source_key and target_key and source_key != target_key:
            relationships.append(
                {
                    "source_key": source_key,
                    "target_key": target_key,
                    "type": re.sub(r"[^A-Z0-9_]+", "_", relation)[:80],
                    "description": str(item.get("description", ""))[:1000],
                }
            )
    return {"entities": entities, "relationships": relationships}
