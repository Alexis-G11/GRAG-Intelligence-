import hashlib
import logging

from fastapi import HTTPException
from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings

logger = logging.getLogger(__name__)

_RATE_LIMIT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {count, ttl}
"""


def enforce_rate_limit(scope: str, identifier: str, limit: int, window_seconds: int) -> None:
    """Apply an atomic shared Redis fixed-window limit.

    Identifiers are hashed before being used as Redis keys so emails and user IDs
    are not exposed in Redis key listings.
    """
    digest = hashlib.sha256(identifier.strip().lower().encode("utf-8")).hexdigest()
    key = f"grag:rate-limit:{scope}:{digest}"
    client = Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=2,
        socket_timeout=2,
        decode_responses=True,
    )
    try:
        count, ttl = client.eval(_RATE_LIMIT_SCRIPT, 1, key, window_seconds)
    except RedisError as exc:
        logger.exception("Rate-limit storage is unavailable for scope %s", scope)
        if settings.app_env.strip().lower() == "production":
            raise HTTPException(
                status_code=503,
                detail="Security controls are temporarily unavailable. Please try again shortly.",
            ) from exc
        return
    finally:
        client.close()

    if int(count) > limit:
        retry_after = max(int(ttl), 1)
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Please wait before trying again.",
            headers={"Retry-After": str(retry_after)},
        )
