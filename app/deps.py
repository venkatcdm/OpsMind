from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as redis
from fastapi import FastAPI, Request
from qdrant_client import AsyncQdrantClient

from app.config import Settings, get_settings


class AppState:
    def __init__(self) -> None:
        self.redis: redis.Redis | None = None
        self.qdrant: AsyncQdrantClient | None = None
        self.settings: Settings = get_settings()


def get_app_state(request: Request) -> AppState:
    return request.app.state.opsmind


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[dict[str, Any], None]:
    state = AppState()
    settings = state.settings

    state.redis = redis.from_url(settings.redis_url, decode_responses=True)
    state.qdrant = AsyncQdrantClient(url=settings.qdrant_url)

    app.state.opsmind = state

    yield {}

    if state.redis is not None:
        await state.redis.aclose()
    if state.qdrant is not None:
        await state.qdrant.close()