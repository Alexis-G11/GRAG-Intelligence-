from types import SimpleNamespace
from uuid import uuid4

from app.services import ingestion_dispatch


class FakeDatabase:
    def __init__(self, job=None):
        self.job = job
        self.commits = 0

    def scalar(self, _statement):
        return self.job

    def add(self, job):
        self.job = job

    def commit(self):
        self.commits += 1


def test_dispatch_failure_is_saved_on_document_and_job(monkeypatch):
    organisation_id = uuid4()
    job = SimpleNamespace(stage="queued", error_message=None, organisation_id=organisation_id)
    db = FakeDatabase(job=job)
    document = SimpleNamespace(
        id=uuid4(),
        status="uploaded",
        processing_error=None,
    )

    def fail_dispatch(_document_id, _organisation_id):
        raise ConnectionError("broker unavailable")

    monkeypatch.setattr(ingestion_dispatch, "publish_ingestion", fail_dispatch)

    task_id = ingestion_dispatch.enqueue_document_ingestion(db, document, organisation_id)

    assert task_id is None
    assert document.status == "queued"
    assert document.processing_error == ingestion_dispatch.QUEUE_UNAVAILABLE_MESSAGE
    assert job.stage == "queued"
    assert job.error_message == ingestion_dispatch.QUEUE_UNAVAILABLE_MESSAGE
    assert db.commits >= 2


def test_successful_dispatch_clears_old_queue_error(monkeypatch):
    organisation_id = uuid4()
    job = SimpleNamespace(stage="failed", error_message="previous queue failure", organisation_id=organisation_id)
    db = FakeDatabase(job=job)
    document = SimpleNamespace(
        id=uuid4(),
        status="failed",
        processing_error="previous queue failure",
    )
    monkeypatch.setattr(
        ingestion_dispatch,
        "publish_ingestion",
        lambda _document_id, _organisation_id: "celery-task-123",
    )

    task_id = ingestion_dispatch.enqueue_document_ingestion(db, document, organisation_id)

    assert task_id == "celery-task-123"
    assert document.status == "queued"
    assert document.processing_error is None
    assert job.stage == "queued"
    assert job.error_message is None


def test_dispatch_creates_missing_tenant_job_before_publishing(monkeypatch):
    organisation_id = uuid4()
    db = FakeDatabase()
    document = SimpleNamespace(
        id=uuid4(),
        status="uploaded",
        processing_error=None,
    )
    monkeypatch.setattr(
        ingestion_dispatch,
        "publish_ingestion",
        lambda _document_id, _organisation_id: "celery-task-456",
    )

    task_id = ingestion_dispatch.enqueue_document_ingestion(db, document, organisation_id)

    assert task_id == "celery-task-456"
    assert db.job is not None
    assert db.job.document_id == document.id
    assert db.job.organisation_id == organisation_id
    assert db.job.stage == "queued"


def test_ingestion_task_publishes_to_the_configured_redis_broker():
    # Regression: with @shared_task and no import of the Celery app, the API published
    # to Celery's default broker (amqp://localhost) and every upload stayed queued.
    import app.main  # noqa: F401  (load the API exactly as uvicorn does)
    from app.core.config import settings
    from app.workers.ingestion import ingest_document

    assert ingest_document.app.main == "grag"
    assert ingest_document.app.conf.broker_url == settings.redis_url
    assert ingest_document.name == "app.workers.ingestion.ingest_document"
