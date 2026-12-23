import hashlib
import json
import logging
import time
from typing import Any

import redis.asyncio as redis
from qdrant_client import AsyncQdrantClient

from app.config import Settings
from app.rag import smalltalk
from app.rag.llm import generate_answer
from ingest.vector_store import VectorStore, collection_for
from ops.embeddings import EmbeddingModel, LexicalReranker, RerankerModel
from ops.metrics import (
    CACHE_HITS,
    CACHE_MISSES,
    LLM_FALLBACK,
    NO_ANSWER,
    REQUEST_LATENCY,
    RETRIEVAL_SCORE,
)

logger = logging.getLogger(__name__)


def _query_cache_key(question: str) -> str:
    digest = hashlib.sha256(question.strip().lower().encode("utf-8")).hexdigest()
    return f"opsmind:query:{digest}"


def _keyword_boost(query: str, hits: list[dict]) -> list[dict]:
    terms = {t.lower() for t in query.split() if len(t) > 2}
    boosted: list[dict] = []
    for hit in hits:
        text = hit.get("text", "").lower()
        overlap = sum(1 for t in terms if t in text)
        hit = dict(hit)
        hit["vector_score"] = float(hit.get("score", 0))
        hit["score"] = hit["vector_score"] + (0.05 * overlap)
        boosted.append(hit)
    boosted.sort(key=lambda h: h["score"], reverse=True)
    return boosted


class RagService:
    def __init__(
        self,
        settings: Settings,
        redis_client: redis.Redis,
        qdrant: AsyncQdrantClient,
        embedder: EmbeddingModel,
        reranker: RerankerModel,
    ) -> None:
        self.settings = settings
        self.redis = redis_client
        self.embedder = embedder
        self.reranker = reranker
        self.store = VectorStore(
            qdrant, collection_for(settings.qdrant_collection, embedder), embedder.vector_size
        )

    def _no_answer(self, top_score: float, t0: float) -> dict[str, Any]:
        NO_ANSWER.inc()
        REQUEST_LATENCY.labels(stage="total").observe(time.perf_counter() - t0)
        return {
            "answer": "I couldn't find that in the uploaded documents, so I'd rather not guess. "
            "Try rephrasing with specific terms, or upload a document that covers it in the "
            "**Knowledge base** tab.",
            "citations": [],
            "model": "none",
            "cache_hit": False,
            "top_score": top_score,
        }

    async def _smalltalk(self, kind: str, t0: float) -> dict[str, Any]:
        titles = await self.store.list_titles()
        REQUEST_LATENCY.labels(stage="smalltalk").observe(time.perf_counter() - t0)
        return {
            "answer": smalltalk.reply(kind, titles),
            "citations": [],
            "model": "smalltalk",
            "cache_hit": False,
            "top_score": None,
        }

    async def clear_query_cache(self) -> int:
        removed = 0
        async for key in self.redis.scan_iter(match="opsmind:query:*"):
            await self.redis.delete(key)
            removed += 1
        return removed

    async def query(self, question: str, source: str | None = None) -> dict[str, Any]:
        t0 = time.perf_counter()
        kind = smalltalk.classify(question)
        if kind:
            return await self._smalltalk(kind, t0)

        cached = await self.redis.get(_query_cache_key(question))
        if cached:
            CACHE_HITS.inc()
            REQUEST_LATENCY.labels(stage="cache").observe(time.perf_counter() - t0)
            payload = json.loads(cached)
            payload["cache_hit"] = True
            return payload

        CACHE_MISSES.inc()

        embed_t = time.perf_counter()
        vector = (await self.embedder.embed_texts([question]))[0]
        REQUEST_LATENCY.labels(stage="embed").observe(time.perf_counter() - embed_t)

        search_t = time.perf_counter()
        hits = await self.store.search(vector, self.settings.retrieval_top_k, source=source)
        hits = _keyword_boost(question, hits)
        REQUEST_LATENCY.labels(stage="search").observe(time.perf_counter() - search_t)

        top_score = hits[0]["score"] if hits else 0.0
        RETRIEVAL_SCORE.observe(top_score)

        if not hits or top_score < self.settings.retrieval_score_threshold:
            return self._no_answer(top_score, t0)

        if self.reranker is not None:
            rerank_t = time.perf_counter()
            texts = [h["text"] for h in hits[: self.settings.retrieval_top_k]]
            scores = await self.reranker.rerank(question, texts)
            for hit, score in zip(hits[: len(scores)], scores, strict=False):
                hit["rerank_score"] = score
            hits.sort(key=lambda h: h.get("rerank_score", h["score"]), reverse=True)
            REQUEST_LATENCY.labels(stage="rerank").observe(time.perf_counter() - rerank_t)

        # Lexical scores are the share of question terms found in a chunk (0..1);
        # cross-encoder scores use a different scale, so only gate on lexical.
        if isinstance(self.reranker, LexicalReranker):
            min_rel = self.settings.min_lexical_relevance
            hits = [h for h in hits if h.get("rerank_score", 0.0) >= min_rel]
            if not hits:
                return self._no_answer(top_score, t0)
        elif self.reranker is None:
            best = max(h["vector_score"] for h in hits)
            floor = max(self.settings.retrieval_score_threshold, best - self.settings.relevance_margin)
            hits = [h for h in hits if h["vector_score"] >= floor]
        top_chunks = hits[: self.settings.rerank_top_k]

        llm_t = time.perf_counter()
        answer, model, fallback_reason = await generate_answer(self.settings, question, top_chunks)
        if fallback_reason:
            LLM_FALLBACK.labels(reason=fallback_reason).inc()
        REQUEST_LATENCY.labels(stage="llm").observe(time.perf_counter() - llm_t)

        citations = [
            {
                "index": i,
                "title": c.get("title"),
                "source": c.get("source"),
                "url": c.get("url"),
                "chunk_id": c.get("chunk_id"),
                "score": c.get("rerank_score", c.get("score")),
            }
            for i, c in enumerate(top_chunks, start=1)
        ]

        result = {
            "answer": answer,
            "citations": citations,
            "model": model,
            "cache_hit": False,
            "top_score": top_score,
        }
        await self.redis.set(
            _query_cache_key(question),
            json.dumps(result),
            ex=self.settings.redis_query_ttl_seconds,
        )
        REQUEST_LATENCY.labels(stage="total").observe(time.perf_counter() - t0)
        return result