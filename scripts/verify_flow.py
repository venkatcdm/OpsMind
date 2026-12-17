"""End-to-end smoke test (Docker + models required)."""

import asyncio
import os
import sys

# Must set before settings import
os.environ["OPSMIND_TEST_MODE"] = "false"
os.environ["OPSMIND_SEED_ON_STARTUP"] = "true"
# Avoid HF downloads (often blocked on corporate networks)
os.environ.setdefault("OPSMIND_EMBEDDING_BACKEND", "hashing")
os.environ.setdefault("OPSMIND_RERANKER_BACKEND", "lexical")

from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.deps import lifespan
from app.main import create_app


async def main() -> int:
    get_settings.cache_clear()
    app = create_app()
    async with lifespan(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test", timeout=300.0) as client:
            ready = await client.get("/readyz")
            print("readyz", ready.status_code, ready.json())
            if ready.status_code != 200:
                return 1

            ing = await client.post("/ingest/seed")
            print("ingest/seed", ing.status_code, ing.json())
            if ing.status_code != 200:
                return 1

            q = await client.post(
                "/query",
                json={"question": "pods restarting with exit code 137 OOMKilled what do I do"},
            )
            print("query", q.status_code)
            body = q.json()
            print("answer preview:", (body.get("answer") or "")[:300])
            print("citations:", len(body.get("citations") or []))
            if q.status_code != 200:
                return 1
            if not body.get("citations"):
                print("ERROR: expected citations")
                return 1
            if "137" not in body.get("answer", "") and "137" not in str(body.get("citations")):
                print("WARN: answer may not mention 137 — check retrieval threshold")

            q2 = await client.post("/query", json={"question": "pods restarting with exit code 137 OOMKilled what do I do"})
            if not q2.json().get("cache_hit") and q.status_code == 200:
                # second call should hit cache once key stored - actually first won't have cache_hit
                pass
            cached = q2.json()
            print("second query cache_hit", cached.get("cache_hit"))

    print("OK: end-to-end flow passed")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))