import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as redis
from fastapi import FastAPI, Request
from qdrant_client import AsyncQdrantClient

from app.config import Settings, get_settings
from app.rag.agent import AgentService
from app.rag.service import RagService
from evals.dynamic import EvalRunner
from ingest.connectors.seed import SeedConnector
from ingest.pipeline import IngestPipeline
from ops.embeddings import (
    EmbeddingModel,
    OpenAICompatibleEmbedding,
    RerankerModel,
    get_embedder,
    get_reranker,
)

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
        self.agent: AgentService | None = None
        self.evals: EvalRunner | None = None


def get_app_state(request: Request) -> AppState:
    return request.app.state.opsmind


async def _build_embedder(settings: Settings) -> EmbeddingModel:
    """openai: remote OpenAI-compatible endpoint; hashing: offline; auto: HF model, else hashing."""
    if settings.embedding_backend == "openai":
        embedder = OpenAICompatibleEmbedding(
            settings.embedding_base_url or settings.llm_base_url,
            settings.embedding_model,
            api_key=settings.embedding_api_key,
        )
        try:
            await embedder.probe()
            logger.info("embeddings: %s (%d dims)", settings.embedding_model, embedder.vector_size)
            return embedder
        except Exception as exc:  # noqa: BLE001
            logger.warning("embedding endpoint unavailable (%s); using hashing embeddings", exc)
            return get_embedder(settings.embedding_model, force_hashing=True)
    return get_embedder(
        settings.embedding_model,
        force_hashing=settings.embedding_backend == "hashing",
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[dict[str, Any], None]:
    state = AppState()
    settings = state.settings
    if settings.hf_api_token:
        # sentence-transformers and the HF hub read these; the token is never logged.
        os.environ.setdefault("HF_TOKEN", settings.hf_api_token)
        os.environ.setdefault("HUGGING_FACE_HUB_TOKEN", settings.hf_api_token)

    state.redis = redis.from_url(settings.redis_url, decode_responses=True)
    state.qdrant = AsyncQdrantClient(
        url=settings.qdrant_url,
        timeout=30.0,
        check_compatibility=False,
    )
    app.state.opsmind = state

    if not settings.test_mode:
        state.embedder = await _build_embedder(settings)
        state.reranker = get_reranker(
            settings.reranker_model,
            force_lexical=settings.reranker_backend == "lexical",
            disabled=settings.reranker_backend == "none",
        )
        state.ingest = IngestPipeline(settings, state.redis, state.qdrant, state.embedder)
        state.rag = RagService(settings, state.redis, state.qdrant, state.embedder, state.reranker)
        state.agent = AgentService(state.rag)
        state.evals = EvalRunner(state.rag, state.agent)
        await state.ingest.ensure_ready()
        await state.rag.clear_query_cache()

        if settings.seed_on_startup:
            connector = SeedConnector(settings.seed_runbooks_dir)
            result = await state.ingest.sync_connector(connector)
            await state.ingest.record_sync("seed", result)
            logger.info("seed ingest on startup: %s", result)

    yield {}

    if state.evals is not None:
        await state.evals.shutdown()
    if state.redis is not None:
        await state.redis.aclose()
    if state.qdrant is not None:
        await state.qdrant.close()