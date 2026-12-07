
import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from neo4j.exceptions import DriverError, Neo4jError
from postgrest.exceptions import APIError
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from storage3.exceptions import StorageException

from app.core.config import settings
from app.db.session import engine
from app.services.graph import get_driver
from app.services.storage import _client

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready():
    dependencies = {}

    # PostgreSQL
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        dependencies["postgresql"] = "ok"
    except SQLAlchemyError:
        dependencies["postgresql"] = "error"

    # Redis
    redis_client = None
    try:
        redis_client = Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        redis_client.ping()
        dependencies["redis"] = "ok"
    except (RedisError, OSError, ValueError):
        dependencies["redis"] = "error"
    finally:
        if redis_client is not None:
            redis_client.close()

    # Neo4j
    try:
        with get_driver() as driver:
            driver.verify_connectivity()
        dependencies["neo4j"] = "ok"
    except (Neo4jError, DriverError, OSError, ValueError):
        dependencies["neo4j"] = "error"

    # Supabase Auth
    try:
        if not settings.supabase_url or not settings.supabase_anon_key:
            raise ValueError("Supabase Auth configuration is missing")
        response = httpx.get(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/settings",
            headers={"apikey": settings.supabase_anon_key},
            timeout=4.0,
        )
        response.raise_for_status()
        dependencies["supabase_auth"] = "ok"
    except (httpx.HTTPError, ValueError):
        dependencies["supabase_auth"] = "error"

    # Supabase Storage
    try:
        client = _client()
        buckets = client.storage.list_buckets()

        bucket_exists = any(
            (
                bucket.get("name")
                if isinstance(bucket, dict)
                else getattr(bucket, "name", None)
            )
            == settings.supabase_storage_bucket
            for bucket in buckets
        )

        dependencies["supabase_storage"] = (
            "ok" if bucket_exists else "bucket_missing"
        )
    except (StorageException, APIError, httpx.HTTPError, ValueError):
        dependencies["supabase_storage"] = "error"

    all_ready = all(
        status == "ok" for status in dependencies.values()
    )

    return JSONResponse(
        status_code=200 if all_ready else 503,
        content={
            "status": "ready" if all_ready else "not_ready",
            "dependencies": dependencies,
        },
    )
