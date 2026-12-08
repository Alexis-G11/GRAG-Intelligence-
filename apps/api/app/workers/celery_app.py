import logging

from celery import Celery
from celery.signals import worker_init, worker_ready

from app.core.config import settings, validate_runtime_configuration
from app.db.session import validate_database_role
from app.services.graph import ensure_graph_schema
from app.services.storage import ensure_bucket

celery_app = Celery(
    "grag",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    broker_connection_retry_on_startup=True,
)



@worker_init.connect
def validate_worker_environment(**_kwargs) -> None:
    validate_runtime_configuration()
    validate_database_role()
    ensure_bucket()
    ensure_graph_schema()


@worker_ready.connect
def requeue_documents_left_waiting(**_kwargs) -> None:
    # Documents whose upload could not reach the queue are picked up automatically
    # once a worker is running, so nobody has to press "Reindex".
    from app.services.ingestion_dispatch import requeue_stuck_documents

    try:
        count = requeue_stuck_documents()
        if count:
            logging.getLogger(__name__).info("Re-queued %s document(s) that were waiting for the worker.", count)
    except Exception:
        logging.getLogger(__name__).exception("Could not re-queue waiting documents")


# Register tasks on this app (imported last to avoid a circular import).
import app.workers.ingestion  # noqa: F401
