import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_healthz_always_ok(client: AsyncClient):
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_readyz_with_dependencies(client: AsyncClient):
    """Requires Qdrant and Redis on localhost (docker compose up)."""
    response = await client.get("/readyz")
    body = response.json()
    if response.status_code == 200:
        assert body["status"] == "ok"
        assert body["checks"]["redis"]["ok"] is True
        assert body["checks"]["qdrant"]["ok"] is True
    else:
        assert response.status_code == 503
        assert body["status"] == "degraded"