"""Gradio UI for OpsMind — talks to the FastAPI service."""

from __future__ import annotations

import html
import os

import gradio as gr
import httpx

from app.config import get_settings

SETTINGS = get_settings()
API_BASE = SETTINGS.api_base_url
API_KEY = SETTINGS.api_key
GRAFANA_URL = os.getenv("OPSMIND_GRAFANA_URL", "http://localhost:3000")
PROMETHEUS_URL = os.getenv("OPSMIND_PROMETHEUS_URL", "http://localhost:9090")

EXAMPLES = [
    "Hello! What can you help me with?",
    "Pods are restarting with exit code 137, what do I do?",
    "What happens when Redis is unavailable?",
]

FILE_TYPES = [
    ".pdf", ".docx", ".md", ".txt", ".html", ".csv", ".tsv", ".json",
    ".log", ".yaml", ".yml", ".png", ".jpg", ".jpeg",
]

CSS = """
.om-card {border:1px solid #e5e7eb;border-radius:10px;padding:14px 16px;background:#fff;}
.om-card h4 {margin:0 0 4px;font-size:13px;color:#6b7280;font-weight:500;}
.om-card .v {font-size:26px;font-weight:600;color:#111827;}
.om-card .s {font-size:12px;color:#6b7280;}
.om-grid {display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:6px 0 14px;}
.om-pill {display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;margin-right:6px;}
.om-ok {background:#dcfce7;color:#166534;} .om-bad {background:#fee2e2;color:#991b1b;}
.om-muted {background:#f3f4f6;color:#374151;}
.om-table {width:100%;border-collapse:collapse;font-size:13px;}
.om-table th {text-align:left;background:#f9fafb;padding:6px 8px;color:#374151;}
.om-table td {border-top:1px solid #f1f5f9;padding:6px 8px;}
.om-help {color:#6b7280;font-size:13px;}
"""


def _client(timeout: float = 120.0) -> httpx.Client:
    headers = {"X-API-Key": API_KEY} if API_KEY else {}
    return httpx.Client(base_url=API_BASE, timeout=timeout, headers=headers)


def _api_error(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 401:
            return "The API rejected the UI's key — set `OPSMIND_API_KEY` to one of `OPSMIND_API_KEYS`."
        if code == 429:
            return "Too many requests — please wait a minute and try again."
        try:
            return exc.response.json().get("detail", str(exc))
        except ValueError:
            return str(exc)
    if isinstance(exc, httpx.ConnectError):
        return f"Cannot reach the API at `{API_BASE}`."
    return str(exc)


def _fetch_summary() -> dict | None:
    try:
        with _client(15.0) as client:
            response = client.get("/ops/summary")
            response.raise_for_status()
            return response.json()
    except Exception:  # noqa: BLE001
        return None


def _pill(ok: bool | None, label: str) -> str:
    if ok is None:
        return f'<span class="om-pill om-muted">{label}: unknown</span>'
    cls, text = ("om-ok", "up") if ok else ("om-bad", "down")
    return f'<span class="om-pill {cls}">{label}: {text}</span>'


def status_bar() -> str:
    summary = _fetch_summary()
    if summary is None:
        return (
            _pill(False, "API")
            + f'<span class="om-help">Cannot reach the API at {API_BASE}. '
            "Start it with <code>python -m app.main</code>.</span>"
        )
    deps = summary["dependencies"]
    chunks = summary["knowledge_base"]["indexed_chunks"]
    return (
        _pill(True, "API")
        + _pill(deps["redis"]["ok"], "Cache (Redis)")
        + _pill(deps["qdrant"]["ok"], "Vector DB (Qdrant)")
        + f'<span class="om-pill om-muted">Indexed chunks: {chunks if chunks is not None else "?"}</span>'
        + f'<span class="om-pill om-muted">Answer mode: {summary["answer_mode"]}</span>'
    )


# ---------- Ask ----------

def ask(question: str) -> str:
    question = (question or "").strip()
    if len(question) < 3:
        return "Please type a question of at least a few words."
    try:
        with _client() as client:
            response = client.post("/query", json={"question": question})
            response.raise_for_status()
            result = response.json()
    except Exception as exc:  # noqa: BLE001
        return f"**Request failed:** {_api_error(exc)}"

    answer = result.get("answer") or "(empty answer)"
    model = result.get("model")
    if model == "smalltalk":
        return answer

    lines = [answer]
    citations = result.get("citations") or []
    if citations:
        unique = list(dict.fromkeys((c.get("title"), c.get("url")) for c in citations))
        lines.append("\n**Sources**")
        lines.extend(f"- {title} — `{url}`" for title, url in unique)

    writer = {
        "extractive": "key passages (no LLM configured)",
        "none": "no matching documents",
    }.get(model, model.removeprefix("llm:") if model else "unknown")
    meta = ["from cache" if result.get("cache_hit") else "fresh", f"written by: {writer}"]
    if isinstance(result.get("top_score"), (int, float)):
        meta.append(f"match score {result['top_score']:.2f}")
    lines.append(f"\n<sub>{' · '.join(meta)}</sub>")
    return "\n".join(lines)


def chat_respond(message: str, history: list):
    history = list(history or [])
    if not (message or "").strip():
        return history, "", message
    history.append({"role": "user", "content": message})
    history.append({"role": "assistant", "content": ask(message)})
    return history, "", message


def send_feedback(last_question: str, vote: str) -> str:
    if not last_question:
        return "Ask a question first, then rate the answer."
    try:
        with _client(15.0) as client:
            client.post("/feedback", json={"question": last_question, "vote": vote}).raise_for_status()
        return "Thanks — feedback recorded." if vote == "up" else "Thanks — we'll use this to improve answers."
    except Exception as exc:  # noqa: BLE001
        return f"Could not send feedback: {_api_error(exc)}"


# ---------- Knowledge base ----------

def upload_files(file_paths) -> str:
    if not file_paths:
        return "Choose one or more files first."
    handles = []
    try:
        files = []
        for path in file_paths:
            fh = open(path, "rb")  # noqa: SIM115
            handles.append(fh)
            files.append(("files", (os.path.basename(path), fh)))
        with _client(300.0) as client:
            response = client.post("/ingest/local", files=files)
            response.raise_for_status()
            r = response.json()
        parts = [f"Done. Added **{r.get('ingested_chunks', 0)}** chunks."]
        if r.get("skipped_documents"):
            parts.append(f"{r['skipped_documents']} file(s) already indexed with the same content — skipped.")
        if r.get("no_text_documents"):
            parts.append(f"{r['no_text_documents']} file(s) had no readable text.")
        if r.get("failed_documents"):
            parts.append(f"{r['failed_documents']} file(s) failed.")
        if r.get("errors"):
            parts.append("\n\nDetails: " + "; ".join(r["errors"]))
        return " ".join(parts)
    except Exception as exc:  # noqa: BLE001
        return f"Upload failed: {_api_error(exc)}"
    finally:
        for h in handles:
            h.close()


def resync_seed() -> str:
    try:
        with _client(300.0) as client:
            response = client.post("/ingest/seed")
            response.raise_for_status()
            r = response.json()
        return (
            f"Sample documents synced. Added **{r.get('ingested_chunks', 0)}** chunks; "
            f"{r.get('skipped_documents', 0)} unchanged document(s) skipped."
        )
    except Exception as exc:  # noqa: BLE001
        return f"Sync failed: {_api_error(exc)}"


def _documents() -> list[dict]:
    with _client(30.0) as client:
        response = client.get("/documents")
        response.raise_for_status()
        return response.json()["documents"]


def documents_view():
    """Table of indexed documents plus the choices for the delete dropdown."""
    try:
        docs = _documents()
    except Exception as exc:  # noqa: BLE001
        return f"Could not load documents: {_api_error(exc)}", gr.update(choices=[], value=None)
    if not docs:
        return "No documents indexed yet.", gr.update(choices=[], value=None)
    rows = "".join(
        f"<tr><td>{html.escape(str(d['title']))}</td><td>{html.escape(str(d['source']))}</td>"
        f"<td>{d['chunks']}</td></tr>"
        for d in docs
    )
    table = (
        '<table class="om-table"><tr><th>Document</th><th>Source</th><th>Chunks</th></tr>'
        + rows + "</table>"
    )
    choices = [(f"{d['title']} ({d['source']})", d["doc_id"]) for d in docs]
    return table, gr.update(choices=choices, value=None)


def delete_document(doc_id: str | None) -> str:
    if not doc_id:
        return "Pick a document to delete first."
    try:
        with _client(30.0) as client:
            response = client.delete(f"/documents/{doc_id}")
            response.raise_for_status()
            r = response.json()
        return f"Deleted **{r['title']}** ({r['chunks']} chunks). It will no longer be used in answers."
    except Exception as exc:  # noqa: BLE001
        return f"Delete failed: {_api_error(exc)}"


def sources_table() -> str:
    try:
        with _client(15.0) as client:
            status = client.get("/ingest/status").json()
    except Exception as exc:  # noqa: BLE001
        return f"Could not load sources: {exc}"

    labels = {
        "seed": "Sample documents (built in)",
        "local": "Uploaded files",
        "sharepoint": "SharePoint",
        "google_drive": "Google Drive",
        "confluence": "Confluence",
    }
    configured = status.get("connectors", {})
    configured["local"] = True
    rows = []
    for item in status.get("last_sync", []):
        src = item["source"]
        last = item.get("last_sync") or {}
        if not configured.get(src, False):
            state = '<span class="om-pill om-muted">needs keys — see SETUP_SECRETS.md</span>'
        elif last.get("status") in (None, "ok"):
            state = '<span class="om-pill om-ok">ready</span>'
        else:
            state = f'<span class="om-pill om-bad">{last.get("status")}</span>'
        result = f"{last.get('ingested_chunks', 0)} chunks added" if last else "never synced"
        rows.append(f"<tr><td>{labels.get(src, src)}</td><td>{state}</td><td>{result}</td></tr>")
    return (
        '<table class="om-table"><tr><th>Source</th><th>Status</th><th>Last sync</th></tr>'
        + "".join(rows)
        + "</table>"
    )


# ---------- Monitoring ----------

def _card(title: str, value, sub: str = "") -> str:
    return f'<div class="om-card"><h4>{title}</h4><div class="v">{value}</div><div class="s">{sub}</div></div>'


def monitoring_view() -> tuple[str, str]:
    summary = _fetch_summary()
    if summary is None:
        return (f"<p>Cannot reach the API at {API_BASE}.</p>", "")
    m = summary["metrics"]
    ratio = m["cache_hit_ratio"]
    score = m["avg_retrieval_score"]
    cards = (
        '<div class="om-grid">'
        + _card("Questions answered", m["questions_answered"], "since the API started")
        + _card("Cache hit ratio", f"{ratio:.0%}" if ratio is not None else "—", "repeat questions served instantly")
        + _card("Unanswered (knowledge gaps)", m["no_answer"], "questions the documents did not cover")
        + _card("Avg match score", f"{score:.2f}" if score is not None else "—", "how well documents matched")
        + _card("Answers without LLM", m["llm_fallbacks"], "LLM not configured or unavailable")
        + _card("Helpful 👍", m["feedback_up"], "user feedback")
        + _card("Not helpful 👎", m["feedback_down"], "user feedback")
        + _card("Indexed chunks", summary["knowledge_base"]["indexed_chunks"] or 0, "searchable pieces of text")
        + "</div>"
        + f'<p class="om-help">Answers are written by: <b>{summary["answer_mode"]}</b></p>'
    )
    stage_names = {
        "cache": "Cache lookup", "embed": "Understand question", "search": "Search documents",
        "rerank": "Rank results", "llm": "Write answer", "total": "Total (new question)",
        "smalltalk": "Greeting / small talk",
    }
    lat = m["avg_latency_ms_by_stage"]
    if lat:
        rows = "".join(
            f"<tr><td>{stage_names.get(s, s)}</td><td>{v} ms</td></tr>"
            for s, v in sorted(lat.items(), key=lambda kv: list(stage_names).index(kv[0]) if kv[0] in stage_names else 99)
        )
        latency = f'<table class="om-table"><tr><th>Step</th><th>Average time</th></tr>{rows}</table>'
    else:
        latency = '<p class="om-help">No questions asked yet — ask one in the first tab.</p>'
    return cards, latency


# ---------- Layout ----------

def build_ui() -> gr.Blocks:
    with gr.Blocks(title="OpsMind — Ask your documents") as demo:
        gr.Markdown(
            "# OpsMind — Ask your documents\n"
            "Upload any documents, ask questions in plain English, and get answers grounded in "
            "those documents with the sources shown — monitored like a production service."
        )
        status = gr.HTML(status_bar())

        with gr.Tabs():
            with gr.Tab("1 · Ask OpsMind"):
                gr.Markdown(
                    '<p class="om-help">Ask anything about your uploaded documents. '
                    "OpsMind answers only from them and says so when they don't cover your question.</p>"
                )
                chatbot = gr.Chatbot(label="Conversation", height=440)
                with gr.Row():
                    msg = gr.Textbox(
                        placeholder="Ask a question about your documents…",
                        show_label=False, scale=5, lines=1,
                    )
                    send = gr.Button("Ask", variant="primary", scale=1)
                gr.Examples(EXAMPLES, inputs=msg, label="Try an example")
                last_q = gr.State("")
                with gr.Row():
                    up = gr.Button("👍 Helpful", size="sm")
                    down = gr.Button("👎 Not helpful", size="sm")
                    clear = gr.Button("Clear conversation", size="sm")
                fb = gr.Markdown()

                send.click(chat_respond, [msg, chatbot], [chatbot, msg, last_q])
                msg.submit(chat_respond, [msg, chatbot], [chatbot, msg, last_q])
                up.click(lambda q: send_feedback(q, "up"), last_q, fb)
                down.click(lambda q: send_feedback(q, "down"), last_q, fb)
                clear.click(lambda: ([], ""), None, [chatbot, fb])

            with gr.Tab("2 · Knowledge base"):
                gr.Markdown(
                    "### Where answers come from\n"
                    '<p class="om-help">OpsMind only knows what is indexed here. Upload PDF (including '
                    "scanned), Word, Markdown, text, HTML, CSV, JSON, log files or images.</p>"
                )
                sources = gr.HTML(sources_table())
                gr.Markdown("### Add documents")
                files = gr.File(label="Documents", file_count="multiple", type="filepath",
                                file_types=FILE_TYPES)
                with gr.Row():
                    upload_btn = gr.Button("Upload and index", variant="primary")
                    seed_btn = gr.Button("Re-sync sample documents")
                    refresh_src = gr.Button("Refresh sources")
                kb_out = gr.Markdown()
                gr.Markdown("### Indexed documents")
                docs_table = gr.HTML()
                with gr.Row():
                    doc_pick = gr.Dropdown(label="Remove a document", choices=[], scale=4)
                    delete_btn = gr.Button("Delete", variant="stop", scale=1)
                upload_btn.click(upload_files, files, kb_out).then(sources_table, None, sources).then(
                    documents_view, None, [docs_table, doc_pick])
                seed_btn.click(resync_seed, None, kb_out).then(sources_table, None, sources).then(
                    documents_view, None, [docs_table, doc_pick])
                refresh_src.click(sources_table, None, sources).then(
                    documents_view, None, [docs_table, doc_pick])
                delete_btn.click(delete_document, doc_pick, kb_out).then(
                    documents_view, None, [docs_table, doc_pick])

            with gr.Tab("3 · Monitoring"):
                gr.Markdown(
                    "### Live service health\n"
                    '<p class="om-help">Refreshes every 10 seconds. For history and alerts, open the full dashboards below.</p>'
                )
                cards = gr.HTML()
                gr.Markdown("### Where the time goes")
                latency = gr.HTML()
                gr.Markdown(
                    "### Full dashboards\n"
                    f"- **Grafana dashboard** (charts over time): [{GRAFANA_URL}]({GRAFANA_URL}) — viewing needs no login\n"
                    f"- **Prometheus** (raw metrics and alert rules): [{PROMETHEUS_URL}/alerts]({PROMETHEUS_URL}/alerts)\n"
                    f"- **Raw metrics endpoint**: [{API_BASE}/metrics]({API_BASE}/metrics)\n"
                    f"- **API documentation**: [{API_BASE}/docs]({API_BASE}/docs)"
                )
                refresh_mon = gr.Button("Refresh now")
                refresh_mon.click(monitoring_view, None, [cards, latency])

            with gr.Tab("4 · How it works"):
                gr.Markdown(
                    "### When you upload a document\n"
                    "The text is extracted (scanned PDFs and images are read with OCR), split into "
                    "overlapping chunks, turned into vectors, and stored in the Qdrant vector database. "
                    "Unchanged files are detected by a content hash and skipped.\n\n"
                    "### What happens when you ask a question\n"
                    "1. **Small talk** — greetings and \"what can you do?\" get a direct reply.\n"
                    "2. **Cache check** — if the same question was asked recently, the saved answer is returned instantly (Redis).\n"
                    "3. **Search** — the question is matched against every indexed chunk (Qdrant).\n"
                    "4. **Rank and filter** — the best chunks are re-ordered; if none is relevant enough, OpsMind says it doesn't know instead of guessing.\n"
                    "5. **Answer** — an LLM writes the answer from only those chunks. With no LLM configured, OpsMind shows the most relevant passages instead.\n"
                    "6. **Sources** — every answer lists the documents it came from.\n\n"
                    "### Monitoring\n"
                    "Every step is timed and counted. The **Monitoring** tab shows the live numbers; "
                    "**Grafana** shows them over time; **Prometheus** holds the alert rules "
                    "(API down, slow answers, too many unanswered questions).\n\n"
                    "### Connecting company sources\n"
                    "SharePoint, Google Drive and Confluence need credentials. "
                    "See `SETUP_SECRETS.md` in the project folder for exactly what to paste into `.env`."
                )

        timer = gr.Timer(10)
        timer.tick(monitoring_view, None, [cards, latency])
        timer.tick(status_bar, None, status)
        demo.load(monitoring_view, None, [cards, latency])
        demo.load(documents_view, None, [docs_table, doc_pick])

    return demo


def main() -> None:
    auth = None
    if SETTINGS.ui_username and SETTINGS.ui_password:
        auth = (SETTINGS.ui_username, SETTINGS.ui_password)
    build_ui().launch(
        server_name=os.getenv("OPSMIND_UI_HOST", "127.0.0.1"),
        server_port=SETTINGS.ui_port,
        share=False,
        auth=auth,
        css=CSS,
        theme=gr.themes.Soft(),
    )


if __name__ == "__main__":
    main()