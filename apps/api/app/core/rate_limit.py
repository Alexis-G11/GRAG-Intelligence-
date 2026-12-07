import hashlib
import ipaddress

from fastapi import HTTPException, Request, status
from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = max(1, retry_after)
        super().__init__("Too many requests")


class RateLimitUnavailable(Exception):
    """Raised when auth throttling cannot safely reach Redis."""


_INCREMENT_WITH_EXPIRY = """
local count = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if count == 1 or ttl < 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
    ttl = tonumber(ARGV[1])
end
return {count, ttl}
"""


def _counter_key(scope: str, identity: str) -> str:
    digest = hashlib.sha256(identity.strip().casefold().encode("utf-8")).hexdigest()
    return f"grag:{settings.app_env}:auth-rate:{scope}:{digest}"


def consume_rate_limit(
    *,
    scope: str,
    identity: str,
    max_requests: int,
    window_seconds: int,
) -> None:
    """Atomically consume a fixed-window counter in Redis.

    The identifier is hashed before it is used as a key, avoiding raw email
    addresses, refresh tokens, and client IPs in Redis key names.
    """
    client = None
    try:
        client = Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        count, ttl = client.eval(
            _INCREMENT_WITH_EXPIRY,
            1,
            _counter_key(scope, identity),
            window_seconds,
        )
        if int(count) > max_requests:
            raise RateLimitExceeded(int(ttl))
    except RateLimitExceeded:
        raise
    except RedisError as exc:
        # Authentication routes fail closed rather than silently disabling
        # brute-force protection when the shared counter store is unavailable.
        raise RateLimitUnavailable from exc
    finally:
        if client is not None:
            try:
                client.close()
            except RedisError:
                pass


def enforce_auth_rate_limits(
    request: Request,
    *,
    action: str,
    identity: str | None = None,
) -> None:
    """Apply per-client and optional per-identity limits to auth endpoints."""
    # Render's public web-service ingress is fronted by Cloudflare. Prefer the
    # single-address CF-Connecting-IP header supplied by that edge rather than
    # X-Forwarded-For, whose chain can contain caller-supplied values.
    forwarded_ip = request.headers.get("cf-connecting-ip", "").strip()
    try:
        client_ip = str(ipaddress.ip_address(forwarded_ip)) if forwarded_ip else ""
    except ValueError:
        client_ip = ""
    if not client_ip:
        client_ip = request.client.host if request.client else "unknown"

    limits = {
        "login": (60, 900, 10, 900),
        "register": (8, 3600, 4, 3600),
        "verify-email": (30, 900, 8, 900),
        "refresh": (60, 900, 30, 900),
    }
    if action not in limits:
        raise ValueError(f"Unsupported authentication rate-limit action: {action}")

    ip_limit, ip_window, identity_limit, identity_window = limits[action]
    consume_rate_limit(
        scope=f"{action}:ip",
        identity=client_ip,
        max_requests=ip_limit,
        window_seconds=ip_window,
    )
    if identity:
        consume_rate_limit(
            scope=f"{action}:identity",
            identity=identity,
            max_requests=identity_limit,
            window_seconds=identity_window,
        )


def apply_auth_rate_limit(
    request: Request,
    *,
    action: str,
    identity: str | None = None,
) -> None:
    try:
        enforce_auth_rate_limits(request, action=action, identity=identity)
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication requests. Please try again later.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except RateLimitUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is temporarily unavailable. Please try again shortly.",
            headers={"Retry-After": "5"},
        ) from exc


def enforce_rate_limit(scope: str, identifier: str, limit: int, window_seconds: int) -> None:
    """Backward-compatible limiter for organisation-scoped legacy routes."""
    try:
        consume_rate_limit(
            scope=f"legacy:{scope}",
            identity=identifier,
            max_requests=limit,
            window_seconds=window_seconds,
        )
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Please wait before trying again.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except RateLimitUnavailable as exc:
        if settings.app_env.strip().lower() == "production":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Security controls are temporarily unavailable. Please try again shortly.",
                headers={"Retry-After": "5"},
            ) from exc
