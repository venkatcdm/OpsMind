import uuid
from datetime import datetime

from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qm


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