from neo4j import GraphDatabase
from app.core.config import settings


def get_driver():
    return GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))


def ensure_graph_schema() -> None:
    dimensions = int(settings.embedding_dimensions)
    if dimensions < 1 or dimensions > 65535:
        raise ValueError("Embedding dimensions must be between 1 and 65535")
    with get_driver() as driver:
        driver.execute_query("CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE")
        driver.execute_query("CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE")
        driver.execute_query("CREATE CONSTRAINT entity_key IF NOT EXISTS FOR (e:Entity) REQUIRE e.key IS UNIQUE")
        # Neo4j index options require a literal dimension value, not a Cypher parameter.
        driver.execute_query(
            "CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS FOR (c:Chunk) ON (c.embedding) "
            "OPTIONS {indexConfig: {`vector.dimensions`: " + str(dimensions) + ", `vector.similarity_function`: 'cosine'}}"
        )


def upsert_document_chunks(document: dict, chunks: list[dict]) -> None:
    with get_driver() as driver:
        driver.execute_query(
            "MERGE (d:Document {id: $id}) SET d.filename=$filename, d.checksum=$checksum "
            "WITH d UNWIND $chunks AS item MERGE (c:Chunk {id:item.id}) "
            "SET c.document_id=$id, c.ordinal=item.ordinal, c.page_number=item.page_number, c.content=item.content, c.embedding=item.embedding "
            "MERGE (d)-[:HAS_CHUNK]->(c)",
            id=document["id"], filename=document["filename"], checksum=document["checksum"], chunks=chunks,
        )


def upsert_extracted_knowledge(document_id: str, chunk_id: str, extraction: dict) -> None:
    with get_driver() as driver:
        driver.execute_query(
            "MATCH (d:Document {id:$document_id})-[:HAS_CHUNK]->(c:Chunk {id:$chunk_id}) "
            "UNWIND $entities AS item MERGE (e:Entity {key:item.key}) "
            "ON CREATE SET e.name=item.name, e.type=item.type, e.description=item.description "
            "MERGE (c)-[:MENTIONS]->(e) MERGE (d)-[:CONTAINS_ENTITY]->(e)",
            document_id=document_id, chunk_id=chunk_id, entities=extraction.get("entities", []),
        )
        for relation in extraction.get("relationships", []):
            driver.execute_query(
                "MATCH (a:Entity {key:$source_key}), (b:Entity {key:$target_key}) "
                "MERGE (a)-[r:RELATED_TO {kind:$kind, source_document:$document_id, source_chunk:$chunk_id}]->(b) "
                "SET r.description=$description",
                source_key=relation["source_key"], target_key=relation["target_key"],
                kind=relation["type"], document_id=document_id, chunk_id=chunk_id,
                description=relation.get("description", ""),
            )


def delete_document_graph(document_id: str) -> None:
    """Remove every graph artifact owned by a document without harming shared entities.

    The Document -> Chunk relationship is the source of truth for chunk ownership.
    Relationship records carry source_document so re-indexing cannot leave stale
    cross-document edges behind.
    """
    with get_driver() as driver:
        # Remove only relationships extracted from this document first. The same
        # entity nodes may be referenced by other documents and must be retained.
        driver.execute_query(
            "MATCH ()-[r:RELATED_TO {source_document: $id}]-() DELETE r",
            id=document_id,
        )
        # Delete the document's chunks as well as the document node. DETACH DELETE
        # is required because chunks also point to shared Entity nodes via MENTIONS.
        driver.execute_query(
            "MATCH (d:Document {id: $id})-[:HAS_CHUNK]->(c:Chunk) DETACH DELETE c",
            id=document_id,
        )
        # Newer chunks also carry document_id; this catches chunks if the ownership
        # edge was partially removed by an interrupted/older indexing operation.
        driver.execute_query(
            "MATCH (c:Chunk {document_id: $id}) DETACH DELETE c",
            id=document_id,
        )
        driver.execute_query(
            "MATCH (d:Document {id: $id}) DETACH DELETE d",
            id=document_id,
        )
        # Earlier releases deleted Document nodes without deleting their Chunk
        # nodes. Such chunks have no ownership edge and must not remain in the
        # vector index or graph-expansion paths.
        driver.execute_query(
            "MATCH (c:Chunk) "
            "WHERE NOT EXISTS { MATCH (:Document)-[:HAS_CHUNK]->(c) } "
            "DETACH DELETE c"
        )
        # Prune only entities that have no remaining document/chunk evidence or
        # relationships. Shared knowledge from other documents is preserved.
        driver.execute_query(
            "MATCH (e:Entity) "
            "WHERE NOT EXISTS { MATCH (:Chunk)-[:MENTIONS]->(e) } "
            "AND NOT EXISTS { MATCH (:Document)-[:CONTAINS_ENTITY]->(e) } "
            "AND NOT EXISTS { MATCH (e)-[:RELATED_TO]-() } "
            "DELETE e"
        )


def graph_overview(limit: int = 250) -> dict:
    with get_driver() as driver:
        nodes, _, _ = driver.execute_query(
            "MATCH (n) WHERE n:Entity OR n:Document RETURN elementId(n) AS id, labels(n) AS labels, "
            "coalesce(n.name,n.filename) AS label, coalesce(n.type,'Document') AS type LIMIT $limit", limit=limit)
        edges, _, _ = driver.execute_query(
            "MATCH (a)-[r]->(b) WHERE a:Entity OR a:Document RETURN elementId(a) AS source, "
            "elementId(b) AS target, type(r) AS label LIMIT $limit", limit=limit)
        return {"nodes": [n.data() for n in nodes], "edges": [e.data() for e in edges]}


def search_graph_chunks(query_vector: list[float], limit: int = 8) -> list[dict]:
    with get_driver() as driver:
        records, _, _ = driver.execute_query(
            "CALL db.index.vector.queryNodes('chunk_embedding', $limit, $embedding) "
            "YIELD node, score MATCH (d:Document)-[:HAS_CHUNK]->(node) "
            "RETURN node.id AS chunk_id, node.content AS content, node.page_number AS page_number, "
            "d.id AS document_id, d.filename AS filename, score, 'vector' AS retrieval_method "
            "ORDER BY score DESC",
            limit=limit, embedding=query_vector,
        )
        seed_hits = [record.data() for record in records]
        seed_ids = [hit["chunk_id"] for hit in seed_hits]
        if not seed_ids:
            return []
        expanded, _, _ = driver.execute_query(
            "MATCH (seed:Chunk) WHERE seed.id IN $seed_ids "
            "MATCH (seed)-[:MENTIONS]->(:Entity)-[:RELATED_TO*1..2]-(:Entity)<-[:MENTIONS]-(neighbor:Chunk) "
            "WHERE NOT neighbor.id IN $seed_ids "
            "MATCH (d:Document)-[:HAS_CHUNK]->(neighbor) "
            "RETURN DISTINCT neighbor.id AS chunk_id, neighbor.content AS content, "
            "neighbor.page_number AS page_number, d.id AS document_id, d.filename AS filename, "
            "0.25 AS score, 'graph_expansion' AS retrieval_method LIMIT $limit",
            seed_ids=seed_ids, limit=limit,
        )
        return seed_hits + [record.data() for record in expanded]
