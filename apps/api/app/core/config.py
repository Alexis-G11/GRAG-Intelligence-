from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "GRAG Intelligence"
    app_env: str = "development"
    app_debug: bool = False
    web_origin: str = "http://localhost:5173"
    database_url: str = "postgresql+psycopg://grag:grag@localhost:5432/grag"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_username: str = "neo4j"
    neo4j_password: str = "password"
    redis_url: str = "redis://localhost:6379/0"
    s3_endpoint_url: str = "http://localhost:9000"
    s3_bucket: str = "grag-documents"
    s3_access_key: str = "minio"
    s3_secret_key: str = "change-me"
    s3_region: str = "us-east-1"
    max_upload_bytes: int = 30 * 1024 * 1024
    jwt_secret: str = "replace-this-development-secret-before-deployment"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 20
    refresh_token_days: int = 14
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


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
