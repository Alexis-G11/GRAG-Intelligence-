from uuid import UUID

from neo4j import GraphDatabase

from app.core.config import settings


def get_driver():
    return GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password)
    )


def _reconcile_vector_index_dimensions(driver, dimensions: int) -> None:
    """Rebuild the vector index when EMBEDDING_DIMENSIONS changed and nothing is indexed yet."""
    records, _, _ = driver.execute_query(
        "SHOW INDEXES YIELD name, options WHERE name = 'chunk_embedding' RETURN options"
    )
    if not records:
        return
    config = (records[0]["options"] or {}).get("indexConfig") or {}
    current = config.get("vector.dimensions")
    if current is None or int(current) == dimensions:
        return
    counted, _, _ = driver.execute_query(
        "MATCH (c:Chunk) WHERE c.embedding IS NOT NULL RETURN count(c) AS total"
    )
    if counted and counted[0]["total"]:
        raise RuntimeError(
            f"The knowledge graph was indexed with {current}-dimension embeddings but "
            f"EMBEDDING_DIMENSIONS is {dimensions}. Set EMBEDDING_DIMENSIONS back to {current}, "
            "or reindex after clearing the graph."
        )
    driver.execute_query("DROP INDEX chunk_embedding IF EXISTS")


def ensure_graph_schema() -> None:
    dimensions = int(settings.embedding_dimensions)
    if dimensions < 1 or dimensions > 65535:
        raise ValueError("Embedding dimensions must be between 1 and 65535")
    with get_driver() as driver:
        driver.execute_query(
            "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE"
        )
        driver.execute_query(
            "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE"
        )
        driver.execute_query(
            "CREATE CONSTRAINT entity_key IF NOT EXISTS FOR (e:Entity) REQUIRE e.key IS UNIQUE"
        )
        _reconcile_vector_index_dimensions(driver, dimensions)
        driver.execute_query(
            "CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS FOR (c:Chunk) ON (c.embedding) "
            "OPTIONS {indexConfig: {`vector.dimensions`: "
            + str(dimensions)
            + ", `vector.similarity_function`: 'cosine'}}"
        )


def upsert_document_chunks(organisation_id: UUID, document: dict, chunks: list[dict]) -> None:
    tenant_id = str(organisation_id)
    with get_driver() as driver:
        driver.execute_query(
            "MERGE (d:Document {id:$id}) "
            "SET d.organisation_id=$organisation_id, d.filename=$filename, d.checksum=$checksum "
            "WITH d UNWIND $chunks AS item "
            "MERGE (c:Chunk {id:item.id}) "
            "SET c.organisation_id=$organisation_id, c.document_id=$id, c.ordinal=item.ordinal, "
            "c.page_number=item.page_number, c.content=item.content, c.embedding=item.embedding "
            "MERGE (d)-[:HAS_CHUNK]->(c)",
            organisation_id=tenant_id,
            id=document["id"],
            filename=document["filename"],
            checksum=document["checksum"],
            chunks=chunks,
        )


def upsert_extracted_knowledge(
    organisation_id: UUID, document_id: str, chunk_id: str, extraction: dict
) -> None:
    tenant_id = str(organisation_id)
    entities = [
        {**item, "key": f"{tenant_id}::{item['key']}"}
        for item in extraction.get("entities", [])
    ]
    relationships = [
        {
            **item,
            "source_key": f"{tenant_id}::{item['source_key']}",
            "target_key": f"{tenant_id}::{item['target_key']}",
        }
        for item in extraction.get("relationships", [])
    ]
    with get_driver() as driver:
        driver.execute_query(
            "MATCH (d:Document {id:$document_id, organisation_id:$organisation_id})"
            "-[:HAS_CHUNK]->(c:Chunk {id:$chunk_id, organisation_id:$organisation_id}) "
            "UNWIND $entities AS item MERGE (e:Entity {key:item.key}) "
            "ON CREATE SET e.name=item.name, e.type=item.type, "
            "e.description=item.description, e.organisation_id=$organisation_id "
            "MERGE (c)-[:MENTIONS]->(e) MERGE (d)-[:CONTAINS_ENTITY]->(e)",
            organisation_id=tenant_id,
            document_id=document_id,
            chunk_id=chunk_id,
            entities=entities,
        )
        for relation in relationships:
            driver.execute_query(
                "MATCH (a:Entity {key:$source_key, organisation_id:$organisation_id}), "
                "(b:Entity {key:$target_key, organisation_id:$organisation_id}) "
                "MERGE (a)-[r:RELATED_TO {kind:$kind, source_document:$document_id, "
                "source_chunk:$chunk_id, organisation_id:$organisation_id}]->(b) "
                "SET r.description=$description",
                organisation_id=tenant_id,
                source_key=relation["source_key"],
                target_key=relation["target_key"],
                kind=relation["type"],
                document_id=document_id,
                chunk_id=chunk_id,
                description=relation.get("description", ""),
            )


def delete_document_graph(organisation_id: UUID, document_id: str) -> None:
    """Delete one organisation's graph data without touching other tenants."""
    tenant_id = str(organisation_id)
    with get_driver() as driver:
        # Relationship edges are stored between shared entity nodes, so remove
        # only edges whose source document and both endpoint tenants match.
        driver.execute_query(
            "MATCH (a:Entity)-[r:RELATED_TO {source_document:$document_id}]->(b:Entity) "
            "WHERE a.organisation_id=$organisation_id AND b.organisation_id=$organisation_id "
            "DELETE r",
            document_id=document_id,
            organisation_id=tenant_id,
        )
        driver.execute_query(
            "MATCH (d:Document {id:$document_id, organisation_id:$organisation_id})"
            "-[:HAS_CHUNK]->(c:Chunk) DETACH DELETE c",
            document_id=document_id,
            organisation_id=tenant_id,
        )
        driver.execute_query(
            "MATCH (d:Document {id:$document_id, organisation_id:$organisation_id}) "
            "DETACH DELETE d",
            document_id=document_id,
            organisation_id=tenant_id,
        )
        # Remove legacy orphan chunks, but strictly within the active tenant.
        driver.execute_query(
            "MATCH (c:Chunk {organisation_id:$organisation_id}) "
            "WHERE NOT EXISTS { MATCH (:Document {organisation_id:$organisation_id})"
            "-[:HAS_CHUNK]->(c) } DETACH DELETE c",
            organisation_id=tenant_id,
        )
        driver.execute_query(
            "MATCH (e:Entity {organisation_id:$organisation_id}) "
            "WHERE NOT EXISTS { MATCH (:Chunk {organisation_id:$organisation_id})"
            "-[:MENTIONS]->(e) } "
            "AND NOT EXISTS { MATCH (:Document {organisation_id:$organisation_id})"
            "-[:CONTAINS_ENTITY]->(e) } "
            "AND NOT EXISTS { MATCH (e)-[:RELATED_TO]-() } "
            "DETACH DELETE e",
            organisation_id=tenant_id,
        )


def graph_overview(organisation_id: UUID, limit: int = 250) -> dict:
    tenant_id = str(organisation_id)
    with get_driver() as driver:
        nodes, _, _ = driver.execute_query(
            "MATCH (n) WHERE (n:Entity OR n:Document) AND n.organisation_id=$organisation_id "
            "RETURN elementId(n) AS id, labels(n) AS labels, "
            "coalesce(n.name,n.filename) AS label, coalesce(n.type,'Document') AS type LIMIT $limit",
            organisation_id=tenant_id,
            limit=limit,
        )
        edges, _, _ = driver.execute_query(
            "MATCH (a)-[r]->(b) WHERE a.organisation_id=$organisation_id "
            "AND b.organisation_id=$organisation_id "
            "RETURN elementId(a) AS source, elementId(b) AS target, type(r) AS label LIMIT $limit",
            organisation_id=tenant_id,
            limit=limit,
        )
        return {"nodes": [n.data() for n in nodes], "edges": [e.data() for e in edges]}


def search_graph_chunks(
    organisation_id: UUID, query_vector: list[float], limit: int = 8
) -> list[dict]:
    tenant_id = str(organisation_id)
    candidate_limit = min(max(limit * 20, 100), 2000)
    with get_driver() as driver:
        records, _, _ = driver.execute_query(
            "CALL db.index.vector.queryNodes('chunk_embedding', $candidate_limit, $embedding) "
            "YIELD node, score "
            "MATCH (d:Document {organisation_id:$organisation_id})-[:HAS_CHUNK]->(node) "
            "WHERE node.organisation_id=$organisation_id "
            "RETURN node.id AS chunk_id, node.content AS content, node.page_number AS page_number, "
            "d.id AS document_id, d.filename AS filename, score, 'vector' AS retrieval_method "
            "ORDER BY score DESC LIMIT $limit",
            candidate_limit=candidate_limit,
            embedding=query_vector,
            organisation_id=tenant_id,
            limit=limit,
        )
        seed_hits = [record.data() for record in records]
        if len(seed_hits) < limit:
            # The vector index is shared by all tenants, so its global top-K can be
            # dominated by other organisations. Fall back to an exact, tenant-scoped
            # similarity scan so a small organisation still gets its own results.
            exact, _, _ = driver.execute_query(
                "MATCH (d:Document {organisation_id:$organisation_id})-[:HAS_CHUNK]->(node:Chunk) "
                "WHERE node.organisation_id=$organisation_id AND node.embedding IS NOT NULL "
                "WITH d, node, vector.similarity.cosine(node.embedding, $embedding) AS score "
                "RETURN node.id AS chunk_id, node.content AS content, node.page_number AS page_number, "
                "d.id AS document_id, d.filename AS filename, score, 'vector_exact' AS retrieval_method "
                "ORDER BY score DESC LIMIT $limit",
                embedding=query_vector,
                organisation_id=tenant_id,
                limit=limit,
            )
            known = {hit["chunk_id"] for hit in seed_hits}
            seed_hits += [
                row for row in (record.data() for record in exact) if row["chunk_id"] not in known
            ]
            seed_hits = sorted(seed_hits, key=lambda row: float(row.get("score") or 0), reverse=True)[:limit]
        seed_ids = [hit["chunk_id"] for hit in seed_hits]
        if not seed_ids:
            return []
        expanded, _, _ = driver.execute_query(
            "MATCH (seed:Chunk) WHERE seed.id IN $seed_ids "
            "AND seed.organisation_id=$organisation_id "
            "MATCH (seed)-[:MENTIONS]->(e:Entity {organisation_id:$organisation_id})"
            "-[:RELATED_TO*1..2]-(other:Entity {organisation_id:$organisation_id})"
            "<-[:MENTIONS]-(neighbor:Chunk {organisation_id:$organisation_id}) "
            "WHERE NOT neighbor.id IN $seed_ids "
            "MATCH (d:Document {organisation_id:$organisation_id})-[:HAS_CHUNK]->(neighbor) "
            "RETURN DISTINCT neighbor.id AS chunk_id, neighbor.content AS content, "
            "neighbor.page_number AS page_number, d.id AS document_id, d.filename AS filename, "
            "0.25 AS score, 'graph_expansion' AS retrieval_method LIMIT $limit",
            organisation_id=tenant_id,
            seed_ids=seed_ids,
            limit=limit,
        )
        return seed_hits + [record.data() for record in expanded]
