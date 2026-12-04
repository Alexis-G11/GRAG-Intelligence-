from neo4j import GraphDatabase
from app.core.config import settings


def get_driver():
    return GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))


def ensure_graph_schema() -> None:
    with get_driver() as driver:
        driver.execute_query("CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE")
        driver.execute_query("CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE")
        driver.execute_query("CREATE CONSTRAINT entity_key IF NOT EXISTS FOR (e:Entity) REQUIRE e.key IS UNIQUE")


def upsert_document_chunks(document: dict, chunks: list[dict]) -> None:
    with get_driver() as driver:
        driver.execute_query(
            "MERGE (d:Document {id: $id}) SET d.filename=$filename, d.checksum=$checksum "
            "WITH d UNWIND $chunks AS item MERGE (c:Chunk {id:item.id}) "
            "SET c.ordinal=item.ordinal, c.page_number=item.page_number, c.content=item.content "
            "MERGE (d)-[:HAS_CHUNK]->(c)",
            id=document["id"], filename=document["filename"], checksum=document["checksum"], chunks=chunks,
        )


def delete_document_graph(document_id: str) -> None:
    with get_driver() as driver:
        driver.execute_query("MATCH (d:Document {id:$id}) DETACH DELETE d", id=document_id)
