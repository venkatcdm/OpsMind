# OpsMind — secrets and API keys (you fill these in)

Only paste real values into your local **`.env`** file (never commit `.env`). The sections below list what each variable is for and where to get it.

---

## Hugging Face token (recommended for answers + search)

OpsMind’s default setup uses Hugging Face for **writing answers** and for **downloading embedding weights**:

| Variable | What to put |
|----------|-------------|
| `OPSMIND_HF_API_TOKEN` | Token from [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens). A **read** token is enough for model downloads and the Inference router. |

With that token in `.env`, also keep the defaults from `.env.example`:

```
OPSMIND_LLM_BASE_URL=https://router.huggingface.co/v1
OPSMIND_LLM_MODEL=Qwen/Qwen2.5-7B-Instruct
OPSMIND_EMBEDDING_BACKEND=auto
OPSMIND_EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
```

- **Answers** go to Hugging Face’s OpenAI-compatible router. The token is sent only to `*.huggingface.co` (see `app/rag/llm.py`).
- **Embeddings** run on your machine via `sentence-transformers` the first time you start the API (the token is used only to download `BAAI/bge-small-en-v1.5`).
- **Document text** for search stays local in Qdrant. Only **questions and retrieved excerpts** are sent to the chat model when it writes an answer.

**Optional:** set `OPSMIND_LLM_API_KEY` instead of `OPSMIND_HF_API_TOKEN` if you use a different provider (OpenAI, Azure, Groq, etc.) — see below.

**After you change `OPSMIND_EMBEDDING_MODEL`:** restart the API and re-upload documents (or run **Add to knowledge base** / **Load sample runbooks**) so Qdrant gets vectors from the new model. Each model uses its own collection name automatically.

**Check it worked:** ask a question in Chat. Under the answer you should see `RAG · …` or `Agent · …` with a model name like `Qwen/Qwen2.5-7B-Instruct`, **not** `Extractive fallback`. On **Monitoring**, “Answers are written by: LLM” should be on.

---

## Access control (required before anyone else can reach OpsMind)

Generate a long random key in PowerShell:

```powershell
-join ((48..57)+(65..90)+(97..122) | Get-Random -Count 40 | % {[char]$_})
```

| Variable | What to put |
|----------|-------------|
| `OPSMIND_API_KEYS` | The key(s) the API accepts. Comma-separate several to rotate. |
| `OPSMIND_API_KEY` | The key the UI and eval runner send — one of the keys above. |
| `OPSMIND_UI_USERNAME` / `OPSMIND_UI_PASSWORD` | Login for the web UI. Set both to turn on the login page. |
| `GRAFANA_ADMIN_PASSWORD` | Grafana admin password (default `admin` — change it). |

With `OPSMIND_API_KEYS` empty the API logs a warning and accepts everyone — fine on your laptop, not on a server.

---

## Other LLM providers (instead of Hugging Face)

| Provider | `OPSMIND_LLM_BASE_URL` | `OPSMIND_LLM_MODEL` | `OPSMIND_LLM_API_KEY` |
|----------|------------------------|---------------------|-----------------------|
| **Azure OpenAI** | `https://<resource>.openai.azure.com/openai/v1` | deployment name, e.g. `gpt-4o-mini` | Azure Portal → Keys |
| **OpenAI** | `https://api.openai.com/v1` | `gpt-4o-mini` | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) |
| **Groq** | `https://api.groq.com/openai/v1` | `llama-3.1-8b-instant` | [console.groq.com/keys](https://console.groq.com/keys) |

Embeddings can stay on `OPSMIND_EMBEDDING_BACKEND=auto` with `OPSMIND_HF_API_TOKEN` for downloads only.

---

## Corporate network (Hugging Face blocked)

If `huggingface.co` is filtered, OpsMind falls back to **local hashing embeddings** at startup and logs a warning. For fully offline dev (same as CI):

```
OPSMIND_EMBEDDING_BACKEND=hashing
OPSMIND_RERANKER_BACKEND=lexical
OPSMIND_RETRIEVAL_SCORE_THRESHOLD=0.05
OPSMIND_LLM_BASE_URL=
```

You still get search and extractive answers; there is no cloud LLM without another provider from the table above.

---

## Alert notifications (optional)

Edit `ops/alertmanager/alertmanager.yml`: uncomment Slack or email, set `route.receiver`, restart `docker compose restart alertmanager`.

---

## SharePoint / Google Drive / Confluence (optional)

See the connector tables in the previous version of this file in git history, or the variable names in `.env.example`. Each connector returns `needs_credentials` until configured.

---

## Quick check

```powershell
Copy-Item .env.example .env
# Edit .env: set OPSMIND_HF_API_TOKEN=hf_...
```

Restart the API after any `.env` change.

For a full list of features (UI tabs, agent guards, evals, monitoring), see the **Features and capabilities** section in [README.md](README.md) and [docs/OpsMind-Overview.pdf](docs/OpsMind-Overview.pdf).