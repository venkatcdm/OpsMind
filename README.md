# OpsMind — Ask your documents

[![CI](https://github.com/venkatcdm/OpsMind/actions/workflows/ci.yml/badge.svg)](https://github.com/venkatcdm/OpsMind/actions/workflows/ci.yml)

A retrieval-augmented generation (RAG) assistant with production-style operations. Upload any documents, ask questions in plain English, and get answers grounded only in those documents — always with sources. If the documents don't cover a question, OpsMind says so instead of guessing.

**Highlights**

- **Any file type:** PDF (including scanned PDFs via offline OCR), Word, CSV/TSV, JSON, Markdown, text, logs, YAML and images.
- **Grounded answers with citations**, relevance gating to refuse off-topic questions, and friendly handling of greetings.
- **Runs fully local by default** with Docker Model Runner (llama3.2 + mxbai-embed-large); any OpenAI-compatible provider also works, with an extractive fallback when no LLM is available.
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
| **Alertmanager** (fired alerts, notification routing) | http://localhost:9093 |
| API docs | http://localhost:8000/docs |
| Raw metrics | http://localhost:8000/metrics |

On startup the API indexes the sample documents in `data/seed_runbooks/` (disable with `OPSMIND_SEED_ON_STARTUP=false`).

### Run everything in containers

```powershell
docker compose --profile app up -d --build
```

This builds one image (non-root user, CPU-only torch, health check) and runs the API, UI, Qdrant, Redis, Prometheus, Alertmanager and Grafana with restart policies and persistent volumes. On a network that inspects HTTPS, put your company root certificate in `certs/` first (see [certs/README.md](certs/README.md)).

## Production hardening

| Concern | What OpsMind does |
|---|---|
| Authentication | `X-API-Key` required on every data endpoint; multiple keys for zero-downtime rotation; constant-time comparison; optional UI login |
| Abuse protection | Per-key / per-IP rate limit stored in Redis (holds across replicas); returns `429` with `Retry-After` |
| Uploads | Max file size and count, allow-listed file types, filenames stripped of paths |
| Data lifecycle | List and delete documents (`/documents`); deleting clears the answer cache so removed content is never cited |
| Errors | JSON errors with a `request_id` that matches the structured access log; unhandled errors counted and alerted on |
| Resilience | LLM failure falls back to extractive answers; Redis failure bypasses the cache and rate limiter instead of failing requests |
| Alerting | Prometheus rules (API down, latency SLO, refusal rate, LLM errors, 500s, auth-failure spikes) routed through Alertmanager to Slack or email |
| Delivery | CI runs lint, unit tests, evals, and a full container build with an end-to-end smoke test |

Set the keys in `.env` as described in [SETUP_SECRETS.md](SETUP_SECRETS.md). With `OPSMIND_API_KEYS` empty, auth is off and the API logs a warning (local development only).

**Not yet included** (next steps for a real deployment): HTTPS termination (put a reverse proxy or cloud load balancer in front), per-user or per-team document separation, Qdrant backups, tracing, and a larger eval set built from real user questions.

## Which models are used

**Default: local models served by [Docker Model Runner](https://docs.docker.com/ai/model-runner/)** — no API keys, and documents never leave the machine:

| Role | Model | Endpoint |
|---|---|---|
| Writes answers | `ai/llama3.2` (3B) | `http://localhost:12434/engines/v1/chat/completions` |
| Embeddings for search | `ai/mxbai-embed-large` (1024 dims) | `http://localhost:12434/engines/v1/embeddings` |

Setup is three clicks in Docker Desktop (see [SETUP_SECRETS.md](SETUP_SECRETS.md)). Each embedding model gets its own Qdrant collection, so switching models re-indexes automatically instead of mixing incompatible vectors. The refusal threshold is calibrated per model with `scripts/calibrate_threshold.py`: for mxbai, on-topic questions score 0.63–0.80 and off-topic ones 0.24–0.37, so the threshold is 0.5.

Any other OpenAI-compatible provider works by changing `OPSMIND_LLM_BASE_URL`, `OPSMIND_LLM_MODEL` and `OPSMIND_LLM_API_KEY` (Azure OpenAI, OpenAI, Groq, Hugging Face, Ollama — values in [SETUP_SECRETS.md](SETUP_SECRETS.md)).

- The LLM is instructed to answer only from the retrieved excerpts and to cite them.
- Without an LLM, or if the call fails, OpsMind returns the most relevant sentences with citations (**extractive** mode). Each fallback is counted in a metric.
- The UI shows which model wrote each answer.

**No models at all:** set `OPSMIND_EMBEDDING_BACKEND=hashing`, `OPSMIND_RERANKER_BACKEND=lexical` and threshold `0.05` for a fully offline keyword-based mode (this is what CI uses). If the embedding endpoint is unreachable at startup, OpsMind falls back to this mode automatically and logs a warning.

## Monitoring

- **Metrics:**
  - Latency per stage (embed, search, rerank, LLM) and end to end.
  - Cache hit ratio.
  - LLM fallbacks.
  - Refusals.
  - Ingested, skipped and failed documents.
  - User feedback.
- **Grafana:** a dashboard is provisioned automatically from `ops/grafana/`.
- **Alerts:** `ops/prometheus/alerts.yml` has six rules: API down, p95 latency SLO breach, high refusal rate, LLM errors, unhandled 500s and auth-failure spikes. Alertmanager routes them to Slack or email.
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

**Results:**

| Setup | Score | p50 latency |
|---|---|---|
| Docker models (llama3.2 + mxbai-embed-large, CPU laptop) | **22/22 (100%)** | ~4 s |
| Offline keyword mode (no models, used in CI) | 20/22 (91%) | ~27 ms |

The offline mode's two misses show why the models matter:
- "killed for running out of memory" doesn't share words with "OOMKilled", so keyword search finds nothing. Semantic embeddings match it.
- One extractive answer picks the wrong sentences from the right document. The LLM answers it correctly.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every push and pull request. The workflow:

1. Runs `ruff` lint and the unit tests.
2. Starts Qdrant, Redis and the API as services, then runs the evals. It fails the build below 85%, and publishes the report to the run summary and as an artifact.
3. Builds the Docker image, starts the full stack with `docker compose`, and smoke-tests it: the API rejects requests without a key, a keyed question is answered from the right document, and the UI and Prometheus respond.

## API

| Endpoint | Purpose |
|----------|---------|
| `POST /query` | Ask a question |
| `POST /ingest/local` | Upload files (multipart `files`) |
| `POST /ingest/seed` | Re-index the sample documents |
| `POST /ingest/sync/{source}` | `sharepoint`, `google_drive`, `confluence` (needs credentials) |
| `GET /ingest/status` | Connector configuration |
| `POST /feedback` | `up` / `down` |
| `GET /documents` | List indexed documents with chunk counts |
| `DELETE /documents/{doc_id}` | Remove a document from the index |
| `GET /ops/summary` | Health, index size and key metrics |
| `GET /healthz` / `GET /readyz` | Liveness / readiness probes |
| `GET /metrics` | Prometheus metrics |

## Tests

```powershell
pytest                          # unit tests
python scripts/verify_flow.py   # 16 end-to-end checks incl. auth, rate limit, upload limits, delete (needs Docker)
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
