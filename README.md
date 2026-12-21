# OpsMind — Ask your documents

[![CI](https://github.com/venkatcdm/OpsMind/actions/workflows/ci.yml/badge.svg)](https://github.com/venkatcdm/OpsMind/actions/workflows/ci.yml)

A retrieval-augmented generation (RAG) assistant with production-style operations. Upload any documents, ask questions in plain English, and get answers grounded only in those documents — always with sources. If the documents don't cover a question, OpsMind says so instead of guessing.

**Highlights**

- **Any file type:** PDF (including scanned PDFs via offline OCR), Word, CSV/TSV, JSON, Markdown, text, logs, YAML and images.
- **Grounded answers with citations**, relevance gating to refuse off-topic questions, and friendly handling of greetings.
- **Any OpenAI-compatible LLM** (Azure OpenAI, OpenAI, Groq, Hugging Face, Ollama), with an extractive fallback when no LLM is available.
- **Redis** answer cache and content-hash dedup; **Qdrant** vector search with reranking.
- **Observability:** Prometheus metrics, a provisioned Grafana dashboard, alert rules, and a live Monitoring tab.
- **Evals in CI:** a 22-case golden set runs on every push and gates on answer quality.

**Secrets / API keys:** paste only into your local `.env` — see **[SETUP_SECRETS.md](SETUP_SECRETS.md)**.

## Architecture

```mermaid
flowchart LR
    U[User] --> UI[Gradio UI]
    UI --> API[FastAPI]
    subgraph Ingest
        F[Upload / sample docs / connectors] --> P[Parse + OCR] --> C[Chunk] --> E[Embed]
    end
    API --> Ingest
    E --> Q[(Qdrant)]
    subgraph Query
        S{Small talk?} -->|no| K{Cached?}
        K -->|no| R[Vector search + keyword boost] --> RR[Rerank + relevance gate] --> G[LLM or extractive answer]
    end
    API --> Query
    K <--> RD[(Redis)]
    R <--> Q
    API --> M[/metrics/] --> PR[Prometheus] --> GF[Grafana]
```

1. **Ingest:** files are parsed (OCR for scanned pages and images), split into overlapping chunks, embedded and stored in Qdrant. Redis keeps a content hash per file, so unchanged files are skipped. The answer cache is cleared whenever new content arrives.
2. **Query:**
   1. Greetings and help requests get a direct reply.
   2. Otherwise OpsMind checks the Redis cache.
   3. On a miss, it runs a vector search with a keyword boost, then reranks the results.
   4. If nothing clears the relevance threshold, it refuses.
   5. Otherwise the LLM answers from the top chunks, with citations like `[1]`.
3. **Operations:** every stage is timed and exported to Prometheus, shown in Grafana and in the UI's Monitoring tab.

## Quick start

Requires Python 3.11+ and Docker Desktop.

```powershell
git clone https://github.com/venkatcdm/OpsMind.git
cd OpsMind
docker compose up -d                 # Qdrant, Redis, Prometheus, Grafana

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy .env.example .env               # then add your LLM key, see SETUP_SECRETS.md
```

Start the API in one terminal and the UI in another:

```powershell
python -m app.main
python -m ui.gradio_app
```

| What | Where |
|------|-------|
| **OpsMind app** (Ask, Knowledge base, Monitoring, How it works) | http://localhost:7860 |
| **Grafana dashboard** (`admin` / `admin`) | http://localhost:3000 |
| **Prometheus** (metrics, alert rules) | http://localhost:9090/alerts |
| API docs | http://localhost:8000/docs |
| Raw metrics | http://localhost:8000/metrics |

On startup the API indexes the sample documents in `data/seed_runbooks/` (disable with `OPSMIND_SEED_ON_STARTUP=false`).

## Which LLM writes the answers

Set `OPSMIND_LLM_BASE_URL`, `OPSMIND_LLM_MODEL` and `OPSMIND_LLM_API_KEY` in `.env` for any OpenAI-compatible provider. Provider-by-provider values are listed in [SETUP_SECRETS.md](SETUP_SECRETS.md).

- The LLM is instructed to answer only from the retrieved excerpts and to cite them.
- Without an LLM, or if the call fails, OpsMind returns the most relevant sentences with citations (**extractive** mode). Each fallback is counted in a metric.
- The UI shows which model wrote each answer.

**Restricted networks:** if `huggingface.co` is blocked, keep `OPSMIND_EMBEDDING_BACKEND=hashing` and `OPSMIND_RERANKER_BACKEND=lexical` (the defaults in `.env.example`). The whole flow then runs offline. With network access, set both to `auto` to use the `bge` embedding and reranker models.

## Monitoring

- **Metrics:**
  - Latency per stage (embed, search, rerank, LLM) and end to end.
  - Cache hit ratio.
  - LLM fallbacks.
  - Refusals.
  - Ingested, skipped and failed documents.
  - User feedback.
- **Grafana:** a dashboard is provisioned automatically from `ops/grafana/`.
- **Alerts:** `ops/prometheus/alerts.yml` covers the API being down, a p95 latency SLO breach, a high refusal rate and a surge in LLM fallbacks.
- **Monitoring tab:** the same numbers in the UI, refreshed every 10 seconds, plus dependency health and index size.

## Evals

`evals/golden.json` holds 22 questions in four categories:

| Category | What it checks |
|---|---|
| retrieval | Cites the right document and the answer contains the key fact |
| paraphrase | Same, with the question worded differently from the document |
| smalltalk | Greetings and help get a friendly reply, not a search |
| refusal | Off-topic questions are declined; nothing is invented |

```powershell
python -m evals.runner --base-url http://127.0.0.1:8000 --min-pass 0.9
```

The runner writes [`evals/report.md`](evals/report.md) with per-category scores and latency, and exits non-zero below `--min-pass`.

**Current result (offline embedder, extractive mode): 20/22 (91%), p50 latency ~27 ms.** Two misses are known and kept in the set on purpose:

- A paraphrase ("killed for running out of memory" vs "OOMKilled") needs a semantic embedding model.
- One extractive answer picks the wrong sentences from the right document. An LLM fixes that.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every push and pull request. The workflow:

1. Runs `ruff` lint and the unit tests.
2. Starts Qdrant, Redis and the API as services, then runs the evals.
3. Fails the build below 85%, and publishes the report to the run summary and as an artifact.

## API

| Endpoint | Purpose |
|----------|---------|
| `POST /query` | Ask a question |
| `POST /ingest/local` | Upload files (multipart `files`) |
| `POST /ingest/seed` | Re-index the sample documents |
| `POST /ingest/sync/{source}` | `sharepoint`, `google_drive`, `confluence` (needs credentials) |
| `GET /ingest/status` | Connector configuration |
| `POST /feedback` | `up` / `down` |
| `GET /ops/summary` | Health, index size and key metrics |
| `GET /healthz` / `GET /readyz` | Liveness / readiness probes |
| `GET /metrics` | Prometheus metrics |

## Tests

```powershell
pytest                          # unit tests
python scripts/verify_flow.py   # end-to-end ingest + query (needs Docker)
```

## Layout

```
app/            FastAPI app, RAG service, small talk, LLM client, routes
ingest/         Parsers (incl. OCR), connectors, chunking, pipeline, vector store
ops/            Embeddings/rerankers, metrics, Prometheus + Grafana config
ui/             Gradio app
evals/          Golden set, runner, latest report
tests/          Unit tests
data/seed_runbooks/   Sample documents
scripts/        End-to-end verification
```

## Connectors

- **Local upload** and the **sample documents** work out of the box.
- **SharePoint, Google Drive and Confluence** are behind a pluggable connector interface. They need the credentials listed in [SETUP_SECRETS.md](SETUP_SECRETS.md), and return `needs_credentials` until those are set.
