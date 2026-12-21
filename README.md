# OpsMind — AIOps Incident Copilot

Generic RAG over any uploaded document (PDF incl. scanned/OCR, Word, CSV, JSON, Markdown, text, logs, images) with citations, small-talk handling, Redis caching, Qdrant vector search, reranking, any OpenAI-compatible LLM, Gradio UI, and Prometheus/Grafana monitoring.

**Secrets / API keys:** paste only in local `.env` — see **[SETUP_SECRETS.md](SETUP_SECRETS.md)**.

## Prerequisites

- Python 3.11+
- Docker (Qdrant + Redis)
- ~2 GB disk for Hugging Face embedding/reranker models (first run downloads)

## Quick start

```powershell
cd C:\Users\venkat.chidambaram\Desktop\OpsMind
docker compose up -d

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy .env.example .env
```

**Terminal 1 — API**

```powershell
python -m app.main
```

**Terminal 2 — UI**

```powershell
python -m ui.gradio_app
```

| What | Where |
|------|-------|
| **OpsMind app** (ask, knowledge base, monitoring) | http://localhost:7860 |
| **Grafana dashboard** (charts over time; `admin` / `admin`) | http://localhost:3000 |
| **Prometheus** (metrics, alert rules) | http://localhost:9090/alerts |
| API docs | http://localhost:8000/docs |
| Raw metrics | http://localhost:8000/metrics |

The app has four tabs: **Ask OpsMind** (chat with sources and feedback), **Knowledge base** (what is indexed, upload documents), **Monitoring** (live numbers, refreshes every 10 s, links to Grafana), and **How it works** (plain-English explanation for new users).

On startup the API ingests `data/seed_runbooks/` into Qdrant (disable with `OPSMIND_SEED_ON_STARTUP=false`).

## End-to-end flow

1. **Ingest** — seed / local upload / connector sync → parse → chunk → embed → Qdrant; Redis stores content hashes to skip unchanged docs.  
2. **Query** — Redis cache → embed question → vector search (+ keyword boost) → rerank → LLM or extractive answer + citations.  
3. **Ops** — `/metrics` (Prometheus), `/ops/summary`, structured request logs.

Answers are written by any OpenAI-compatible LLM (Azure OpenAI, OpenAI, Groq, Hugging Face, Ollama) set via `OPSMIND_LLM_BASE_URL`, `OPSMIND_LLM_MODEL` and `OPSMIND_LLM_API_KEY` — see `SETUP_SECRETS.md`. Without them, or if the call fails, answers use **extractive** mode (most relevant sentences, still cited). Greetings get a direct reply; questions the documents do not cover are refused instead of guessed.

**Corp network:** if `huggingface.co` is blocked, keep `OPSMIND_EMBEDDING_BACKEND=hashing` and `OPSMIND_RERANKER_BACKEND=lexical` in `.env` (defaults in `.env.example`). The full RAG flow still works offline.

## API highlights

| Endpoint | Purpose |
|----------|---------|
| `POST /query` | Ask a question |
| `POST /ingest/seed` | Re-index the sample documents |
| `POST /ingest/local` | Upload files (multipart `files`) |
| `POST /ingest/sync/{source}` | `sharepoint`, `google_drive`, `confluence` (needs secrets) |
| `GET /ingest/status` | Connector configuration |
| `POST /feedback` | `up` / `down` |
| `GET /healthz` / `GET /readyz` | Probes |

## Verify

```powershell
pytest
python scripts/verify_flow.py
python -m evals.runner --base-url http://127.0.0.1:8000 --min-pass 0.9
```

`verify_flow.py` loads models and runs ingest + query in-process (requires Docker).

## Layout

```
app/           FastAPI, RAG, routes
ingest/        Parsers, connectors, pipeline
ops/           Embeddings, Prometheus metrics
ui/            Gradio client
evals/         Golden set: correct source cited, greeting handled, off-topic refused
data/seed_runbooks/
scripts/
```

## Connectors

**Local + seed** work out of the box. **SharePoint, Google Drive, Confluence** require credentials documented in [SETUP_SECRETS.md](SETUP_SECRETS.md); sync endpoints return `needs_credentials` until implemented with your keys.
## Evals

`evals/golden.json` holds 22 questions in four categories: **retrieval** (cites the right document and the answer contains the key fact), **paraphrase** (same, worded differently from the document), **smalltalk** (greetings get a reply, not a search) and **refusal** (off-topic questions are declined, nothing is invented). The runner writes `evals/report.md` with per-category scores and latency, and exits non-zero below `--min-pass`.

GitHub Actions (`.github/workflows/ci.yml`) runs lint and unit tests, then starts Qdrant, Redis and the API and runs the evals on every push; the report appears in the run summary.

Current result with the offline embedder: **20/22 (91%)**. The two known misses are a paraphrase ("killed for running out of memory" vs "OOMKilled") that needs a semantic embedding model, and a sentence-selection miss in extractive mode.
