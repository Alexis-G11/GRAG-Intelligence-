from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


_ENV_FILE = next(
    (
        parent / ".env"
        for parent in Path(__file__).resolve().parents
        if (parent / ".env").is_file()
    ),
    None,
)


class Settings(BaseSettings):
    # Find the nearest repository/deployment .env without assuming a fixed container path.
    # str_strip_whitespace: a stray space after a value in .env (for example
    # "EMBEDDING_MODEL=text-embedding-3-small ") must not break provider calls.
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore", str_strip_whitespace=True)

    app_name: str = "GEORAG"
    app_env: str = "development"
    app_debug: bool = False
    web_origin: str = "http://localhost:5173"
    database_url: str = "postgresql+psycopg://grag:grag@localhost:5432/grag"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_username: str = "neo4j"
    neo4j_password: str = "password"
    redis_url: str = "redis://localhost:6379/0"
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_storage_bucket: str = "grag-documents"
    max_upload_bytes: int = 30 * 1024 * 1024
    max_organisation_storage_bytes: int = 5 * 1024 * 1024 * 1024
    jwt_secret: str = "replace-this-development-secret-before-deployment"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 20
    refresh_token_days: int = 14
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_tls: bool = True
    llm_provider: str = "openai-compatible"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = ""
    # Optional faster/cheaper model for entity extraction during ingestion (defaults to LLM_MODEL).
    extraction_model: str = ""
    # How many passages are sent for entity extraction at the same time.
    extraction_concurrency: int = 4
    # Pacing for free AI tiers (0 = no limit). Defaults sit below Gemini's free tier:
    # gemini-embedding-001 allows about 100 requests and 30,000 tokens a minute, and
    # free flash-lite models about 15 requests a minute.
    embedding_requests_per_minute: int = 80
    embedding_tokens_per_minute: int = 24000
    embedding_batch_size: int = 100
    extraction_requests_per_minute: int = 12
    # Gemini reasoning effort: "low" keeps answers fast; "off" sends no thinking setting.
    llm_thinking_level: str = "low"
    embedding_model: str = ""
    embedding_dimensions: int = 1536
    ocr_enabled: bool = True
    platform_super_admin_email: str = ""

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_postgres_driver(cls, value: str) -> str:
        value = str(value)
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+psycopg://", 1)
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

def validate_runtime_configuration() -> None:
    if settings.app_env.strip().lower() != "production":
        return
    required = {
        "SUPABASE_URL": settings.supabase_url,
        "SUPABASE_ANON_KEY": settings.supabase_anon_key,
        "SUPABASE_SERVICE_ROLE_KEY": settings.supabase_service_role_key,
        "PLATFORM_SUPER_ADMIN_EMAIL": settings.platform_super_admin_email,
        "DATABASE_URL": settings.database_url,
        "REDIS_URL": settings.redis_url,
        "NEO4J_URI": settings.neo4j_uri,
        "NEO4J_USERNAME": settings.neo4j_username,
        "NEO4J_PASSWORD": settings.neo4j_password,
        "LLM_API_KEY": settings.llm_api_key,
        "LLM_MODEL": settings.llm_model,
        "EMBEDDING_MODEL": settings.embedding_model,
    }
    missing = [name for name, value in required.items() if not value.strip()]
    if missing:
        raise RuntimeError(
            "Production configuration is incomplete. Set: " + ", ".join(missing)
        )
    if len(settings.jwt_secret) < 32 or settings.jwt_secret == "replace-this-development-secret-before-deployment":
        raise RuntimeError("JWT_SECRET must be a unique random value of at least 32 characters")
    if settings.app_debug:
        raise RuntimeError("APP_DEBUG must be false in production")
    if not settings.supabase_url.startswith("https://"):
        raise RuntimeError("SUPABASE_URL must use HTTPS in production")
    if not settings.web_origin.startswith("https://"):
        raise RuntimeError("WEB_ORIGIN must use HTTPS in production")
    database = urlparse(settings.database_url)
    database_options = parse_qs(database.query)
    if database.scheme != "postgresql+psycopg" or database_options.get("sslmode", [""])[0] not in {"require", "verify-ca", "verify-full"}:
        raise RuntimeError("DATABASE_URL must use the psycopg driver and require TLS in production")
    redis_endpoint = urlparse(settings.redis_url)
    redis_host = redis_endpoint.hostname or ""
    if redis_endpoint.scheme != "rediss" and not (
        redis_endpoint.scheme == "redis"
        and (redis_host.endswith(".internal") or (redis_host and "." not in redis_host))
    ):
        raise RuntimeError(
            "REDIS_URL must use TLS (rediss://), or a provider-private network URL "
            "(a .internal host or a single-label host such as Render's red-xxxx), in production"
        )
    if urlparse(settings.neo4j_uri).scheme not in {"neo4j+s", "bolt+s"}:
        raise RuntimeError("NEO4J_URI must use a TLS-enabled neo4j+s:// or bolt+s:// URI in production")
    if not settings.llm_base_url.startswith("https://"):
        raise RuntimeError("LLM_BASE_URL must use HTTPS in production")
