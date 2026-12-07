from uuid import UUID

from app.services import graph


class FakeDriver:
    def __init__(self):
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def execute_query(self, query, **parameters):
        self.queries.append((query, parameters))


def test_delete_document_graph_cleans_only_the_requested_tenant(monkeypatch):
    driver = FakeDriver()
    monkeypatch.setattr(graph, "get_driver", lambda: driver)
    organisation_id = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")

    graph.delete_document_graph(organisation_id, "document-123")

    assert len(driver.queries) == 5
    assert all(
        params.get("organisation_id") == str(organisation_id)
        for _query, params in driver.queries
    )
    assert "RELATED_TO" in driver.queries[0][0]
    assert "source_document" in driver.queries[0][0]
    assert "HAS_CHUNK" in driver.queries[1][0]
    assert "Document" in driver.queries[2][0]
    assert "NOT EXISTS" in driver.queries[3][0]
    assert "Chunk" in driver.queries[3][0]
    assert "NOT EXISTS" in driver.queries[4][0]
    assert "Entity" in driver.queries[4][0]
