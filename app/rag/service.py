import hashlib
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Any

import redis.asyncio as redis
from qdrant_client import AsyncQdrantClient

from app.config import Settings
from app.rag import smalltalk
from app.rag.llm import (
    build_extractive_answer,
    cited_indices,
    generate_answer,
    llm_configured,
    stream_answer,
)
from ingest.vector_store import VectorStore, collection_for
from ops.embeddings import EmbeddingModel, LexicalReranker, RerankerModel
from ops.metrics import (
    CACHE_HITS,
    CACHE_MISSES,
    CITATIONS,
    LLM_FALLBACK,
    LLM_FIRST_TOKEN,
    LLM_GENERATION_SECONDS,
    LLM_TOKENS,
    NO_ANSWER,
    QUESTIONS,
    REQUEST_LATENCY,
    RETRIEVAL_SCORE,
)

logger = logging.getLogger(__name__)

STOP_WORDS = {"the", "and", "for", "are", "was", "what", "who", "how", "his", "her", "does", "did"}


def _query_cache_key(question: str) -> str:
    normalized = " ".join(question.lower().split()).rstrip("?.! ")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"opsmind:query:{digest}"


def _keyword_boost(query: str, hits: list[dict]) -> list[dict]:
    terms = {t.lower().strip("?,.!") for t in query.split() if len(t) > 2} - STOP_WORDS
    boosted: list[dict] = []
    for hit in hits:
        text = hit.get("text", "").lower()
        overlap = sum(1 for t in terms if t in text)
        hit = dict(hit)
        hit["vector_score"] = float(hit.get("score", 0))
        hit["score"] = hit["vector_score"] + (0.02 * overlap)
        boosted.append(hit)
    boosted.sort(key=lambda h: h["score"], reverse=True)
    return boosted


_REFERRING = re.compile(
    r"\b(he|she|him|his|her|hers|they|them|their|it|its|this|that|these|those|there|same|above)\b", re.IGNORECASE
)
_NOT_FOUND = re.compile(
    r"(no information|not (mentioned|provided|included|specified|stated)|do(es)? not (contain|mention|say)"
    r"|don't know|do not know|cannot (find|determine)|can't (find|determine)|isn't (mentioned|provided))",
    re.IGNORECASE,
)


_BROAD = re.compile(
    r"\b(compare|timeline|overall|end-to-end|across|summari[sz]e|all (of )?the|each|every)\b", re.IGNORECASE
)


def _is_broad(question: str) -> bool:
    return bool(_BROAD.search(question)) or len(question.split()) >= 25


def _context_size(question: str, base: int) -> int:
    """Multi-part questions need facts spread over more chunks than a single lookup does."""
    return base + 3 if _is_broad(question) else base


def _names_subject(question: str) -> bool:
    """A capitalized word after the first ('...has Venkat built...') means the question says who it is about."""
    return any(w[:1].isupper() and w.lower() not in ("i", "i'm") for w in question.split()[1:])


_PERSONAL_PRONOUN = re.compile(r"\b(he|she|him|her|his|hers|they|them|their)\b", re.IGNORECASE)


def _assumption_note(question: str, history: list[dict] | None, chunks: list[dict]) -> str:
    """Say who an unresolved pronoun was taken to mean, rather than silently picking someone."""
    if history or not chunks or not _PERSONAL_PRONOUN.search(question) or _names_subject(question):
        return ""
    return (
        f"_There was no earlier question to tell me who you mean, so I answered about the person in "
        f"**{chunks[0].get('title')}**, the best-matching document. Ask with a name if you meant someone else._\n\n"
    )


def _is_follow_up(question: str) -> bool:
    if len(question.split()) <= 3:
        return True
    return bool(_REFERRING.search(question)) and not _names_subject(question)


def _search_text(question: str, history: list[dict] | None) -> str:
    """Follow-ups like 'where does he work?' need the previous question to find the right document."""
    previous = [t["content"] for t in (history or []) if t.get("role") == "user" and t.get("content")]
    if not previous or not _is_follow_up(question):
        return question
    return f"{previous[-1]} {question}"


def _citations(chunks: list[dict], answer: str) -> list[dict]:
    """Cite what the answer actually used. An answer that says it found nothing cites nothing."""
    used = cited_indices(answer, len(chunks))
    if not used:
        # Only a short refusal cites nothing; a long answer that notes one missing detail still used the excerpts.
        if _NOT_FOUND.search(answer) and len(answer) < 300:
            return []
        used = list(range(1, len(chunks) + 1)) if len(answer) >= 300 else [1]
    return [
        {
            "index": i,
            "title": chunks[i - 1].get("title"),
            "source": chunks[i - 1].get("source"),
            "url": chunks[i - 1].get("url"),
            "chunk_id": chunks[i - 1].get("chunk_id"),
            "score": round(float(chunks[i - 1].get("vector_score", chunks[i - 1].get("score", 0))), 3),
            "snippet": " ".join(chunks[i - 1].get("text", "").split())[:320],
        }
        for i in used
    ]


class RagService:
    def __init__(
        self,
        settings: Settings,
        redis_client: redis.Redis,
        qdrant: AsyncQdrantClient,
        embedder: EmbeddingModel,
        reranker: RerankerModel | None,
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
        QUESTIONS.labels(outcome="declined").inc()
        REQUEST_LATENCY.labels(stage="total").observe(time.perf_counter() - t0)
        return {
            "answer": "I couldn't find that in the uploaded documents, so I'd rather not guess. "
            "Try rephrasing with specific terms, or upload a document that covers it in the "
            "**Documents** tab.",
            "citations": [],
            "model": "none",
            "cache_hit": False,
            "top_score": round(top_score, 3),
        }

    async def _smalltalk(self, kind: str, t0: float) -> dict[str, Any]:
        QUESTIONS.labels(outcome="smalltalk").inc()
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

    async def _retrieve(
        self, question: str, source: str | None, history: list[dict] | None, t0: float, use_cache: bool = True
    ) -> tuple[dict[str, Any] | None, list[dict], float]:
        """Return (final_result, chunks, top_score). final_result is set when no LLM call is needed."""
        kind = smalltalk.classify(question)
        if kind:
            return await self._smalltalk(kind, t0), [], 0.0

        if not history and use_cache:
            cached = await self.redis.get(_query_cache_key(question))
            if cached:
                CACHE_HITS.inc()
                QUESTIONS.labels(outcome="cache").inc()
                REQUEST_LATENCY.labels(stage="cache").observe(time.perf_counter() - t0)
                payload = json.loads(cached)
                payload["cache_hit"] = True
                payload["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                return payload, [], 0.0
            CACHE_MISSES.inc()

        chunks, top_score = await self.search(_search_text(question, history), question, source)
        if not chunks:
            return self._no_answer(top_score, t0), [], top_score
        return None, chunks, top_score

    async def search(self, search_text: str, question: str, source: str | None = None) -> tuple[list[dict], float]:
        """Embed, vector-search, rerank and gate on relevance. Returns ([], top_score) when nothing is relevant."""
        embed_t = time.perf_counter()
        vector = await self.embedder.embed_query(search_text)
        REQUEST_LATENCY.labels(stage="embed").observe(time.perf_counter() - embed_t)

        search_t = time.perf_counter()
        hits = await self.store.search(vector, self.settings.retrieval_top_k, source=source)
        hits = _keyword_boost(search_text, hits)
        REQUEST_LATENCY.labels(stage="search").observe(time.perf_counter() - search_t)

        top_score = hits[0]["score"] if hits else 0.0
        RETRIEVAL_SCORE.observe(top_score)
        if not hits or top_score < self.settings.retrieval_score_threshold:
            return [], top_score

        if self.reranker is not None:
            rerank_t = time.perf_counter()
            texts = [h["text"] for h in hits]
            scores = await self.reranker.rerank(search_text, texts)
            for hit, score in zip(hits, scores, strict=False):
                hit["rerank_score"] = score
            hits.sort(key=lambda h: h.get("rerank_score", h["score"]), reverse=True)
            REQUEST_LATENCY.labels(stage="rerank").observe(time.perf_counter() - rerank_t)

        if isinstance(self.reranker, LexicalReranker):
            # Lexical scores are the share of question terms found in a chunk (0..1).
            hits = [h for h in hits if h.get("rerank_score", 0.0) >= self.settings.min_lexical_relevance]
            if not hits:
                return [], top_score
        elif self.reranker is None:
            # Give the LLM every reasonably related chunk; it picks what answers the question.
            floor = self.settings.retrieval_score_threshold - self.settings.context_slack
            hits = [h for h in hits if h["vector_score"] >= floor]

        return hits[: _context_size(question, self.settings.rerank_top_k)], top_score

    async def _finish(
        self, question: str, history: list[dict] | None, chunks: list[dict], answer: str,
        model: str, top_score: float, t0: float,
    ) -> dict[str, Any]:
        result = {
            "answer": answer,
            "citations": _citations(chunks, answer),
            "model": model,
            "cache_hit": False,
            "top_score": round(top_score, 3),
        }
        REQUEST_LATENCY.labels(stage="total").observe(time.perf_counter() - t0)
        QUESTIONS.labels(outcome="extractive" if model == "extractive" else "llm").inc()
        CITATIONS.observe(len(result["citations"]))
        await self._cache(question, history, result)
        result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return result

    @staticmethod
    def _relevant_history(question: str, history: list[dict] | None) -> list[dict] | None:
        """Standalone questions ignore the chat so far, which also lets them be served from cache."""
        return history if history and _is_follow_up(question) else None

    async def _cache(self, question: str, history: list[dict] | None, result: dict) -> None:
        if not history:
            await self.redis.set(
                _query_cache_key(question), json.dumps(result), ex=self.settings.redis_query_ttl_seconds
            )

    async def query(
        self, question: str, source: str | None = None, history: list[dict] | None = None, use_cache: bool = True
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        history = self._relevant_history(question, history)
        final, chunks, top_score = await self._retrieve(question, source, history, t0, use_cache)
        if final is not None:
            return final

        llm_t = time.perf_counter()
        answer, model, fallback_reason = await generate_answer(self.settings, question, chunks, history)
        if fallback_reason:
            LLM_FALLBACK.labels(reason=fallback_reason).inc()
        REQUEST_LATENCY.labels(stage="llm").observe(time.perf_counter() - llm_t)
        answer = _assumption_note(question, history, chunks) + answer

        return await self._finish(question, history, chunks, answer, model, top_score, t0)

    async def stream_query(
        self, question: str, source: str | None = None, history: list[dict] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield {"type": "token", "text": ...} events, then {"type": "done", "result": {...}}."""
        t0 = time.perf_counter()
        history = self._relevant_history(question, history)
        final, chunks, top_score = await self._retrieve(question, source, history, t0)
        if final is not None:
            yield {"type": "done", "result": final}
            return

        llm_t = time.perf_counter()
        model = f"llm:{self.settings.llm_model}"
        note = _assumption_note(question, history, chunks)
        if note:
            yield {"type": "token", "text": note}
        parts: list[str] = []
        if llm_configured(self.settings):
            try:
                async for piece in stream_answer(self.settings, question, chunks, history):
                    if not parts:
                        first_token_t = time.perf_counter()
                        LLM_FIRST_TOKEN.observe(first_token_t - llm_t)
                    LLM_TOKENS.inc()
                    parts.append(piece)
                    yield {"type": "token", "text": piece}
                if parts:
                    LLM_GENERATION_SECONDS.inc(time.perf_counter() - first_token_t)
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM stream failed, using extractive answer: %s", exc)
                LLM_FALLBACK.labels(reason="llm_error").inc()
                parts, model = [], "extractive"
        else:
            LLM_FALLBACK.labels(reason="llm_not_configured").inc()
            model = "extractive"
        answer = "".join(parts).strip()
        if not re.search(r"\w", answer):
            if parts:
                LLM_FALLBACK.labels(reason="empty_answer").inc()
                model = "extractive"
            answer = build_extractive_answer(question, chunks)
            yield {"type": "replace", "text": note + answer}
        answer = note + answer
        REQUEST_LATENCY.labels(stage="llm").observe(time.perf_counter() - llm_t)

        result = await self._finish(question, history, chunks, answer, model, top_score, t0)
        yield {"type": "done", "result": result}