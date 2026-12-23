"""API-key authentication and Redis-backed rate limiting, used as route dependencies."""

import hashlib
import hmac
import logging
import time

from fastapi import HTTPException, Request, status

from app.config import get_settings
from ops.metrics import AUTH_FAILURES, RATE_LIMITED

logger = logging.getLogger(__name__)


def key_matches(provided: str | None, valid: set[str]) -> bool:
    if not provided:
        return False
    return any(hmac.compare_digest(provided, k) for k in valid)


def client_identity(request: Request) -> str:
    """Rate-limit per API key when present, else per client IP. Keys are hashed, never stored."""
    key = request.headers.get("x-api-key")
    if key:
        return "key:" + hashlib.sha256(key.encode()).hexdigest()[:16]
    return "ip:" + (request.client.host if request.client else "unknown")


async def require_api_key(request: Request) -> None:
    valid = get_settings().api_key_set
    if not valid:
        return
    if not key_matches(request.headers.get("x-api-key"), valid):
        AUTH_FAILURES.inc()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key (send it in the X-API-Key header)",
        )


async def allow_request(redis_client, identity: str, limit: int, window_s: int = 60) -> bool:
    """Fixed-window counter in Redis, so the limit holds across API replicas."""
    bucket = int(time.time() // window_s)
    key = f"opsmind:ratelimit:{identity}:{bucket}"
    count = await redis_client.incr(key)
    if count == 1:
        await redis_client.expire(key, window_s * 2)
    return count <= limit


async def rate_limit(request: Request) -> None:
    limit = get_settings().rate_limit_per_minute
    redis_client = getattr(request.app.state.opsmind, "redis", None)
    if limit <= 0 or redis_client is None:
        return
    try:
        allowed = await allow_request(redis_client, client_identity(request), limit)
    except Exception:  # noqa: BLE001 — never block traffic because Redis is down
        logger.warning("rate limiter unavailable; allowing request")
        return
    if not allowed:
        RATE_LIMITED.inc()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded ({limit} requests per minute)",
            headers={"Retry-After": "60"},
        )