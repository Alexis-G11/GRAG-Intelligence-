from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)

def test_root() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["status"] == "running"

def test_health() -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


import asyncio

from fastapi.responses import JSONResponse
from app.api import health


class _FakeRedis:
    def __init__(self, fail=False):
        self.fail = fail

    def ping(self):
        if self.fail:
            raise ConnectionError("redis unavailable")

    def close(self):
        pass


class _FakeDriver:
    def __init__(self, fail=False):
        self.fail = fail

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def verify_connectivity(self):
        if self.fail:
            raise ConnectionError("neo4j unavailable")


class _FakeDatabase:
    def __init__(self, fail=False):
        self.fail = fail

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def execute(self, _statement):
        if self.fail:
            raise ConnectionError("database unavailable")


def _configure_readiness(monkeypatch, *, database_fail=False, redis_fail=False, neo4j_fail=False):
    monkeypatch.setattr(health, "SessionLocal", lambda: _FakeDatabase(database_fail))
    monkeypatch.setattr(
        health.Redis,
        "from_url",
        lambda *_args, **_kwargs: _FakeRedis(redis_fail),
    )
    monkeypatch.setattr(health, "get_driver", lambda: _FakeDriver(neo4j_fail))


def test_ready_succeeds_when_all_dependencies_are_available(monkeypatch):
    _configure_readiness(monkeypatch)

    response = asyncio.run(health.ready())

    assert response == {
        "status": "ready",
        "dependencies": {"database": "ok", "redis": "ok", "neo4j": "ok"},
    }


def test_ready_returns_503_when_a_dependency_is_unavailable(monkeypatch):
    _configure_readiness(monkeypatch, redis_fail=True)

    response = asyncio.run(health.ready())

    assert isinstance(response, JSONResponse)
    assert response.status_code == 503
