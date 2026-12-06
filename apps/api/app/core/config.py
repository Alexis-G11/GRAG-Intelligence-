from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Resolve the repository-root .env independently of the process working directory.
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[4] / ".env",
        extra="ignore",
    )

    app_name: str = "GRAG Intelligence"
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
    embedding_model: str = ""
    embedding_dimensions: int = 1536
    ocr_enabled: bool = True
    bootstrap_admin_email: str = ""
    bootstrap_admin_name: str = "System Administrator"
    bootstrap_admin_password: str = ""
    platform_super_admin_email: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
