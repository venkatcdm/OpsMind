from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.deps import lifespan
from app.main import app


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with lifespan(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac