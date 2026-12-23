import json
import logging
from typing import Any

import redis.asyncio as redis
from qdrant_client import AsyncQdrantClient

from app.config import Settings
from ingest.chunking import chunk_document
from ingest.connectors.base import Connector
from ingest.hashing import content_hash
from ingest.models import Document
from ingest.vector_store import VectorStore, collection_for
from ops.embeddings import EmbeddingModel

logger = logging.getLogger(__name__)


class IngestPipeline:
    def __init__(
        self,
        settings: Settings,
        redis_client: redis.Redis,
        qdrant: AsyncQdrantClient,
        embedder: EmbeddingModel,
    ) -> None:
        self.settings = settings
        self.redis = redis_client
        self.embedder = embedder
        self.store = VectorStore(
            qdrant, collection_for(settings.qdrant_collection, embedder), embedder.vector_size
        )

    async def ensure_ready(self) -> None:
        await self.store.ensure_collection()

    def _hash_key(self, source: str, doc_id: str) -> str:
        prefix = "opsmind:ingest:hash"
        if self.store.collection != self.settings.qdrant_collection:
            prefix += f":{self.store.collection}"
        return f"{prefix}:{source}:{doc_id}"

    async def remove_document(self, doc_id: str, source: str) -> None:
        await self.store.delete_document_chunks(doc_id)
        await self.redis.delete(self._hash_key(source, doc_id))

    async def ingest_documents(self, documents: list[Document]) -> dict[str, Any]:
        ingested = 0
        skipped = 0
        no_text = 0
        failed = 0
        errors: list[str] = []

        for doc in documents:
            try:
                if not doc.text.strip():
                    no_text += 1
                    errors.append(f"{doc.title}: no readable text found")
                    continue
                doc_hash = content_hash(doc.text)
                key = self._hash_key(doc.source, doc.doc_id)
                prev = await self.redis.get(key)
                if prev == doc_hash:
                    skipped += 1
                    continue

                chunks = chunk_document(doc, self.settings.chunk_size, self.settings.chunk_overlap)
                if not chunks:
                    skipped += 1
                    continue

                await self.store.delete_document_chunks(doc.doc_id)
                payloads = [
                    {
                        "chunk_id": c.chunk_id,
                        "doc_id": c.doc_id,
                        "text": c.text,
                        "title": c.title,
                        "source": c.source,
                        "url": c.url,
                        "owner": c.owner,
                        "updated_at": c.updated_at,
                        "doc_type": c.doc_type,
                        "chunk_index": c.chunk_index,
                    }
                    for c in chunks
                ]
                vectors = await self.embedder.embed_texts([p["text"] for p in payloads])
                count = await self.store.upsert_chunks(payloads, vectors)
                await self.redis.set(key, doc_hash, ex=self.settings.redis_embedding_ttl_seconds)
                ingested += count
            except Exception as exc:
                failed += 1
                errors.append(f"{doc.doc_id}: {exc}")
                logger.exception("ingest failed for %s", doc.doc_id)

        return {
            "ingested_chunks": ingested,
            "skipped_documents": skipped,
            "no_text_documents": no_text,
            "failed_documents": failed,
            "errors": errors,
        }

    async def sync_connector(self, connector: Connector) -> dict[str, Any]:
        if not connector.configured():
            return {
                "connector": connector.name,
                "status": "not_configured",
                "ingested_chunks": 0,
            }
        try:
            documents = await connector.list_documents()
            result = await self.ingest_documents(documents)
            result["connector"] = connector.name
            result["status"] = "ok"
            return result
        except NotImplementedError as exc:
            return {
                "connector": connector.name,
                "status": "needs_credentials",
                "message": str(exc),
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "connector": connector.name,
                "status": "error",
                "message": str(exc),
            }

    async def connector_status(self) -> list[dict[str, Any]]:
        sources = ("seed", "local", "sharepoint", "google_drive", "confluence")
        statuses = []
        for source in sources:
            key = f"opsmind:ingest:last_sync:{source}"
            raw = await self.redis.get(key)
            statuses.append({"source": source, "last_sync": json.loads(raw) if raw else None})
        return statuses

    async def record_sync(self, source: str, payload: dict[str, Any]) -> None:
        key = f"opsmind:ingest:last_sync:{source}"
        await self.redis.set(key, json.dumps(payload), ex=86400 * 30)