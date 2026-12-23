"""End-to-end smoke test against real Qdrant + Redis (Docker required).

Covers readiness, auth, ingest, query + citations, cache, upload limits,
document list/delete and rate limiting.
"""

import asyncio
import os
import sys

TEST_KEY = "verify-flow-key"

# Must set before settings import
os.environ["OPSMIND_TEST_MODE"] = "false"
os.environ["OPSMIND_SEED_ON_STARTUP"] = "true"
os.environ["OPSMIND_API_KEYS"] = TEST_KEY
os.environ["OPSMIND_RATE_LIMIT_PER_MINUTE"] = "1000"
os.environ["OPSMIND_MAX_UPLOAD_MB"] = "1"
# Keep the run fast and offline: no LLM calls, no HF downloads
os.environ["OPSMIND_LLM_API_KEY"] = ""
os.environ["OPSMIND_HF_API_TOKEN"] = ""
os.environ["OPSMIND_EMBEDDING_BACKEND"] = "hashing"
os.environ["OPSMIND_RERANKER_BACKEND"] = "lexical"
os.environ["OPSMIND_RETRIEVAL_SCORE_THRESHOLD"] = "0.05"
os.environ["OPSMIND_RERANK_TOP_K"] = "5"

from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.deps import lifespan
from app.main import create_app

QUESTION = "pods restarting with exit code 137 OOMKilled what do I do"


def check(ok: bool, label: str) -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        raise SystemExit(1)


async def main() -> int:
    get_settings.cache_clear()
    app = create_app()
    async with lifespan(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test", timeout=300.0) as anon, \
                AsyncClient(transport=transport, base_url="http://test", timeout=300.0,
                            headers={"X-API-Key": TEST_KEY}) as client:
            check((await anon.get("/readyz")).status_code == 200, "readyz open without key")
            check((await anon.get("/metrics")).status_code == 200, "metrics open for Prometheus")
            check((await anon.post("/query", json={"question": QUESTION})).status_code == 401,
                  "query rejected without API key")
            bad = AsyncClient(transport=transport, base_url="http://test", headers={"X-API-Key": "nope"})
            check((await bad.get("/documents")).status_code == 401, "wrong API key rejected")
            await bad.aclose()

            ing = await client.post("/ingest/seed")
            check(ing.status_code == 200, f"seed ingest {ing.json()}")

            q = await client.post("/query", json={"question": QUESTION})
            body = q.json()
            check(q.status_code == 200 and bool(body.get("citations")), "query answered with citations")
            print("     answer preview:", (body.get("answer") or "")[:120].replace("\n", " "))
            q2 = await client.post("/query", json={"question": QUESTION})
            check(q2.json().get("cache_hit") is True, "repeat question served from cache")

            big = {"files": ("big.txt", b"x" * (1024 * 1024 + 10), "text/plain")}
            r = (await client.post("/ingest/local", files=big)).json()
            check(r["ingested_chunks"] == 0 and "larger than" in " ".join(r["errors"]),
                  "oversized upload rejected")
            exe = {"files": ("tool.exe", b"MZ", "application/octet-stream")}
            r = (await client.post("/ingest/local", files=exe)).json()
            check("unsupported" in " ".join(r["errors"]), "unsupported file type rejected")

            note = {"files": ("../../escape_note.txt",
                              b"The quarterly offsite is in Goa on March 14 at the beach resort.",
                              "text/plain")}
            r = (await client.post("/ingest/local", files=note)).json()
            check(not r["errors"] and (r["ingested_chunks"] >= 1 or r["skipped_documents"] == 1),
                  "text upload indexed (path stripped from filename)")

            docs = (await client.get("/documents")).json()["documents"]
            mine = [d for d in docs if d["doc_id"] == "local:escape_note.txt"]
            check(len(mine) == 1, f"document listed ({len(docs)} documents indexed)")
            a = (await client.post("/query", json={"question": "where is the quarterly offsite?"})).json()
            check("Goa" in a["answer"], "answers from the uploaded file")

            d = await client.delete(f"/documents/{mine[0]['doc_id']}")
            check(d.status_code == 200, "document deleted")
            a = (await client.post("/query", json={"question": "where is the quarterly offsite?"})).json()
            check(a["model"] == "none", "deleted document no longer used (cache cleared)")
            check((await client.delete("/documents/does-not-exist")).status_code == 404,
                  "deleting unknown document returns 404")

        os.environ["OPSMIND_RATE_LIMIT_PER_MINUTE"] = "3"
        get_settings.cache_clear()
        async with AsyncClient(transport=transport, base_url="http://test",
                               headers={"X-API-Key": TEST_KEY + "-rl"}) as rl:
            os.environ["OPSMIND_API_KEYS"] = f"{TEST_KEY},{TEST_KEY}-rl"
            get_settings.cache_clear()
            codes = [(await rl.get("/documents")).status_code for _ in range(5)]
            check(codes[:3] == [200] * 3 and codes[-1] == 429, f"rate limit enforced {codes}")

    print("OK: end-to-end flow passed")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))