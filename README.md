# OpsMind

RAG-based incident copilot over runbooks and playbooks, operated with production-style health checks and (later) full observability.

## Phase 1 — what’s in the repo

- FastAPI service with `GET /healthz` (liveness) and `GET /readyz` (Redis + Qdrant)
- Central config via environment variables (`OPSMIND_*`)
- Docker Compose for **Qdrant** and **Redis**

## Prerequisites

- Python 3.11+
- Docker Desktop (or Docker Engine + Compose)

## Quick start

```powershell
cd c:\Users\venkat.chidambaram\Desktop\OpsMind

# Infrastructure
docker compose up -d

# Python env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# Optional: copy env template
copy .env.example .env

# API
python -m app.main
```

Verify:

```powershell
curl http://localhost:8000/healthz
curl http://localhost:8000/readyz
```

`/readyz` returns `200` when Qdrant and Redis are up; `503` with per-check errors otherwise.

## Configuration

See [.env.example](.env.example). All settings use the `OPSMIND_` prefix (see `app/config.py`).

| Area | Key variables |
|------|----------------|
| API | `OPSMIND_HOST`, `OPSMIND_PORT` |
| Qdrant | `OPSMIND_QDRANT_URL`, `OPSMIND_QDRANT_COLLECTION` |
| Redis | `OPSMIND_REDIS_URL`, `OPSMIND_REDIS_QUERY_TTL_SECONDS` |
| Models | `OPSMIND_EMBEDDING_MODEL`, `OPSMIND_RERANKER_MODEL`, … |
| RAG | `OPSMIND_RETRIEVAL_SCORE_THRESHOLD`, `OPSMIND_RETRIEVAL_TOP_K` |

## Layout

```
app/      FastAPI app, config, health
ingest/   ingestion pipeline (phase 2)
ops/      telemetry and metrics (phase 6)
evals/    golden Q&A evals (phase 7)
```

## Tests

```powershell
pytest
```

Integration tests expect `docker compose up -d` (Qdrant + Redis on default ports).