import re
import uuid
from datetime import datetime

from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qm


def collection_for(base: str, embedder) -> str:
    """Vectors from different models can't share a collection; the offline embedder keeps the base name."""
    model = getattr(embedder, "model_name", None)
    if model is None:
        return base
    slug = re.sub(r"[^a-z0-9]+", "_", model.lower()).strip("_")
    return f"{base}__{slug}"


def _point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


class VectorStore:
    def __init__(self, client: AsyncQdrantClient, collection: str, vector_size: int) -> None:
        self.client = client
        self.collection = collection
        self.vector_size = vector_size

    async def ensure_collection(self) -> None:
        collections = await self.client.get_collections()
        names = {c.name for c in collections.collections}
        if self.collection in names:
            return
        await self.client.create_collection(
            collection_name=self.collection,
            vectors_config=qm.VectorParams(size=self.vector_size, distance=qm.Distance.COSINE),
        )

    async def delete_document_chunks(self, doc_id: str) -> None:
        await self.client.delete(
            collection_name=self.collection,
            points_selector=qm.FilterSelector(
                filter=qm.Filter(must=[qm.FieldCondition(key="doc_id", match=qm.MatchValue(value=doc_id))])
            ),
        )

    async def upsert_chunks(
        self,
        chunks: list[dict],
        embeddings: list[list[float]],
    ) -> int:
        points = []
        for chunk, vector in zip(chunks, embeddings, strict=True):
            updated = chunk["updated_at"]
            if isinstance(updated, datetime):
                updated_s = updated.isoformat()
            else:
                updated_s = str(updated)
            points.append(
                qm.PointStruct(
                    id=_point_id(chunk["chunk_id"]),
                    vector=vector,
                    payload={
                        "chunk_id": chunk["chunk_id"],
                        "doc_id": chunk["doc_id"],
                        "text": chunk["text"],
                        "title": chunk["title"],
                        "source": chunk["source"],
                        "url": chunk["url"],
                        "owner": chunk["owner"],
                        "updated_at": updated_s,
                        "doc_type": chunk["doc_type"],
                        "chunk_index": chunk["chunk_index"],
                    },
                )
            )
        await self.client.upsert(collection_name=self.collection, points=points)
        return len(points)

    async def list_titles(self, limit: int = 2000) -> list[str]:
        try:
            points, _ = await self.client.scroll(
                collection_name=self.collection,
                limit=limit,
                with_payload=["title"],
                with_vectors=False,
            )
        except Exception:  # noqa: BLE001
            return []
        return sorted({p.payload.get("title") for p in points if p.payload and p.payload.get("title")})

    async def all_chunks(self) -> list[dict]:
        chunks: list[dict] = []
        offset = None
        while True:
            points, offset = await self.client.scroll(
                collection_name=self.collection, limit=512, offset=offset, with_payload=True, with_vectors=False
            )
            chunks.extend(dict(p.payload) for p in points if p.payload)
            if offset is None:
                return chunks

    async def list_documents(self) -> list[dict]:
        """One row per document with its chunk count, paging through the whole collection."""
        docs: dict[str, dict] = {}
        offset = None
        while True:
            points, offset = await self.client.scroll(
                collection_name=self.collection,
                limit=512,
                offset=offset,
                with_payload=["doc_id", "title", "source", "url", "updated_at"],
                with_vectors=False,
            )
            for p in points:
                payload = p.payload or {}
                doc_id = payload.get("doc_id")
                if not doc_id:
                    continue
                row = docs.setdefault(doc_id, {
                    "doc_id": doc_id,
                    "title": payload.get("title"),
                    "source": payload.get("source"),
                    "url": payload.get("url"),
                    "updated_at": payload.get("updated_at"),
                    "chunks": 0,
                })
                row["chunks"] += 1
            if offset is None:
                break
        return sorted(docs.values(), key=lambda d: (d["title"] or "").lower())

    async def search(self, vector: list[float], top_k: int, source: str | None = None) -> list[dict]:
        query_filter = None
        if source:
            query_filter = qm.Filter(
                must=[qm.FieldCondition(key="source", match=qm.MatchValue(value=source))]
            )
        results = await self.client.query_points(
            collection_name=self.collection,
            query=vector,
            limit=top_k,
            query_filter=query_filter,
            with_payload=True,
        )
        hits = []
        for point in results.points:
            payload = dict(point.payload or {})
            payload["score"] = float(point.score or 0.0)
            hits.append(payload)
        return hits