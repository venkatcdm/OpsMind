from typing import Any

import redis.asyncio as redis
from fastapi import APIRouter, Request, Response, status
from qdrant_client import AsyncQdrantClient

from app.deps import get_app_state

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: process is running."""
    return {"status": "ok"}


async def _check_redis(client: redis.Redis | None) -> tuple[bool, str | None]:
    if client is None:
        return False, "redis client not initialized"
    try:
        pong = await client.ping()
        if pong is not True:
            return False, "redis ping unexpected response"
        return True, None
    except Exception as exc:  # noqa: BLE001 — surface dependency message in readyz
        return False, str(exc)


async def _check_qdrant(client: AsyncQdrantClient | None) -> tuple[bool, str | None]:
    if client is None:
        return False, "qdrant client not initialized"
    try:
        await client.get_collections()
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


@router.get("/readyz")
async def readyz(request: Request, response: Response) -> dict[str, Any]:
    """Readiness: Qdrant and Redis are reachable."""
    state = get_app_state(request)
    checks: dict[str, dict[str, Any]] = {}

    redis_ok, redis_err = await _check_redis(state.redis)
    checks["redis"] = {"ok": redis_ok, **({"error": redis_err} if redis_err else {})}

    qdrant_ok, qdrant_err = await _check_qdrant(state.qdrant)
    checks["qdrant"] = {"ok": qdrant_ok, **({"error": qdrant_err} if qdrant_err else {})}

    all_ok = redis_ok and qdrant_ok
    if not all_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {"status": "ok" if all_ok else "degraded", "checks": checks}