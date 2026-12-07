import pytest
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core import rate_limit


class FakeRedis:
    result = [1, 60]
    error = None
    closed = False

    @classmethod
    def from_url(cls, *_args, **_kwargs):
        return cls()

    def eval(self, *_args):
        if self.error:
            raise self.error
        return self.result

    def close(self):
        type(self).closed = True


def test_rate_limit_allows_requests_under_limit(monkeypatch):
    FakeRedis.result = [3, 60]
    FakeRedis.error = None
    monkeypatch.setattr(rate_limit, "Redis", FakeRedis)
    rate_limit.enforce_rate_limit("test", "user@example.com", limit=5, window_seconds=60)
    assert FakeRedis.closed


def test_rate_limit_rejects_requests_over_limit(monkeypatch):
    FakeRedis.result = [6, 42]
    FakeRedis.error = None
    monkeypatch.setattr(rate_limit, "Redis", FakeRedis)
    with pytest.raises(HTTPException) as error:
        rate_limit.enforce_rate_limit("test", "user@example.com", limit=5, window_seconds=60)
    assert error.value.status_code == 429
    assert error.value.headers["Retry-After"] == "42"


def test_rate_limit_fails_closed_in_production(monkeypatch):
    FakeRedis.error = RedisConnectionError("redis unavailable")
    monkeypatch.setattr(rate_limit, "Redis", FakeRedis)
    monkeypatch.setattr(rate_limit.settings, "app_env", "production")
    with pytest.raises(HTTPException) as error:
        rate_limit.enforce_rate_limit("test", "user@example.com", limit=5, window_seconds=60)
    assert error.value.status_code == 503
    assert FakeRedis.closed
