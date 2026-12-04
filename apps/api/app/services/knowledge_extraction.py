import re
from typing import Any

from app.services.llm import chat_json

ENTITY_SYSTEM = """You extract factual entities and relationships from a supplied document passage. Return JSON only with keys entities and relationships. entities is an array of objects {name,type,description}. relationships is an array of objects {source,target,type,description}. Only include explicit, supported facts. Do not infer missing facts. Keep entity names concise and preserve dates, organisations, people, products, locations, policies and concepts when relevant."""


def canonical_entity_key(name: str, entity_type: str) -> str:
    normal = re.sub(r"[^a-z0-9]+", " ", name.casefold()).strip()
    return f"{entity_type.casefold().strip()}::{normal}"


def extract_entities_and_relations(text: str) -> dict[str, Any]:
    result = chat_json(ENTITY_SYSTEM, text[:12000])
    entities = []
    seen = set()
    for item in result.get("entities", []):
        name = str(item.get("name", "")).strip()
        kind = str(item.get("type", "Concept")).strip()[:80]
        if not name:
            continue
        key = canonical_entity_key(name, kind)
        if key not in seen:
            seen.add(key)
            entities.append({"key": key, "name": name[:240], "type": kind, "description": str(item.get("description", ""))[:1200]})
    relationships = []
    for item in result.get("relationships", []):
        source = str(item.get("source", "")).strip()
        target = str(item.get("target", "")).strip()
        relation = str(item.get("type", "RELATED_TO")).strip().upper()
        if source and target and canonical_entity_key(source, "Concept") != canonical_entity_key(target, "Concept"):
            relationships.append({"source": source[:240], "target": target[:240], "type": re.sub(r"[^A-Z0-9_]+", "_", relation)[:80], "description": str(item.get("description", ""))[:1000]})
    return {"entities": entities, "relationships": relationships}
