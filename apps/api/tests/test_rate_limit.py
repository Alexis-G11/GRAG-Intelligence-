import hashlib

import pytest
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError

from app.core import rate_limit


class FakeRedis:
    def __init__(self, result=(1, 60), error=None):
        self.result = result
        self.error = error
        self.calls = []
        self.closed = False

    def eval(self, script, key_count, key, window_seconds):
        self.calls.append((script, key_count, key, window_seconds))
        if self.error:
            raise self.error
        return self.result

    def close(self):
        self.closed = True


def test_consume_rate_limit_hashes_identity_and_closes_client(monkeypatch):
    redis = FakeRedis(result=(1, 60))
    monkeypatch.setattr(rate_limit.Redis, "from_url", lambda *_args, **_kwargs: redis)

    rate_limit.consume_rate_limit(
        scope="login:identity",
        identity="User@example.com",
        max_requests=5,
        window_seconds=60,
    )

    _, key_count, key, window = redis.calls[0]
    expected_digest = hashlib.sha256(b"user@example.com").hexdigest()
    assert key_count == 1
    assert key.endswith(expected_digest)
    assert "User@example.com" not in key
    assert window == 60
    assert redis.closed


def test_consume_rate_limit_raises_after_threshold(monkeypatch):
    redis = FakeRedis(result=(6, 23))
    monkeypatch.setattr(rate_limit.Redis, "from_url", lambda *_args, **_kwargs: redis)

    with pytest.raises(rate_limit.RateLimitExceeded) as error:
        rate_limit.consume_rate_limit(
            scope="login:identity",
            identity="user@example.com",
            max_requests=5,
            window_seconds=60,
        )

    assert error.value.retry_after == 23
    assert redis.closed


def test_consume_rate_limit_fails_closed_when_redis_is_unavailable(monkeypatch):
    redis = FakeRedis(error=RedisError("connection unavailable"))
    monkeypatch.setattr(rate_limit.Redis, "from_url", lambda *_args, **_kwargs: redis)

    with pytest.raises(rate_limit.RateLimitUnavailable):
        rate_limit.consume_rate_limit(
            scope="login:ip",
            identity="192.0.2.10",
            max_requests=60,
            window_seconds=900,
        )

    assert redis.closed


def test_api_rate_limit_returns_429_and_retry_after(monkeypatch):
    def exceed(_request, **_kwargs):
        raise rate_limit.RateLimitExceeded(17)

    monkeypatch.setattr(rate_limit, "enforce_auth_rate_limits", exceed)

    from starlette.requests import Request
    request = Request({"type": "http", "client": ("192.0.2.10", 1234)})

    with pytest.raises(HTTPException) as error:
        rate_limit.apply_auth_rate_limit(request, action="login", identity="user@example.com")

    assert error.value.status_code == 429
    assert error.value.headers["Retry-After"] == "17"


def test_api_rate_limit_returns_503_when_redis_is_unavailable(monkeypatch):
    def unavailable(_request, **_kwargs):
        raise rate_limit.RateLimitUnavailable

    monkeypatch.setattr(rate_limit, "enforce_auth_rate_limits", unavailable)

    from starlette.requests import Request
    request = Request({"type": "http", "client": ("192.0.2.10", 1234)})

    with pytest.raises(HTTPException) as error:
        rate_limit.apply_auth_rate_limit(request, action="login", identity="user@example.com")

    assert error.value.status_code == 503



def test_enforce_auth_rate_limits_uses_cloudflare_client_ip(monkeypatch):
    from starlette.requests import Request

    captured = []
    monkeypatch.setattr(
        rate_limit,
        "consume_rate_limit",
        lambda **kwargs: captured.append(kwargs),
    )
    request = Request({
        "type": "http",
        "client": ("10.0.0.2", 1234),
        "headers": [(b"cf-connecting-ip", b"203.0.113.9")],
    })

    rate_limit.enforce_auth_rate_limits(request, action="login")

    assert captured[0]["identity"] == "203.0.113.9"


def test_enforce_auth_rate_limits_falls_back_to_direct_client_without_edge_header(monkeypatch):
    from starlette.requests import Request

    captured = []
    monkeypatch.setattr(
        rate_limit,
        "consume_rate_limit",
        lambda **kwargs: captured.append(kwargs),
    )
    request = Request({
        "type": "http",
        "headers": [],
        "client": ("192.0.2.22", 1234),
    })

    rate_limit.enforce_auth_rate_limits(request, action="login")

    assert captured[0]["identity"] == "192.0.2.22"


class LegacyFakeRedis:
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
    LegacyFakeRedis.result = [3, 60]
    LegacyFakeRedis.error = None
    monkeypatch.setattr(rate_limit, "Redis", LegacyFakeRedis)
    rate_limit.enforce_rate_limit("test", "user@example.com", limit=5, window_seconds=60)
    assert LegacyFakeRedis.closed


def test_rate_limit_rejects_requests_over_limit(monkeypatch):
    LegacyFakeRedis.result = [6, 42]
    LegacyFakeRedis.error = None
    monkeypatch.setattr(rate_limit, "Redis", LegacyFakeRedis)
    with pytest.raises(HTTPException) as error:
        rate_limit.enforce_rate_limit("test", "user@example.com", limit=5, window_seconds=60)
    assert error.value.status_code == 429
    assert error.value.headers["Retry-After"] == "42"


def test_rate_limit_fails_closed_in_production(monkeypatch):
    LegacyFakeRedis.error = RedisConnectionError("redis unavailable")
    monkeypatch.setattr(rate_limit, "Redis", LegacyFakeRedis)
    monkeypatch.setattr(rate_limit.settings, "app_env", "production")
    with pytest.raises(HTTPException) as error:
        rate_limit.enforce_rate_limit("test", "user@example.com", limit=5, window_seconds=60)
    assert error.value.status_code == 503
    assert LegacyFakeRedis.closed
