# OpsMind — Ask your documents

[![CI](https://github.com/venkatcdm/OpsMind/actions/workflows/ci.yml/badge.svg)](https://github.com/venkatcdm/OpsMind/actions/workflows/ci.yml)

A retrieval-augmented generation (RAG) assistant with production-style operations. Upload any documents, ask questions in plain English, and get answers grounded only in those documents — always with sources. If the documents don't cover a question, OpsMind says so instead of guessing.

**Highlights**

- **Any file type:** PDF (including scanned PDFs via offline OCR), Word, CSV/TSV, JSON, Markdown, text, logs, YAML and images.
- **Grounded answers with citations**, relevance gating to refuse off-topic questions, and friendly handling of greetings.
- **Runs fully local by default** with Docker Model Runner (llama3.2 + mxbai-embed-large); any OpenAI-compatible provider also works, with an extractive fallback when no LLM is available.
- **Two answer modes:** a fixed RAG pipeline, or a LangChain agent that uses search as a tool. Switch per question in the UI.
- **Redis** answer cache and content-hash dedup; **Qdrant** vector search with reranking.
- **Streamlit UI:**
  - Streamed answers with sources.
  - A line under every answer showing whether it came from the cache (a few milliseconds), RAG or the agent.
  - Saved conversations you can reopen and continue.
- **Observability:**
  - Prometheus metrics and a Grafana dashboard with 26 charts.
  - 16 alert rules. A fired alert pops up inside the app.
  - A live Monitoring page.
- **Evals:** a 22-case golden set runs in CI and gates on answer quality. A second set of 5 hard questions tests multi-hop reasoning and hallucination resistance.

**Secrets / API keys:** paste only into your local `.env` — see **[SETUP_SECRETS.md](SETUP_SECRETS.md)**.

![OpsMind chat: an agent answer, then the same question served from cache](docs/screenshot-chat.png)

## Architecture

![OpsMind architecture](docs/architecture.svg)

A short summary for sharing: [docs/OpsMind-Overview.pdf](docs/OpsMind-Overview.pdf).

1. **Adding documents:** files are parsed (OCR for scanned pages and images), split into overlapping chunks, embedded and stored in Qdrant. Redis keeps a content hash per file, so unchanged files are skipped. The answer cache is cleared whenever content changes.
2. **Answering:** OpsMind checks the Redis cache, then answers in one of two modes (below). Both use the same search: embed the question, find the closest chunks, boost keyword matches, and drop anything below the relevance threshold.
3. **Monitoring:** every step is timed and exported to Prometheus, and shown in Grafana and on the UI's Monitoring page. Alertmanager posts fired and resolved alerts back to the API, and the UI shows them as popups.

## Two answer modes

| | RAG (default) | Agent |
|---|---|---|
| Who picks the steps | Code: always search once, then answer | The model, using LangChain `create_agent` with a `search_documents` tool |
| Search query | The user's question (plus the previous one for follow-ups) | Written by the model |
| Greetings | Fixed reply | Written by the model, without searching |
| Searches per question | 1 | 1, or up to 2 for broad questions (`OPSMIND_AGENT_MAX_SEARCHES`) |
| Shown in the UI | Answer and sources | Each search the agent made, then answer and sources |

Switch modes with the **RAG / Agent** control above the chat, or per request with `"mode": "agent"` in the API. `OPSMIND_ANSWER_MODE` sets the default.

**Safety nets stay in code in both modes**, because a prompt is only a request and a small model sometimes ignores it:

- **Relevance threshold:** weak matches never reach the model.
- **Refusal:** if nothing relevant is found, the run ends with a fixed "I couldn't find that" reply. The model never gets the chance to answer from memory.
- **Unsearched answers:** if the agent answers a factual question without searching, its text is discarded unseen and the RAG pipeline answers instead. The answer is labelled in the UI and counted in `opsmind_agent_guard_total`.
- **Search budget:** the tool is taken away once the budget is used. Without this, llama3.2 searched for "hi" and kept searching until LangChain stopped it.
- **Citations** come only from passages the search returned.

The code is in [`app/rag/agent.py`](app/rag/agent.py), and its guards are tested without an LLM in [`tests/test_agent.py`](tests/test_agent.py).

## Quick start

Requires Python 3.11+ and Docker Desktop (with **Model Runner** enabled in Settings → AI). All commands are PowerShell, run from the project folder. Steps 1–3 are one-time setup; after that, steps 4–6 start the app.

**1. Get the code and install Python dependencies**

```powershell
git clone https://github.com/venkatcdm/OpsMind.git
cd OpsMind
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

**2. Pull the local models** (about 2.7 GB, once):

```powershell
$env:MODEL_RUNNER_HOST = "http://localhost:12434"
docker model pull ai/llama3.2
docker model pull ai/mxbai-embed-large
docker model configure --context-size 4096 ai/llama3.2 -- --cache-ram 0
```

The last command keeps the model within a laptop's memory: a smaller context for the GPU, and no prompt cache in RAM. Without it, the model server can run out of memory and stop answering after a number of questions.

**3. Point `.env` at the local models** (already the default in `.env.example`; see [SETUP_SECRETS.md](SETUP_SECRETS.md) for cloud providers and API keys):

```
OPSMIND_EMBEDDING_BACKEND=openai
OPSMIND_EMBEDDING_MODEL=ai/mxbai-embed-large
OPSMIND_EMBEDDING_BASE_URL=http://localhost:12434/engines/v1
OPSMIND_RERANKER_BACKEND=none
OPSMIND_LLM_BASE_URL=http://localhost:12434/engines/v1
OPSMIND_LLM_MODEL=ai/llama3.2
```

**4. Start the backing services** (Qdrant, Redis, Prometheus, Alertmanager, Grafana):

```powershell
docker compose up -d
```

**5. Terminal 1: start the API.** Wait for `Application startup complete`.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

**6. Terminal 2: start the UI**

```powershell
.\.venv\Scripts\python.exe -m streamlit run ui/streamlit_app.py
```

Open http://localhost:8501. On a fresh setup, go to **Documents** and upload your files (the sample runbooks are indexed automatically).

**To stop:** press `Ctrl+C` in both terminals, then run `docker compose stop`. Documents, saved chats and metrics history are kept in Docker volumes.

If port 8000 or 8501 is already in use (for example, by an earlier run), free it with:

```powershell
Get-NetTCPConnection -LocalPort 8000,8501 -State Listen -EA SilentlyContinue | % { Stop-Process -Id $_.OwningProcess -Force }
```

### Demo walkthrough

1. **Chat:** ask "Where is Venkat currently working?", then ask it again. The second answer shows **Cache hit · served from Redis** in a few milliseconds, against several seconds for a new answer.
2. Switch to **Agent** and ask "Pods are restarting with exit code 137, what do I do?". The search the agent chose appears above the answer. Then ask "What is the capital of France?" to see it refuse instead of answering from memory.
3. Ask a follow-up ("what is his role there?"). Close the tab, reopen the app, and pick the chat from **Recent** in the sidebar to continue where you left off.
4. **Monitoring:** check the cache hit ratio, time to first word and model speed. Then click **Fire a test alert**: about 30 s later a popup and a red banner appear on every page, and the alert resolves by itself a couple of minutes later.
5. **Grafana** (http://localhost:3000) shows the same data over time, including fired and resolved alerts.

| What | Where |
|------|-------|
| **OpsMind app** (Chat with saved conversations, Documents, Monitoring with alerts) | http://localhost:8501 |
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
| Alerting | 16 Prometheus rules (availability, latency SLOs, answer quality, security) routed through Alertmanager to the UI (popups) and optionally Slack or email |
| Delivery | CI runs lint, unit tests, evals, and a full container build with an end-to-end smoke test |

Set the keys in `.env` as described in [SETUP_SECRETS.md](SETUP_SECRETS.md). With `OPSMIND_API_KEYS` empty, auth is off and the API logs a warning (local development only).

**Not yet included** (next steps for a real deployment): HTTPS termination (put a reverse proxy or cloud load balancer in front), per-user or per-team document separation, Qdrant backups, tracing, and a larger eval set built from real user questions.

## Which models are used

**Default: local models served by [Docker Model Runner](https://docs.docker.com/ai/model-runner/)** — no API keys, and documents never leave the machine:

| Role | Model | Endpoint |
|---|---|---|
| Writes answers | `ai/llama3.2` (3B) | `http://localhost:12434/engines/v1/chat/completions` |
| Embeddings for search | `ai/mxbai-embed-large` (1024 dims) | `http://localhost:12434/engines/v1/embeddings` |

Setup is three clicks in Docker Desktop (see [SETUP_SECRETS.md](SETUP_SECRETS.md)). Each embedding model gets its own Qdrant collection, so switching models re-indexes automatically instead of mixing incompatible vectors. The refusal threshold is calibrated per model with `scripts/calibrate_threshold.py`: for mxbai, on-topic questions score 0.63–0.80 and off-topic ones 0.24–0.37, so the threshold is 0.45. Chunks slightly below the threshold (within `OPSMIND_CONTEXT_SLACK`, 0.12) are still given to the LLM when the best match clears it. Broad questions ("compare", "timeline", long multi-part questions) get 3 extra chunks of context.

Any other OpenAI-compatible provider works by changing `OPSMIND_LLM_BASE_URL`, `OPSMIND_LLM_MODEL` and `OPSMIND_LLM_API_KEY` (Azure OpenAI, OpenAI, Groq, Hugging Face, Ollama — values in [SETUP_SECRETS.md](SETUP_SECRETS.md)).

- The LLM is instructed to answer only from the retrieved excerpts and to cite them.
- Without an LLM, or if the call fails, OpsMind returns the most relevant sentences with citations (**extractive** mode). Each fallback is counted in a metric.
- The UI shows which model and mode wrote each answer.

**No models at all:** set `OPSMIND_EMBEDDING_BACKEND=hashing`, `OPSMIND_RERANKER_BACKEND=lexical` and threshold `0.05` for a fully offline keyword-based mode (this is what CI uses). If the embedding endpoint is unreachable at startup, OpsMind falls back to this mode automatically and logs a warning.

## Monitoring

- **Metrics:**
  - Latency per stage (embed, search, rerank, LLM) and end to end.
  - Cache hit ratio.
  - LLM fallbacks.
  - Refusals.
  - Ingested, skipped and failed documents.
  - User feedback.
  - Time to first token, LLM tokens per second, and p95 full-answer time.
  - How each question was answered (LLM, cache, declined, small talk) and the share of answers that cite a source.
  - Agent searches, and agent answers replaced by a guard.
  - HTTP requests by route and status, 5xx error rate and in-flight requests.
  - Redis and Qdrant health, index size, and alerts fired and resolved.
- **Grafana:** a dashboard with 26 charts is provisioned automatically from `ops/grafana/`. Its rows are service health, alerts, traffic and errors, latency and LLM, answer quality, and knowledge base.
- **Alerts:** `ops/prometheus/alerts.yml` has 16 rules in five groups:
  - Availability: API, Redis or Qdrant down, 5xx rate, unhandled errors.
  - Latency: p95 time to first token over 25s, full answer over 45s. These are sized for llama3.2 on a laptop GPU; tighten them (for example to 3s) on a dedicated GPU.
  - Quality: refusal rate, answers without sources, LLM failures, negative feedback, low cache hit ratio, empty index.
  - Security: bad API keys, rate-limit surges.
  - A demo test alert.
- **Alert popups:** Alertmanager sends every alert to `POST /alerts/webhook`. The UI checks every 10 seconds; when an alert fires it shows a popup and a red banner on every page, and another popup when it resolves. Set `OPSMIND_ALERT_WEBHOOK_TOKEN` (and the matching `http_config` in `ops/alertmanager/alertmanager.yml`) to reject webhook calls that don't come from Alertmanager.
- **Cache hit ratio:** only questions that actually consult the cache count toward the ratio. A standalone question asked in the middle of a chat still uses the cache; only true follow-ups ("where does he work?") skip it. Case, spacing and trailing punctuation are ignored when matching cached questions.
- **Monitoring page:** shows the numbers above as they are when the page loads or you click **Refresh**. It also shows the alert counts (firing, fired, resolved), an alert timeline, and a **Fire a test alert** button that triggers a real Prometheus alert. The popup appears in about 30 seconds.

## Evals

`evals/golden.json` holds 22 questions in four categories:

| Category | What it checks |
|---|---|
| retrieval | Cites the right document and the answer contains the key fact |
| paraphrase | Same, with the question worded differently from the document |
| smalltalk | Greetings and help get a friendly reply, not a search |
| refusal | Off-topic questions are declined; nothing is invented |

```powershell
python -m evals.runner --mode rag --min-pass 0.9     # or --mode agent
```

The runner writes [`evals/report.md`](evals/report.md) (RAG) or [`evals/report_agent.md`](evals/report_agent.md) with per-category scores and latency, and exits non-zero below `--min-pass`.

**Results** (22 main questions and 5 hard resume questions, llama3.2 and mxbai-embed-large on a laptop):

| Setup | Main set | Resume set | Typical full answer, main set (p50) |
|---|---|---|---|
| **RAG mode** | 20/22 (91%) | 4/5 | 5.6 s |
| **Agent mode** | 21/22 (95%) | 4/5 | 12.8 s |
| Offline keyword mode (no models, used in CI) | 20/22 (91%) | not run | ~27 ms |

One question's difference between RAG and agent is within normal variation for a small model, so treat them as equally accurate. The clear difference is speed: the agent takes about twice as long because it calls the model twice, once to choose the search and once to answer. That is why RAG is the default.

Where they miss:

- **RAG:** asked what to tell users during a fallback, it gives only half of the runbook's two-part answer. For "exit code 137" it gives the right `kubectl` steps but doesn't restate what 137 means.
- **Agent:** for 429 errors it finds the right runbook but doesn't mention 429 in the answer.

The offline mode's two misses show why the models matter:
- "killed for running out of memory" doesn't share words with "OOMKilled", so keyword search finds nothing. Semantic embeddings match it.
- One extractive answer picks the wrong sentences from the right document. The LLM answers it correctly.

### Hard questions on an uploaded resume

`evals/golden_resume.json` holds 5 hard questions about an uploaded resume. Each check uses facts copied from the document, plus a `must_not_contain` list that catches invented details. The set only runs when that document is uploaded; otherwise it skips, so CI is unaffected.

| Category | What it checks | RAG | Agent |
|---|---|---|---|
| cross-section | Links tools in the skills section to duties in the experience section | Fail: leaves out change requests | Pass |
| multi-hop | Compares 3 projects' algorithms and accuracy without inventing a missing metric | Pass | Pass |
| temporal | Builds a timeline from the internships to the current role, with education dates | Pass | Pass |
| integration | Connects monitoring, alerts, incidents, deployments and change management; separates stated from inferred | Pass | Pass |
| hallucination | Asked for undocumented specifics (Kubernetes strategies, alert thresholds), says they aren't documented | Pass | Fail: mixes in steps from an unrelated runbook |

```powershell
python -m evals.runner --golden evals/golden_resume.json --min-pass 0.8
```

The runner supports `must_contain` (all of these terms), `must_contain_any` (at least one term from each group) and `must_not_contain` (hallucination guard), and saves every answer in the matching `evals/report*.json` for review.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every push and pull request. The workflow:

1. Runs `ruff` lint and the unit tests.
2. Starts Qdrant, Redis and the API as services, then runs the evals. It fails the build below 85%, and publishes the report to the run summary and as an artifact.
3. Builds the Docker image, starts the full stack with `docker compose`, and smoke-tests it: the API rejects requests without a key, a keyed question is answered from the right document, and the UI and Prometheus respond.

## API

| Endpoint | Purpose |
|----------|---------|
| `POST /query` | Ask a question (optional `history` for follow-ups, `mode`: `rag` or `agent`) |
| `POST /query/stream` | Same, streamed as newline-delimited JSON tokens; with `conversation_id`, the finished answer is saved to that chat even if the client disconnects |
| `GET /conversations` | Recent saved chats (per API key and UI user, kept 30 days) |
| `POST /conversations` · `GET` / `PUT` / `DELETE /conversations/{id}` | Create, load, save or delete a chat |
| `GET /alerts` | Active alerts, fired and resolved totals, recent alert events |
| `POST /alerts/test` | Fire the demo `OpsMindTestAlert` for a few minutes |
| `POST /alerts/webhook` | Alertmanager receiver (bearer token if `OPSMIND_ALERT_WEBHOOK_TOKEN` is set) |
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
pytest                          # 39 unit tests (RAG, agent guards, security, answering, streaming, alerts)
python scripts/verify_flow.py   # 16 end-to-end checks incl. auth, rate limit, upload limits, delete (needs Docker)
```

## Layout

```
app/            FastAPI app, routes, and app/rag: RAG service, LangChain agent, LLM client
ingest/         Parsers (incl. OCR), connectors, chunking, pipeline, vector store
ops/            Embeddings/rerankers, metrics, Prometheus alerts, Alertmanager + Grafana config
ui/             Streamlit app (streamlit_app.py) and theme (theme.css)
.streamlit/     Streamlit theme and server settings
evals/          Golden sets (golden.json, golden_resume.json), runner, latest report
tests/          Unit tests
docs/           Architecture diagram and the overview PDF
data/seed_runbooks/   Sample documents
scripts/        End-to-end verification
```

## Connectors

- **Local upload** and the **sample documents** work out of the box.
- **SharePoint, Google Drive and Confluence** are behind a pluggable connector interface. They need the credentials listed in [SETUP_SECRETS.md](SETUP_SECRETS.md), and return `needs_credentials` until those are set.
