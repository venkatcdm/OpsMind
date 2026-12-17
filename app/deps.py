import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as redis
from fastapi import FastAPI, Request
from qdrant_client import AsyncQdrantClient

from app.config import Settings, get_settings
from app.rag.service import RagService
from ingest.connectors.seed import SeedConnector
from ingest.pipeline import IngestPipeline
from ops.embeddings import EmbeddingModel, RerankerModel, get_embedder, get_reranker

logger = logging.getLogger(__name__)


class AppState:
    def __init__(self) -> None:
        self.redis: redis.Redis | None = None
        self.qdrant: AsyncQdrantClient | None = None
        self.settings: Settings = get_settings()
        self.embedder: EmbeddingModel | None = None
        self.reranker: RerankerModel | None = None
        self.ingest: IngestPipeline | None = None
        self.rag: RagService | None = None


def get_app_state(request: Request) -> AppState:
    return request.app.state.opsmind


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[dict[str, Any], None]:
    state = AppState()
    settings = state.settings

    state.redis = redis.from_url(settings.redis_url, decode_responses=True)
    state.qdrant = AsyncQdrantClient(
        url=settings.qdrant_url,
        timeout=30.0,
        check_compatibility=False,
    )
    app.state.opsmind = state

    if not settings.test_mode:
        # auto: try HF models, fall back if blocked; hashing/lexical: skip HF entirely
        state.embedder = get_embedder(
            settings.embedding_model,
            force_hashing=settings.embedding_backend == "hashing",
        )
        state.reranker = get_reranker(
            settings.reranker_model,
            force_lexical=settings.reranker_backend == "lexical",
        )
        state.ingest = IngestPipeline(settings, state.redis, state.qdrant, state.embedder)
        state.rag = RagService(settings, state.redis, state.qdrant, state.embedder, state.reranker)
        await state.ingest.ensure_ready()
        await state.rag.clear_query_cache()

        if settings.seed_on_startup:
            connector = SeedConnector(settings.seed_runbooks_dir)
            result = await state.ingest.sync_connector(connector)
            await state.ingest.record_sync("seed", result)
            logger.info("seed ingest on startup: %s", result)

    yield {}

    if state.redis is not None:
        await state.redis.aclose()
    if state.qdrant is not None:
        await state.qdrant.close()