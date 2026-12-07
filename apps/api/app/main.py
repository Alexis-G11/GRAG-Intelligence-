from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis

from app.api.assistant import router as assistant_router
from app.api.auth import router as auth_router
from app.api.collections import router as collections_router
from app.api.documents import router as documents_router
from app.api.graph import router as graph_router
from app.api.health import router as health_router
from app.api.ingestion import router as ingestion_router
from app.api.organisations import router as organisations_router
from app.api.platform import router as platform_router
from app.core.config import settings, validate_runtime_configuration
from app.db.session import validate_database_role
from app.services.bootstrap import ensure_bootstrap_admin
from app.services.graph import ensure_graph_schema
from app.services.storage import ensure_bucket


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_runtime_configuration()
    validate_database_role()
    if settings.app_env.strip().lower() == "production":
        redis_client = Redis.from_url(settings.redis_url, socket_connect_timeout=3, socket_timeout=3)
        try:
            redis_client.ping()
        finally:
            redis_client.close()
    # Verify object storage before accepting uploads.
    ensure_bucket()
    ensure_graph_schema()

    # Create the first administrator if one does not already exist.
    ensure_bootstrap_admin()

    yield


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Private, self-hosted GraphRAG document intelligence API",
    lifespan=lifespan,
    telemetry={"logs": False},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.web_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Organisation-ID", "X-GRAG-Session"],
)

for router in (
    health_router,
    auth_router,
    collections_router,
    documents_router,
    ingestion_router,
    organisations_router,
    platform_router,
    assistant_router,
    graph_router,
):
    app.include_router(router, prefix="/api/v1")


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "name": settings.app_name,
        "status": "running",
        "docs": "/docs",
    }
