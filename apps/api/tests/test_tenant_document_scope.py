from uuid import uuid4

from app.models import Document, IngestionJob
from app.services.documents import create_document, get_document, list_documents


class FakeResult:
    def __init__(self, rows=None, scalar=None):
        self.rows = rows or []
        self.scalar_value = scalar

    def all(self):
        return self.rows


class FakeDb:
    def __init__(self):
        self.added = []
        self.statements = []
        self.document = None

    def scalar(self, statement):
        self.statements.append(statement)
        return None

    def scalars(self, statement):
        self.statements.append(statement)
        return FakeResult([self.document] if self.document else [])

    def add(self, item):
        self.added.append(item)
        if isinstance(item, Document):
            self.document = item

    def flush(self):
        return None

    def commit(self):
        return None

    def refresh(self, _item):
        return None


def test_create_document_assigns_same_organisation_to_document_and_job():
    db = FakeDb()
    organisation_id = uuid4()
    document = create_document(
        db,
        organisation_id=organisation_id,
        filename="report.pdf",
        content_type="application/pdf",
        storage_key=f"organisations/{organisation_id}/originals/report.pdf",
        checksum="a" * 64,
        size_bytes=100,
    )

    job = next(item for item in db.added if isinstance(item, IngestionJob))
    assert document.organisation_id == organisation_id
    assert job.organisation_id == organisation_id
    assert job.document_id == document.id


def test_document_listing_query_is_scoped_to_organisation():
    db = FakeDb()
    organisation_id = uuid4()

    list_documents(db, organisation_id)

    sql = str(db.statements[0])
    assert "documents.organisation_id" in sql
    assert str(organisation_id) not in sql  # tenant id is bound as a parameter


def test_document_lookup_query_requires_document_and_organisation():
    db = FakeDb()
    organisation_id = uuid4()
    document_id = uuid4()

    get_document(db, organisation_id, document_id)

    sql = str(db.statements[0])
    assert "documents.organisation_id" in sql
    assert "documents.id" in sql
