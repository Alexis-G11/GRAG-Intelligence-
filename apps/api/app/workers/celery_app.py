from celery import Celery
from celery.signals import worker_init

from app.core.config import settings, validate_runtime_configuration
from app.db.session import validate_database_role
from app.services.graph import ensure_graph_schema
from app.services.storage import ensure_bucket


celery_app = Celery(
    "grag_intelligence",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.workers.ingestion"],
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
