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

    assert len(driver.calls) == 2
    first_query, parameters = driver.calls[0]
    assert "organisation_id:$organisation_id" in first_query
    assert parameters == {
        "id": "document-123",
        "organisation_id": str(organisation_id),
    }
    assert "MATCH (e:Entity {organisation_id:$organisation_id})" in driver.calls[1][0]
