"""Embedding + rerank models.

Uses sentence-transformers when Hugging Face is reachable; otherwise falls back to
a local hashing embedder so corporate firewalls still allow the full RAG flow.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from functools import lru_cache

import numpy as np

logger = logging.getLogger(__name__)

_TOKEN = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


class HashingEmbeddingModel:
    """Deterministic bag-of-words hashing embeddings (no network / GPU)."""

    def __init__(self, dim: int = 384) -> None:
        self._dim = dim

    @property
    def vector_size(self) -> int:
        return self._dim

    def embed_sync(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            vec = np.zeros(self._dim, dtype=np.float32)
            toks = _tokens(text)
            if not toks:
                out.append(vec.tolist())
                continue
            for tok in toks:
                digest = hashlib.md5(tok.encode("utf-8")).hexdigest()
                idx = int(digest[:8], 16) % self._dim
                sign = 1.0 if int(digest[8:10], 16) % 2 == 0 else -1.0
                vec[idx] += sign
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec /= norm
            out.append(vec.tolist())
        return out

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.embed_sync, texts)


_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "do", "does", "for",
    "from", "how", "i", "if", "in", "is", "it", "me", "my", "of", "on", "or", "our",
    "should", "so", "that", "the", "their", "there", "this", "to", "us", "was", "we",
    "what", "when", "where", "which", "who", "why", "will", "with", "you", "your",
}


def _stem(token: str) -> str:
    return token[:-1] if len(token) > 3 and token.endswith("s") else token


def content_terms(text: str) -> set[str]:
    """Meaningful, lightly stemmed words — used for relevance and sentence picking."""
    return {_stem(t) for t in _tokens(text) if t not in _STOPWORDS}


class LexicalReranker:
    """Share of meaningful question words found in each chunk (no network)."""

    def rerank_sync(self, query: str, texts: list[str]) -> list[float]:
        q = content_terms(query)
        scores: list[float] = []
        for text in texts:
            t = content_terms(text)
            if not q or not t:
                scores.append(0.0)
                continue
            scores.append(len(q & t) / len(q))
        return scores

    async def rerank(self, query: str, texts: list[str]) -> list[float]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.rerank_sync, query, texts)


class SentenceTransformerEmbedding:
    def __init__(self, model_name: str) -> None:
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self._model = SentenceTransformer(model_name)
        self._dim = int(self._model.get_sentence_embedding_dimension())

    @property
    def vector_size(self) -> int:
        return self._dim

    def embed_sync(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return vectors.tolist()

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.embed_sync, texts)


class CrossEncoderReranker:
    def __init__(self, model_name: str) -> None:
        from sentence_transformers import CrossEncoder

        self.model_name = model_name
        self._model = CrossEncoder(model_name)

    def rerank_sync(self, query: str, texts: list[str]) -> list[float]:
        pairs = [(query, text) for text in texts]
        scores = self._model.predict(pairs)
        return [float(s) for s in scores]

    async def rerank(self, query: str, texts: list[str]) -> list[float]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.rerank_sync, query, texts)


# Public aliases used by the rest of the app
EmbeddingModel = HashingEmbeddingModel | SentenceTransformerEmbedding
RerankerModel = LexicalReranker | CrossEncoderReranker


def _try_sentence_transformer(model_name: str) -> SentenceTransformerEmbedding | None:
    try:
        return SentenceTransformerEmbedding(model_name)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Could not load sentence-transformers model %s (%s). "
            "Using local hashing embeddings (corporate firewall / offline).",
            model_name,
            exc,
        )
        return None


def _try_cross_encoder(model_name: str) -> CrossEncoderReranker | None:
    try:
        return CrossEncoderReranker(model_name)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Could not load cross-encoder %s (%s). Using lexical reranker.",
            model_name,
            exc,
        )
        return None


@lru_cache
def get_embedder(model_name: str, force_hashing: bool = False) -> EmbeddingModel:
    if force_hashing:
        return HashingEmbeddingModel()
    loaded = _try_sentence_transformer(model_name)
    if loaded is not None:
        return loaded
    return HashingEmbeddingModel()


@lru_cache
def get_reranker(model_name: str, force_lexical: bool = False) -> RerankerModel:
    if force_lexical:
        return LexicalReranker()
    loaded = _try_cross_encoder(model_name)
    if loaded is not None:
        return loaded
    return LexicalReranker()