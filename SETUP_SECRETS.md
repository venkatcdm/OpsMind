# OpsMind — secrets and API keys (you fill these in)

Only paste real values into your local **`.env`** file (never commit `.env`). Everything else in OpsMind runs without these keys using **local hashing embeddings**, **lexical rerank**, **extractive answers**, and the **sample documents**.

---

## Corporate network note (Hugging Face blocked)

If downloads from `huggingface.co` are filtered (common on corp networks), OpsMind **auto-falls back** to local hashing embeddings. You do **not** need a key for that.

Optional override in `.env`:

```
OPSMIND_EMBEDDING_BACKEND=hashing
OPSMIND_RERANKER_BACKEND=lexical
```

---

## LLM that writes the answers (strongly recommended for demos)

Without these, OpsMind shows the most relevant passages instead of a written answer. Any provider with an OpenAI-compatible `/chat/completions` API works — pick **one** row and paste the three values into `.env`, then restart the API.

| Provider | `OPSMIND_LLM_BASE_URL` | `OPSMIND_LLM_MODEL` | `OPSMIND_LLM_API_KEY` |
|----------|------------------------|---------------------|-----------------------|
| **Azure OpenAI** (likely allowed on a corporate network) | `https://<your-resource>.openai.azure.com/openai/v1` | your **deployment name**, e.g. `gpt-4o-mini` | Azure Portal → your OpenAI resource → Keys and Endpoint |
| **OpenAI** | `https://api.openai.com/v1` | `gpt-4o-mini` | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) |
| **Groq** (free tier) | `https://api.groq.com/openai/v1` | `llama-3.1-8b-instant` | [console.groq.com/keys](https://console.groq.com/keys) |
| **Hugging Face** (blocked on your current network) | `https://router.huggingface.co/v1` | `Qwen/Qwen2.5-7B-Instruct` | [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens) |
| **Ollama** (runs on your laptop, no key) | `http://localhost:11434/v1` | e.g. `llama3.2` (after `ollama pull llama3.2`) | leave empty |

Check it worked: the **Monitoring** tab shows "Answers are written by: LLM (…)", and each chat answer says "written by: <model>". If the LLM call fails, OpsMind falls back to passages and counts it under "Answers without LLM".

---

## SharePoint connector (optional)

| Variable | Where to get it |
|----------|-----------------|
| `OPSMIND_SHAREPOINT_TENANT_ID` | Azure Portal → Microsoft Entra ID → Overview → Tenant ID |
| `OPSMIND_SHAREPOINT_CLIENT_ID` | App registration → Application (client) ID |
| `OPSMIND_SHAREPOINT_CLIENT_SECRET` | App registration → Certificates & secrets → New client secret |
| `OPSMIND_SHAREPOINT_SITE_URL` | Full site URL, e.g. `https://contoso.sharepoint.com/sites/OnCallRunbooks` |
| `OPSMIND_SHAREPOINT_DRIVE_PATH` | Folder inside the default drive, e.g. `/Runbooks` |

App registration needs **Microsoft Graph** application permissions (admin consent): `Sites.Read.All` or delegated `Sites.Read.All` / `Files.Read.All` depending on your setup.

---

## Google Drive connector (optional)

| Variable | Where to get it |
|----------|-----------------|
| `OPSMIND_GOOGLE_SERVICE_ACCOUNT_JSON` | Path to a service account JSON key file from [Google Cloud Console](https://console.cloud.google.com/) → IAM → Service accounts → Keys |
| `OPSMIND_GOOGLE_DRIVE_FOLDER_ID` | Drive folder ID from the folder URL |

Share the Drive folder with the service account email (`...@....iam.gserviceaccount.com`).

---

## Confluence connector (optional)

| Variable | Where to get it |
|----------|-----------------|
| `OPSMIND_CONFLUENCE_URL` | Base URL, e.g. `https://yourcompany.atlassian.net/wiki` |
| `OPSMIND_CONFLUENCE_EMAIL` | Atlassian account email |
| `OPSMIND_CONFLUENCE_API_TOKEN` | [Atlassian API tokens](https://id.atlassian.com/manage-profile/security/api-tokens) |

Optional: `OPSMIND_CONFLUENCE_SPACE_KEY` to limit sync to one space.

---

## Quick check

```powershell
# Copy template, then edit .env
copy .env.example .env
```

Restart the API after changing `.env`.