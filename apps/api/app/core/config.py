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

@lru_cache
def get_settings() -> Settings:
    return Settings()

settings = get_settings()
