# OpsMind — Ask your documents

[![CI](https://github.com/venkatcdm/OpsMind/actions/workflows/ci.yml/badge.svg)](https://github.com/venkatcdm/OpsMind/actions/workflows/ci.yml)

A retrieval-augmented generation (RAG) assistant with production-style operations. Upload any documents, ask questions in plain English, and get answers grounded only in those documents — always with sources. If the documents don't cover a question, OpsMind says so instead of guessing.

**Highlights**

- **Any file type:** PDF (including scanned PDFs via offline OCR), Word, CSV/TSV, JSON, Markdown, text, logs, YAML and images.
- **Grounded answers with citations**, relevance gating to refuse off-topic questions, and friendly handling of greetings.
- **Hugging Face by default:** `Qwen/Qwen2.5-7B-Instruct` for answers, `BAAI/bge-small-en-v1.5` embeddings on your machine; any OpenAI-compatible provider also works, with an extractive fallback when the LLM is unavailable.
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
- **Evals:** a 22-case golden set runs in CI; the **Evals** tab can run dynamic RAG vs agent comparisons on fresh questions from your documents.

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
| Who picks the steps | **Code** — a fixed pipeline every time | **The model** — LangChain `create_agent` with a `search_documents` tool |
| Search query | Your question (plus the previous user turn on follow-ups) | A query the model writes (e.g. names instead of "he") |
| Greetings / help | Classified in code; no search | Model replies without searching |
| Searches per question | Exactly **1** (when not cached or small talk) | **1**, or **2** for broad questions (`OPSMIND_AGENT_MAX_SEARCHES`) |
| Speed | Faster — one retrieval + one LLM call | Slower — model may call search, then answer |
| UI | Answer + sources | Search steps above the answer, then answer + sources |

Switch with the **RAG / Agent** toggle above the chat, or `"mode": "rag"|"agent"` in the API. `OPSMIND_ANSWER_MODE` is the default when omitted.

### What RAG mode does (step by step)

All of this lives in [`app/rag/service.py`](app/rag/service.py) — predictable, easy to explain in an interview:

1. **Small talk** — greetings, thanks, and "what can you do?" are answered without searching ([`app/rag/smalltalk.py`](app/rag/smalltalk.py)).
2. **Cache** — standalone questions hit Redis (`opsmind:query:*`); case, spacing and trailing `?` are normalised. Follow-ups like "where does **he** work?" skip the cache and include recent chat turns in the LLM prompt.
3. **Retrieve** — embed the question (BGE locally), vector search in Qdrant (`retrieval_top_k`, default 20), **keyword boost** on overlaps, optional **rerank** (lexical by default), then **drop** chunks below `OPSMIND_RETRIEVAL_SCORE_THRESHOLD`. Broad questions get a few extra chunks of context.
4. **Refuse** — if nothing passes the threshold, a **fixed** refusal is returned (`model: none`). The LLM is not called, so it cannot hallucinate.
5. **Prepare excerpts** — retrieved text is numbered for citations; date ranges like `06/2026 – Present` get **pre-computed durations** so the model does not guess tenure ([`app/rag/dates.py`](app/rag/dates.py)).
6. **LLM** — system prompt + excerpts + question; temperature 0.1; must cite `[1]`, `[2]`, … ([`app/rag/llm.py`](app/rag/llm.py)). On failure or missing API config → **extractive fallback** (best-matching sentences only — you will see `Extractive fallback` in the UI, not a full written answer).
7. **Citations** — only indices the answer actually used; long answers that note one missing detail still cite the excerpts they used.
8. **Cache write** — non-follow-up answers are stored in Redis for an hour.

### What Agent mode adds

The model decides **when** and **how** to call `search_documents`, but **code still enforces the rules** ([`app/rag/agent.py`](app/rag/agent.py)):

- **Relevance threshold** inside the tool (same search as RAG).
- **Refusal** when searches find nothing relevant.
- **Unsearched guard** — if the model tries to answer a factual question **without** calling search, its draft is thrown away and **RAG mode runs instead**. The UI shows **"Agent skipped search — RAG answered instead"**. This stops answers from the model's memory (e.g. guessing an employer). It is **not** a bug; it is intentional.
- **Error guard** — agent crash or malformed tool output → RAG answers instead (`Agent failed — RAG answered instead`).
- **Search budget** — the tool is removed after 1 (or 2) searches so the model cannot loop.
- **Streaming** — tokens are hidden until at least one search returned chunks.

Guards are tested without a live LLM in [`tests/test_agent.py`](tests/test_agent.py).

**If you see extractive bullets** ("Here's what I found in…") for both modes, the **chat LLM is not running** — set `OPSMIND_HF_API_TOKEN` (and restart the API). See [SETUP_SECRETS.md](SETUP_SECRETS.md).

#### Why “Agent skipped search” appears sometimes

The chat model must **call** the `search_documents` tool before answering a factual question. Tool calling is harder than plain chat; models often reply directly from general knowledge instead. OpsMind records whether search ran (`run.queries`). If the question is not small talk and **no search happened**, the agent’s draft is **discarded** and RAG answers so you still get a document-grounded reply. Greetings and “what can you do?” are allowed without search. A stronger instruct model (e.g. Qwen2.5-7B on HF) skips search less often than a tiny local model; RAG avoids the issue entirely because search is always step 1.

## Features and capabilities

Use this as the full checklist of what OpsMind ships. Deeper behaviour for RAG and agent is in the sections above; setup is in [SETUP_SECRETS.md](SETUP_SECRETS.md).

| Area | What you get |
|------|----------------|
| **Documents** | Upload PDF (incl. scanned via OCR), Word, Markdown, text, HTML, CSV/JSON/logs/YAML, images. Sample runbooks seeded on startup. List and delete indexed docs; hash-based skip so unchanged files are not re-embedded. |
| **Search** | Hybrid retrieval: vector search (Qdrant) + keyword boost + lexical rerank (or cross-encoder). Relevance threshold and context slack; per-embedding-model collections; broad questions get extra chunks. |
| **Answering** | **RAG** (fixed pipeline) or **Agent** (LangChain `create_agent` + search tool). Streamed tokens (`POST /query/stream`). Follow-up questions use chat history; pronoun assumption note when needed. Date ranges annotated with pre-computed durations for tenure questions. |
| **Grounding** | Inline citations `[1]`…; refuse off-topic (`model: none`); extractive fallback if LLM unavailable; citations only from retrieved chunks. |
| **Agent guards** | Unsearched → RAG takeover; error → RAG takeover; search budget (1–2); refuse when tool finds nothing; no streaming until search returned data. |
| **Cache** | Redis answer cache (normalized questions); cleared on ingest/delete. Separate agent cache keys. |
| **UI — Chat** | RAG/Agent toggle; streamed answers; meta line (cache / RAG / agent / extractive / guards); sources expander; thumbs feedback; saved chats (sidebar, URL `?chat=`). |
| **UI — Documents** | Upload, seed runbooks, list chunks, remove document. |
| **UI — Monitoring** | Live metrics, latency breakdown, dependency health, alert counts, timeline, fire test alert. |
| **UI — Evals** | Run 1–20 questions generated fresh from your index each time; both modes answer; side-by-side scores and latency; history of past runs (Redis). |
| **Evals (CLI/CI)** | `evals/golden.json` (22 cases), optional `golden_resume.json` (5 hard cases); `python -m evals.runner`; CI gate on pass rate. |
| **Observability** | Prometheus metrics (per-stage latency, cache, LLM fallbacks, agent tool/guard counters, feedback, alerts). Grafana dashboard (26 panels). 16 Alertmanager rules; webhook to API; in-app popups and banner. |
| **Security** | Optional `X-API-Key`, rate limit (Redis), UI login, upload size/count limits, CORS, alert webhook token, structured errors with `request_id`. |
| **Connectors** | Local + seed work today; SharePoint, Google Drive, Confluence behind one interface (`needs_credentials` until configured). |
| **Models** | Default HF: Qwen2.5-7B-Instruct (answers), BAAI/bge-small-en-v1.5 (local embeddings). Offline hashing + lexical path for CI/corp firewall. Any OpenAI-compatible LLM. |
| **Delivery** | Docker Compose (Qdrant, Redis, Prometheus, Alertmanager, Grafana, optional app image); GitHub Actions (lint, tests, evals, smoke). |

**UI pages:** Chat · Documents · Evals · Monitoring (see [docs/OpsMind-Overview.pdf](docs/OpsMind-Overview.pdf) for a short printable overview).

## Quick start

Requires Python 3.11+ and Docker Desktop (for Qdrant, Redis and monitoring — **not** for AI models). All commands are PowerShell, run from the project folder.

**1. Get the code and install Python dependencies**

```powershell
git clone https://github.com/venkatcdm/OpsMind.git
cd OpsMind
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

**2. Add your Hugging Face token to `.env`** — create one at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens) (read access is enough):

```
OPSMIND_HF_API_TOKEN=hf_xxxxxxxx
```

The rest of the model settings in `.env.example` are already tuned for OpsMind. On first API start, `BAAI/bge-small-en-v1.5` downloads once for embeddings. Answers go to the HF Inference router (`Qwen/Qwen2.5-7B-Instruct`). Full detail: **[SETUP_SECRETS.md](SETUP_SECRETS.md)**.

**3. Start the backing services** (Qdrant, Redis, Prometheus, Alertmanager, Grafana):

```powershell
docker compose up -d
```

**4. Terminal 1: start the API.** Wait for `Application startup complete`.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

**5. Terminal 2: start the UI**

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

**Default: Hugging Face** (token in `OPSMIND_HF_API_TOKEN` — see [SETUP_SECRETS.md](SETUP_SECRETS.md)):

| Role | Model | Where it runs |
|---|---|---|
| Writes answers | `Qwen/Qwen2.5-7B-Instruct` | HF Inference router (`router.huggingface.co`) |
| Embeddings for search | `BAAI/bge-small-en-v1.5` | This machine (`sentence-transformers`) |
| Rerank (optional) | Lexical overlap (default) or `BAAI/bge-reranker-base` | Local if `OPSMIND_RERANKER_BACKEND=auto` |

Your **document chunks** stay in Qdrant on your machine. The **question and retrieved excerpts** are sent to the chat model when it writes an answer.

Each embedding model gets its own Qdrant collection (`opsmind_chunks__<model_slug>`). After changing `OPSMIND_EMBEDDING_MODEL`, re-index documents. Tune `OPSMIND_RETRIEVAL_SCORE_THRESHOLD` with `scripts/calibrate_threshold.py` (default **0.42** for bge-small).

Any OpenAI-compatible provider works by changing `OPSMIND_LLM_BASE_URL`, `OPSMIND_LLM_MODEL` and `OPSMIND_LLM_API_KEY`.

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
  - Latency: p95 time to first token over 25s, full answer over 45s — sized for HF router / laptop; tighten on a faster endpoint.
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

**Sample results** (22 main questions, 5 hard resume questions; exact scores depend on your LLM):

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
| `POST /evals/runs` | Start a dynamic RAG vs agent evaluation (`questions`: 1–20) |
| `GET /evals/runs` · `GET /evals/runs/{id}` | List or fetch evaluation results |
| `GET /healthz` / `GET /readyz` | Liveness / readiness probes |
| `GET /metrics` | Prometheus metrics |

## Tests

```powershell
pytest                          # unit tests (RAG, agent guards, dates, security, evals, streaming, alerts)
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
