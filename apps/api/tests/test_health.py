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


from app.api import health


class FakeConnection:
    def __init__(self, fail=False):
        self.fail = fail

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def execute(self, _statement):
        if self.fail:
            raise RuntimeError("database unavailable")


class FakeRedis:
    def __init__(self, fail=False):
        self.fail = fail

    def ping(self):
        if self.fail:
            raise ConnectionError("redis unavailable")

    def close(self):
        pass


class FakeDriver:
    def __init__(self, fail=False):
        self.fail = fail

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def verify_connectivity(self):
        if self.fail:
            raise ConnectionError("neo4j unavailable")


class FakeSupabaseStorage:
    def __init__(self, bucket_name):
        self.bucket_name = bucket_name

    def list_buckets(self):
        return [{"name": self.bucket_name}]


class FakeSupabaseClient:
    def __init__(self, bucket_name):
        self.storage = FakeSupabaseStorage(bucket_name)


class FakeAuthResponse:
    def raise_for_status(self):
        return None


def configure_ready(monkeypatch, *, db_fail=False, redis_fail=False, neo4j_fail=False, auth_fail=False, bucket_exists=True):
    class FakeEngine:
        def connect(self):
            return FakeConnection(db_fail)

    monkeypatch.setattr(health, "engine", FakeEngine())
    monkeypatch.setattr(health.Redis, "from_url", lambda *_args, **_kwargs: FakeRedis(redis_fail))
    monkeypatch.setattr(health, "get_driver", lambda: FakeDriver(neo4j_fail))
    monkeypatch.setattr(
        health.httpx,
        "get",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(health.httpx.ConnectError("auth unavailable"))
        if auth_fail else FakeAuthResponse(),
    )
    bucket_name = health.settings.supabase_storage_bucket if bucket_exists else "different-bucket"
    monkeypatch.setattr(health, "_client", lambda: FakeSupabaseClient(bucket_name))
    monkeypatch.setattr(health.settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(health.settings, "supabase_anon_key", "test-anon-key")


def test_ready_succeeds_when_all_dependencies_are_available(monkeypatch):
    configure_ready(monkeypatch)

    response = health.ready()

    assert response.status_code == 200
    assert response.body
    assert b'"status":"ready"' in response.body


def test_ready_returns_503_when_a_dependency_is_unavailable(monkeypatch):
    configure_ready(monkeypatch, redis_fail=True)

    response = health.ready()

    assert response.status_code == 503
    assert b'"redis":"error"' in response.body


def test_ready_reports_missing_supabase_storage_bucket(monkeypatch):
    configure_ready(monkeypatch, bucket_exists=False)

    response = health.ready()

    assert response.status_code == 503
    assert b'"supabase_storage":"bucket_missing"' in response.body
