import pytest

from app.core import config


@pytest.fixture
def production(monkeypatch):
    values = {
        "app_env": "production",
        "app_debug": False,
        "web_origin": "https://app.example.com",
        "database_url": "postgresql+psycopg://grag_app:x@db.example.com:5432/postgres?sslmode=require",
        "redis_url": "rediss://default:x@redis.example.com:6379",
        "neo4j_uri": "neo4j+s://abc.databases.neo4j.io",
        "neo4j_username": "neo4j",
        "neo4j_password": "x",
        "supabase_url": "https://ref.supabase.co",
        "supabase_anon_key": "anon",
        "supabase_service_role_key": "service",
        "platform_super_admin_email": "owner@example.com",
        "llm_api_key": "key",
        "llm_model": "model",
        "embedding_model": "embedding",
        "llm_base_url": "https://api.openai.com/v1",
        "jwt_secret": "x" * 48,
    }
    for name, value in values.items():
        monkeypatch.setattr(config.settings, name, value)
    return monkeypatch


def test_valid_production_configuration_passes(production):
    config.validate_runtime_configuration()


@pytest.mark.parametrize(
    "redis_url",
    ["redis://red-abc123:6379", "redis://cache.internal:6379", "rediss://redis.example.com:6379"],
)
def test_private_or_tls_redis_is_accepted(production, redis_url):
    production.setattr(config.settings, "redis_url", redis_url)
    config.validate_runtime_configuration()


def test_public_plaintext_redis_is_rejected(production):
    production.setattr(config.settings, "redis_url", "redis://redis.example.com:6379")
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        config.validate_runtime_configuration()
