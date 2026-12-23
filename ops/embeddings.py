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

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([text]))[0]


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

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([_default_query_prefix(self.model_name) + text]))[0]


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


def _default_query_prefix(model: str) -> str:
    """Retrieval models trained with a query instruction score far worse without it."""
    name = model.lower()
    if "mxbai-embed" in name or "bge-" in name:
        return "Represent this sentence for searching relevant passages: "
    if "nomic-embed" in name:
        return "search_query: "
    if "e5" in name:
        return "query: "
    return ""


class OpenAICompatibleEmbedding:
    """Embeddings from any OpenAI-compatible /embeddings endpoint (Docker Model Runner, Ollama, OpenAI)."""

    def __init__(self, base_url: str, model: str, api_key: str | None = None,
                 timeout: float = 60.0, batch_size: int = 32, query_prefix: str | None = None) -> None:
        import httpx

        self.model_name = model
        self.query_prefix = query_prefix if query_prefix is not None else _default_query_prefix(model)
        self._url = base_url.rstrip("/") + "/embeddings"
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.AsyncClient(timeout=timeout, headers=headers)
        self._batch_size = batch_size
        self._dim: int | None = None

    @property
    def vector_size(self) -> int:
        if self._dim is None:
            raise RuntimeError("call probe() before using the embedder")
        return self._dim

    async def probe(self) -> None:
        self._dim = len((await self.embed_texts(["dimension probe"]))[0])

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([self.query_prefix + text]))[0]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for i in range(0, len(texts), self._batch_size):
            batch = texts[i : i + self._batch_size]
            response = await self._client.post(self._url, json={"model": self.model_name, "input": batch})
            response.raise_for_status()
            data = sorted(response.json()["data"], key=lambda d: d["index"])
            for item in data:
                vec = np.asarray(item["embedding"], dtype=np.float32)
                norm = float(np.linalg.norm(vec))
                vectors.append((vec / norm if norm > 0 else vec).tolist())
        return vectors


# Public aliases used by the rest of the app
EmbeddingModel = HashingEmbeddingModel | SentenceTransformerEmbedding | OpenAICompatibleEmbedding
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
def get_reranker(model_name: str, force_lexical: bool = False, disabled: bool = False) -> RerankerModel | None:
    if disabled:
        return None
    if force_lexical:
        return LexicalReranker()
    loaded = _try_cross_encoder(model_name)
    if loaded is not None:
        return loaded
    return LexicalReranker()