from uuid import uuid4

from app.services import graph


class FakeDriver:
    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute_query(self, query, **parameters):
        self.calls.append((query, parameters))
        return [], None, None


def test_vector_retrieval_filters_document_and_chunk_tenant(monkeypatch):
    organisation_id = uuid4()
    driver = FakeDriver()
    monkeypatch.setattr(graph, "get_driver", lambda: driver)

    assert graph.search_graph_chunks(organisation_id, [0.1, 0.2], limit=5) == []

    query, parameters = driver.calls[0]
    assert "d:Document {organisation_id:$organisation_id}" in query
    assert "node.organisation_id=$organisation_id" in query
    assert parameters["organisation_id"] == str(organisation_id)


def test_graph_overview_filters_nodes_and_edges_by_tenant(monkeypatch):
    organisation_id = uuid4()
    driver = FakeDriver()
    monkeypatch.setattr(graph, "get_driver", lambda: driver)

    assert graph.graph_overview(organisation_id) == {"nodes": [], "edges": []}

    assert len(driver.calls) == 2
    for query, parameters in driver.calls:
        assert "$organisation_id" in query
        assert parameters["organisation_id"] == str(organisation_id)


def test_document_graph_deletion_is_tenant_scoped(monkeypatch):
    organisation_id = uuid4()
    driver = FakeDriver()
    monkeypatch.setattr(graph, "get_driver", lambda: driver)

    graph.delete_document_graph(organisation_id, "document-123")

    assert len(driver.calls) == 5
    for query, parameters in driver.calls:
        assert "$organisation_id" in query
        assert parameters["organisation_id"] == str(organisation_id)

    relationship_query, relationship_parameters = driver.calls[0]
    assert "RELATED_TO" in relationship_query
    assert "source_document" in relationship_query
    assert relationship_parameters["document_id"] == "document-123"

    assert "HAS_CHUNK" in driver.calls[1][0]
    assert "Document" in driver.calls[2][0]
    assert "NOT EXISTS" in driver.calls[3][0]
    assert "Chunk" in driver.calls[3][0]
    assert "NOT EXISTS" in driver.calls[4][0]
    assert "Entity" in driver.calls[4][0]


class SeededDriver(FakeDriver):
    def execute_query(self, query, **parameters):
        self.calls.append((query, parameters))
        if "vector_exact" in query:
            row = {
                "chunk_id": "chunk-1", "content": "text", "page_number": 1,
                "document_id": "doc-1", "filename": "a.pdf", "score": 0.9,
                "retrieval_method": "vector_exact",
            }
            return [type("Record", (), {"data": lambda self: dict(row)})()], None, None
        return [], None, None


def test_vector_retrieval_falls_back_to_tenant_scoped_exact_scan(monkeypatch):
    organisation_id = uuid4()
    driver = SeededDriver()
    monkeypatch.setattr(graph, "get_driver", lambda: driver)

    hits = graph.search_graph_chunks(organisation_id, [0.1, 0.2], limit=5)

    assert [hit["chunk_id"] for hit in hits] == ["chunk-1"]
    exact_query, exact_parameters = driver.calls[1]
    assert "vector.similarity.cosine" in exact_query
    assert "d:Document {organisation_id:$organisation_id}" in exact_query
    assert "node.organisation_id=$organisation_id" in exact_query
    assert exact_parameters["organisation_id"] == str(organisation_id)
    for query, parameters in driver.calls:
        assert parameters["organisation_id"] == str(organisation_id)
