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


def test_delete_document_graph_removes_owned_data_and_prunes_orphans(monkeypatch):
    driver = FakeDriver()
    monkeypatch.setattr(graph, "get_driver", lambda: driver)

    graph.delete_document_graph("document-123")

    assert len(driver.queries) == 6
    assert "RELATED_TO" in driver.queries[0][0]
    assert driver.queries[0][1] == {"id": "document-123"}
    assert "HAS_CHUNK" in driver.queries[1][0]
    assert "document_id" in driver.queries[2][0]
    assert "Document {id: $id}" in driver.queries[3][0]
    assert "NOT EXISTS" in driver.queries[4][0]
    assert "Chunk" in driver.queries[4][0]
    assert "HAS_CHUNK" in driver.queries[4][0]
    assert "NOT EXISTS" in driver.queries[5][0]
