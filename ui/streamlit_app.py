"""OpsMind web UI (Streamlit). Run: streamlit run ui/streamlit_app.py"""

import hmac
import html
import json
from datetime import datetime
from pathlib import Path

import httpx
import pandas as pd
import streamlit as st

from app.config import get_settings

SETTINGS = get_settings()
API_BASE = SETTINGS.api_base_url
API_KEY = SETTINGS.api_key

st.set_page_config(page_title="OpsMind", page_icon=":material/neurology:", layout="wide")

st.markdown(f"<style>{(Path(__file__).parent / 'theme.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)

SUGGESTIONS = [
    "Where is Venkat currently working?",
    "Pods are restarting with exit code 137, what do I do?",
    "What do I do when Redis is degraded?",
    "What projects has Venkat built and how accurate were they?",
]
MODES = {"rag": "RAG", "agent": "Agent"}


# ---------- API ----------

def _client(timeout: float = 30.0) -> httpx.Client:
    headers = {"X-API-Key": API_KEY} if API_KEY else {}
    if st.session_state.get("username"):
        headers["X-OpsMind-User"] = st.session_state.username
    return httpx.Client(base_url=API_BASE, timeout=timeout, headers=headers)


def _api_error(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 401:
            return "The API rejected the UI's key. Set OPSMIND_API_KEY to one of OPSMIND_API_KEYS."
        if code == 429:
            return "Too many requests. Please wait a minute and try again."
        try:
            return str(exc.response.json().get("detail", exc))
        except ValueError:
            return str(exc)
    if isinstance(exc, httpx.ConnectError):
        return f"Cannot reach the OpsMind API at {API_BASE}. Is it running?"
    if isinstance(exc, httpx.TimeoutException):
        return "The model took too long to respond. Please try again."
    return str(exc)


@st.cache_data(ttl=5, show_spinner=False)
def fetch_summary() -> dict | None:
    try:
        with _client(15.0) as client:
            response = client.get("/ops/summary")
            response.raise_for_status()
            return response.json()
    except Exception:  # noqa: BLE001
        return None


@st.cache_data(ttl=5, show_spinner=False)
def fetch_documents() -> list[dict]:
    with _client() as client:
        response = client.get("/documents")
        response.raise_for_status()
        return response.json()["documents"]


def refresh() -> None:
    fetch_summary.clear()
    fetch_documents.clear()


# ---------- Auth ----------

def login_gate() -> bool:
    if not (SETTINGS.ui_username and SETTINGS.ui_password) or st.session_state.get("authed"):
        return True
    with st.container(key="login"):
        page_title("Sign in to OpsMind", "Ask questions about your documents.")
        with st.form("login_form"):
            user = st.text_input("Username")
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Sign in", type="primary", width="stretch"):
                ok = hmac.compare_digest(user.encode(), SETTINGS.ui_username.encode()) and hmac.compare_digest(
                    password.encode(), SETTINGS.ui_password.encode()
                )
                st.session_state.authed = ok
                if ok:
                    st.session_state.username = user
                    st.rerun()
                st.error("Wrong username or password.")
    return False


# ---------- Shared pieces ----------

def esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""))


def markup(content: str) -> None:
    st.markdown(content, unsafe_allow_html=True)


def page_title(title: str, sub: str) -> None:
    markup(f'<div class="om-title">{esc(title)}</div><div class="om-sub">{esc(sub)}</div>')


def heading(text: str) -> None:
    markup(f'<div class="om-h2">{esc(text)}</div>')


def cards(items: list[tuple]) -> None:
    """A responsive grid of (label, value, note[, tone]) cards."""
    cells = "".join(
        f'<div class="om-card {tone[0] if tone else ""}"><div class="k">{esc(k)}</div><div class="v">{esc(v)}</div>'
        f'<div class="s">{esc(note)}</div></div>'
        for k, v, note, *tone in items
    )
    markup(f'<div class="om-grid">{cells}</div>')


def duration(ms: float | None) -> str:
    if ms is None:
        return "—"
    return f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def chip(text: str, tone: str = "") -> str:
    return f'<span class="om-chip {tone}">{esc(text)}</span>'


def answer_meta(result: dict) -> str:
    """One line under each answer saying how it was produced."""
    model = result.get("model") or ""
    took = duration(result.get("latency_ms"))
    searches = result.get("agent_searches")
    out = []
    if result.get("cache_hit"):
        out.append(chip(f"Cache hit · served from Redis in {took}", "good"))
    elif model == "none":
        out.append(chip("Not in your documents, so no answer was guessed", "warn"))
    elif model == "smalltalk" or (model.startswith("agent:") and not searches):
        out.append(chip("No search needed"))
    elif model.startswith("agent:"):
        out.append(chip(f"Agent · {took}", "accent"))
    elif model == "extractive":
        out.append(chip(f"Extractive fallback · {took}", "warn"))
    else:
        out.append(chip(f"RAG · {took}", "accent"))
    guard = result.get("agent_guard")
    if guard == "unsearched":
        out.append(chip("Agent skipped search — RAG answered instead", "warn"))
    elif guard == "error":
        out.append(chip("Agent failed — RAG answered instead", "warn"))
    elif guard:
        out.append(chip("RAG pipeline used instead of agent", "warn"))
    if ":" in model:
        out.append(f"<span>{esc(model.split(':', 1)[1])}</span>")
    if result.get("top_score") is not None and result.get("citations"):
        out.append(f"<span>relevance {result['top_score']:.2f}</span>")
    if model == "extractive" and not guard:
        out.append("<span>LLM unavailable — check OPSMIND_HF_API_TOKEN in SETUP_SECRETS.md</span>")
    return f'<div class="om-meta">{"".join(out)}</div>'


def agent_steps(searches: list[str]) -> str:
    return "".join(f'<div class="om-step">Searched for <b>{esc(q)}</b></div>' for q in searches)


def render_sources(citations: list[dict]) -> None:
    if not citations:
        return
    with st.expander(f"{len(citations)} source{'s' if len(citations) > 1 else ''}", icon=":material/description:"):
        markup("".join(
            f'<div class="om-src"><div class="t">[{c["index"]}] {esc(c.get("title"))}'
            f'<span>relevance {c.get("score", 0):.2f}</span></div><div class="x">{esc(c.get("snippet"))}…</div></div>'
            for c in citations
        ))


def render_meta(result: dict, key: str) -> None:
    markup(answer_meta(result))
    render_sources(result.get("citations") or [])
    if not result.get("citations"):
        return
    vote = st.feedback("thumbs", key=f"fb_{key}")
    if vote is not None and not st.session_state.get(f"sent_{key}"):
        st.session_state[f"sent_{key}"] = True
        try:
            with _client() as client:
                client.post(
                    "/feedback",
                    json={"question": result.get("question", "")[:2000], "vote": "up" if vote else "down"},
                ).raise_for_status()
            st.toast("Thanks for the feedback.", icon=":material/check:")
        except Exception as exc:  # noqa: BLE001
            st.toast(_api_error(exc), icon=":material/error:")


# ---------- Alerts ----------

def fetch_alerts() -> dict | None:
    try:
        with _client(10.0) as client:
            response = client.get("/alerts")
            response.raise_for_status()
            return response.json()
    except Exception:  # noqa: BLE001
        return None


@st.fragment(run_every=10)
def alert_watch() -> None:
    """Polls every 10s on every page: pops up newly fired or resolved alerts and shows a banner while any fire."""
    data = fetch_alerts()
    if data is None:
        return
    seen: dict = st.session_state.setdefault("seen_alerts", {})
    first_poll = not st.session_state.get("alerts_polled")
    st.session_state.alerts_polled = True
    active = {a["fingerprint"]: a for a in data["active"]}
    for fp, a in active.items():
        if fp not in seen:
            st.toast(f"**Alert fired: {a['name']}**\n\n{a['summary']}", icon=":material/notifications_active:",
                     duration="long")
    for fp, a in seen.items():
        if fp not in active and not first_poll:
            st.toast(f"**Resolved: {a['name']}**", icon=":material/check_circle:")
    st.session_state.seen_alerts = active
    if active:
        markup("".join(
            f'<div class="om-alert"><b>{esc(a["name"])}</b><span>{esc(a["summary"])}</span></div>'
            for a in active.values()
        ))


# ---------- Saved conversations ----------

def list_chats() -> list[dict]:
    try:
        with _client(10.0) as client:
            response = client.get("/conversations")
            response.raise_for_status()
            return response.json()["conversations"]
    except Exception:  # noqa: BLE001
        return []


def start_new_chat() -> None:
    st.session_state.conv_id = None
    st.session_state.conv_title = None
    st.session_state.messages = []
    st.query_params.pop("chat", None)


def open_requested_chat() -> None:
    """Load the chat in the URL (?chat=...) from the API, the source of truth, so reloads and reopened links resume it."""
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("conv_id", None)
    wanted = st.query_params.get("chat") or st.session_state.conv_id
    if not wanted:
        return
    try:
        with _client(10.0) as client:
            response = client.get(f"/conversations/{wanted}")
            response.raise_for_status()
            conv = response.json()
        st.session_state.conv_id = wanted
        st.session_state.messages = conv["messages"]
        st.session_state.conv_title = conv.get("title")
        st.query_params["chat"] = wanted
    except Exception:  # noqa: BLE001
        st.toast("That chat no longer exists. Starting a new one.", icon=":material/info:")
        start_new_chat()


def ensure_chat_id() -> str | None:
    """Create the saved chat before its first question; the API then stores every answer in it."""
    if st.session_state.conv_id:
        return st.session_state.conv_id
    try:
        with _client(10.0) as client:
            response = client.post("/conversations", json={"messages": []})
            response.raise_for_status()
        st.session_state.conv_id = response.json()["id"]
        st.query_params["chat"] = st.session_state.conv_id
    except Exception as exc:  # noqa: BLE001
        st.toast(f"This chat won't be saved: {_api_error(exc)}", icon=":material/error:")
    return st.session_state.conv_id


def _ago(ts: float) -> str:
    delta = datetime.now().timestamp() - ts
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    return datetime.fromtimestamp(ts).strftime("%d %b")


def status_line(summary: dict | None) -> str:
    if summary is None:
        return '<div class="om-status"><span class="om-dot bad"></span>API offline</div>'
    down = [name.title() for name, d in summary["dependencies"].items() if not d["ok"]]
    if down:
        return f'<div class="om-status"><span class="om-dot warn"></span>{esc(", ".join(down))} unavailable</div>'
    return '<div class="om-status"><span class="om-dot"></span>All systems running</div>'


def chat_sidebar() -> None:
    with st.sidebar:
        if st.button("New chat", icon=":material/add:", width="stretch"):
            start_new_chat()
            st.rerun()
        chats = list_chats()
        if chats:
            markup('<div class="om-side-h">Recent</div>')
        with st.container(key="chats"):
            for c in chats[:15]:
                current = c["id"] == st.session_state.conv_id
                if st.button(c["title"], key=f"{'current' if current else 'chat'}_{c['id']}", width="stretch",
                             help=f"{c['messages']} messages · {_ago(c['updated_at'])}"):
                    st.query_params["chat"] = c["id"]
                    st.rerun()


# ---------- Pages ----------

def chat_page() -> None:
    open_requested_chat()
    try:
        chat_body()
    finally:
        # Drawn last so a chat saved during this run is already listed.
        chat_sidebar()


def chat_bar() -> str:
    """Chat title, delete button and the RAG / Agent switch. Returns the chosen mode."""
    st.session_state.setdefault("mode", (fetch_summary() or {}).get("pipeline", "rag"))
    with st.container(key="chatbar", horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        markup(f'<div class="om-chat-title">{esc(st.session_state.get("conv_title") or "New chat")}</div>')
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="right", width="content"):
            if st.session_state.conv_id and st.button(
                "", icon=":material/delete:", type="tertiary", help="Delete this chat", key="delete_chat"
            ):
                try:
                    with _client() as client:
                        client.delete(f"/conversations/{st.session_state.conv_id}").raise_for_status()
                except Exception as exc:  # noqa: BLE001
                    st.toast(_api_error(exc), icon=":material/error:")
                start_new_chat()
                st.rerun()
            picked = st.segmented_control(
                "Answer mode", list(MODES), format_func=MODES.get, default=st.session_state.mode,
                key="mode_picker", label_visibility="collapsed",
                help="RAG always searches once, then answers. Agent lets the model decide what to search for.",
            )
    st.session_state.mode = picked or st.session_state.mode
    return st.session_state.mode


def stream_answer(prompt: str, history: list[dict], conv_id: str | None, mode: str, status, text) -> dict:
    """Show searches and tokens as they arrive and return the API's final result."""
    shown, searches = "", []
    body = {"question": prompt, "history": history, "conversation_id": conv_id, "mode": mode}
    with _client(300.0) as client, client.stream("POST", "/query/stream", json=body) as response:
        if response.is_error:
            response.read()
        response.raise_for_status()
        for line in response.iter_lines():
            if not line:
                continue
            event = json.loads(line)
            if event["type"] == "status":
                searches.append(event["text"])
                status.markdown(agent_steps(searches), unsafe_allow_html=True)
            elif event["type"] == "token":
                shown += event["text"]
                text.markdown(shown + " ▍")
            elif event["type"] == "replace":
                shown = event["text"]
                text.markdown(shown)
            elif event["type"] == "done":
                return event["result"]
    raise RuntimeError("The answer was cut off before it finished. Please try again.")


def chat_body() -> None:
    messages: list[dict] = st.session_state.messages
    mode = chat_bar()
    thread = st.container(key="chat")

    with thread:
        welcome = st.empty()
        if not messages:
            with welcome.container():
                markup('<div class="om-welcome"><h1>What do you want to know?</h1>'
                       "<p>Answers come only from your documents, and always show their sources.</p></div>")
                for row in (0, 2):
                    for col, i in zip(st.columns(2), (row, row + 1), strict=True):
                        if col.button(SUGGESTIONS[i], key=f"sugg_{i}", width="stretch"):
                            st.session_state.pending = SUGGESTIONS[i]
        for i, m in enumerate(messages):
            with st.chat_message(m["role"]):
                result = m.get("result") or {}
                if result.get("agent_searches"):
                    markup(agent_steps(result["agent_searches"]))
                st.markdown(m["content"])
                if result:
                    render_meta(result, f"{st.session_state.conv_id}_{i}")

    prompt = st.chat_input("Ask about your documents") or st.session_state.pop("pending", None)
    if not prompt:
        return

    welcome.empty()
    history = [{"role": m["role"], "content": m["content"]} for m in messages][-6:]
    conv_id = ensure_chat_id()
    messages.append({"role": "user", "content": prompt})
    with thread:
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            status, text = st.empty(), st.empty()
            try:
                with st.spinner("Working on it"):
                    final = stream_answer(prompt, history, conv_id, mode, status, text)
            except Exception as exc:  # noqa: BLE001
                status.empty()
                text.empty()
                st.error(_api_error(exc))
                messages.pop()
                return
            # The API's final answer wins: a guard may have replaced what was streamed.
            status.markdown(agent_steps(final.get("agent_searches") or []), unsafe_allow_html=True)
            text.markdown(final["answer"])
            final["question"] = prompt
            messages.append({"role": "assistant", "content": final["answer"], "result": final})
            render_meta(final, f"{st.session_state.conv_id}_{len(messages) - 1}")
    fetch_summary.clear()


def documents_page() -> None:
    page_title("Documents", "OpsMind answers only from what is listed here.")
    st.write("")
    left, right = st.columns([1, 1.7], gap="large")

    with left:
        heading("Add files")
        files = st.file_uploader(
            "PDF, Word, Markdown, text or HTML", accept_multiple_files=True,
            type=["pdf", "docx", "md", "txt", "html", "htm"],
        )
        if st.button("Add to knowledge base", type="primary", disabled=not files, width="stretch"):
            with st.spinner("Reading and indexing"):
                try:
                    with _client(300.0) as client:
                        response = client.post(
                            "/ingest/local", files=[("files", (f.name, f.getvalue())) for f in files]
                        )
                        response.raise_for_status()
                        r = response.json()
                    st.success(f"Indexed {r.get('ingested_chunks', 0)} chunks from {len(files)} file(s).")
                    refresh()
                except Exception as exc:  # noqa: BLE001
                    st.error(_api_error(exc))
        if st.button("Load sample runbooks", width="stretch"):
            try:
                with _client(300.0) as client:
                    client.post("/ingest/seed").raise_for_status()
                st.success("Sample runbooks indexed.")
                refresh()
            except Exception as exc:  # noqa: BLE001
                st.error(_api_error(exc))

    with right:
        try:
            docs = fetch_documents()
        except Exception as exc:  # noqa: BLE001
            st.error(_api_error(exc))
            return
        heading("Knowledge base")
        if not docs:
            st.info("No documents yet. Add a file or load the sample runbooks.")
            return
        st.caption(f"{len(docs)} documents, {sum(d['chunks'] for d in docs)} searchable chunks")
        table = pd.DataFrame([
            {
                "Title": d["title"],
                "Type": {"upload": "Uploaded", "seed": "Sample"}.get(d["source"], d["source"]),
                "Chunks": d["chunks"],
                "Updated": (d.get("updated_at") or "")[:16].replace("T", " "),
            }
            for d in docs
        ])
        st.dataframe(table, hide_index=True, width="stretch")
        labels = {f"{d['title']} ({d['source']})": d["doc_id"] for d in docs}
        with st.container(horizontal=True, vertical_alignment="bottom"):
            choice = st.selectbox("Remove a document", list(labels), index=None, placeholder="Choose a document")
            remove = st.button("Remove", icon=":material/delete:", disabled=choice is None)
        if remove and choice:
            try:
                with _client() as client:
                    client.delete(f"/documents/{labels[choice]}").raise_for_status()
                st.toast(f"Removed {choice}.", icon=":material/check:")
                refresh()
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(_api_error(exc))


def alerts_section() -> None:
    data = fetch_alerts()
    with st.container(key="alertbar", horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        heading("Alerts")
        if st.button("Fire a test alert", icon=":material/notifications:",
                     disabled=data is None or bool(data.get("test_alert_active")),
                     help="Fires a real Prometheus alert. A popup appears in about 30 seconds, and it resolves "
                          "about 2 minutes later."):
            try:
                with _client() as client:
                    client.post("/alerts/test", params={"minutes": 1}).raise_for_status()
                st.toast("Test alert requested. The popup appears in about 30 seconds.", icon=":material/schedule:")
            except Exception as exc:  # noqa: BLE001
                st.toast(_api_error(exc), icon=":material/error:")
    if data is None:
        st.warning("Could not load alerts from the API.")
        return
    firing = len(data["active"])
    cards([
        ("Firing now", firing, "needs attention" if firing else "all quiet", "bad" if firing else "good"),
        ("Fired", data["fired_total"], "total so far"),
        ("Resolved", data["resolved_total"], "total so far"),
    ])
    if data["events"]:
        table = pd.DataFrame([
            {
                "When": datetime.fromtimestamp(e["received_at"]).strftime("%d %b %H:%M:%S"),
                "Status": "Fired" if e["status"] == "firing" else "Resolved",
                "Alert": e["name"],
                "Severity": e["severity"],
                "Summary": e["summary"],
            }
            for e in data["events"]
        ])
        st.dataframe(table, hide_index=True, width="stretch", height=min(36 * (len(table) + 1), 290))


def latency_bars(lat: dict[str, float]) -> None:
    names = {"embed": "Embedding", "search": "Search", "rerank": "Rerank", "llm": "Model", "total": "Total",
             "cache": "Cache hit", "smalltalk": "Small talk", "tool": "Agent tool"}
    peak = max(lat.values()) or 1
    markup("".join(
        f'<div class="om-bar"><div>{esc(names.get(stage, stage))}</div><div class="track">'
        f'<div class="fill {"good" if stage == "cache" else ""}" style="width:{max(ms / peak * 100, 1):.1f}%"></div></div>'
        f'<div class="n">{duration(ms)}</div></div>'
        for stage, ms in sorted(lat.items(), key=lambda kv: -kv[1])
    ))


def monitoring_page() -> None:
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        page_title("Monitoring", "Counted since the API last started.")
        if st.button("Refresh", icon=":material/refresh:"):
            refresh()
    summary = fetch_summary()
    if not summary:
        st.error(f"Cannot reach the OpsMind API at {API_BASE}.")
        return
    m = summary["metrics"]
    votes = m["feedback_up"] + m["feedback_down"]

    def pct(v: float | None, digits: int = 0) -> str:
        return f"{v:.{digits}%}" if v is not None else "—"

    def secs(v: float | None) -> str:
        return f"{v:.1f} s" if v is not None else "—"

    cards([
        ("Questions answered", m["questions_answered"], f"{m['no_answer']} declined"),
        ("Cache hit ratio", pct(m.get("cache_hit_ratio")), f"{m['cache_hits']} of {m.get('cache_lookups', 0)} lookups"),
        ("Time to first word", secs(m.get("avg_first_token_seconds")), f"p95 {secs(m.get('p95_first_token_seconds'))}"),
        ("Full answer, p95", secs(m.get("p95_answer_seconds")), "95% finish faster"),
        ("Answers with a source", pct(m.get("grounded_ratio")), f"{m['llm_fallbacks']} model fallbacks"),
        ("Model speed", f"{m['tokens_per_second']} tok/s" if m.get("tokens_per_second") else "—",
         f"{m.get('tokens_generated', 0):,} tokens written"),
        ("Server error rate", pct(m.get("http_error_ratio"), 1), f"{m.get('http_requests', 0):,} requests"),
        ("Positive feedback", pct(m["feedback_up"] / votes if votes else None), f"{votes} votes"),
    ])

    alerts_section()

    left, right = st.columns([1.5, 1], gap="large")
    with left:
        heading("Average time per step")
        lat = m.get("avg_latency_ms_by_stage") or {}
        if lat:
            latency_bars(lat)
        else:
            st.caption("Ask a question to see timings.")
    with right:
        heading("Services")
        rows = [(name.title(), d["ok"], "running" if d["ok"] else "unavailable")
                for name, d in summary["dependencies"].items()]
        rows.append(("API key check", summary.get("auth_enabled"), "on" if summary.get("auth_enabled") else "off"))
        rows.append(("Blocked requests", True,
                     f"{m.get('auth_failures', 0)} bad keys, {m.get('rate_limited', 0)} rate-limited"))
        markup("".join(
            f'<div class="om-row"><span class="om-dot {"" if ok else "warn"}"></span>{esc(name)}'
            f'<span class="r">{esc(note)}</span></div>'
            for name, ok, note in rows
        ))
        st.markdown("[Grafana](http://localhost:3000) · [Prometheus](http://localhost:9090) · "
                    "[Alertmanager](http://localhost:9093)")


# ---------- Evals ----------

VERDICTS = {1: ("Correct", "good"), 0: ("Wrong", "bad")}


def fetch_runs() -> list[dict]:
    with _client(15.0) as client:
        response = client.get("/evals/runs")
        response.raise_for_status()
        return response.json()["runs"]


def fetch_run(run_id: str) -> dict:
    with _client(15.0) as client:
        response = client.get(f"/evals/runs/{run_id}")
        response.raise_for_status()
        return response.json()


def eval_action(path: str, body: dict | None = None) -> dict | None:
    try:
        with _client(15.0) as client:
            response = client.post(path, json=body)
            response.raise_for_status()
            return response.json()
    except Exception as exc:  # noqa: BLE001
        st.toast(_api_error(exc), icon=":material/error:")
        return None


def verdict(score: float) -> str:
    text, tone = VERDICTS.get(score, (f"Partly right · {score:.0%}", "warn"))
    return chip(text, tone)


def eval_headline(summary: dict) -> str:
    rag, agent = summary["rag"], summary["agent"]
    faster, ratio = ("RAG", agent["latency_ms"] / max(rag["latency_ms"], 1))
    if ratio < 1:
        faster, ratio = "Agent", 1 / ratio
    speed = f"{faster} was {ratio:.1f}x faster." if ratio >= 1.1 else "Both took about the same time."
    if rag["score"] == agent["score"]:
        return f"Both modes scored the same. {speed}"
    better = "RAG" if rag["score"] > agent["score"] else "Agent"
    return f"{better} mode scored higher in this run. {speed}"


def compare_modes(summary: dict) -> None:
    columns = []
    for mode, name in MODES.items():
        s = summary[mode]
        parts = "".join(
            f'<div class="{tone}" style="flex:{s[key]}"></div>'
            for key, tone in (("correct", "good"), ("partial", "warn"), ("wrong", "bad")) if s[key]
        )
        columns.append(
            f'<div class="om-card"><div class="k">{name}</div><div class="v">{s["score"]:.0%}</div>'
            f'<div class="om-split">{parts}</div><div class="s">{s["correct"]} correct, {s["partial"]} partly right, '
            f'{s["wrong"]} wrong</div><div class="s">Typical answer: {duration(s["latency_ms"])}</div></div>'
        )
    markup(f'<div class="om-versus">{"".join(columns)}</div>')


def eval_answer(mode: str, r: dict) -> None:
    markup(f'<div class="om-meta"><b>{MODES[mode]}</b>{verdict(r["score"])}<span>{duration(r["latency_ms"])}</span></div>')
    if r["searches"]:
        markup(agent_steps(r["searches"]))
    with st.container(border=True):
        st.markdown(r["answer"])
    marks = "".join(
        f'<div class="om-fact"><span class="om-dot {"" if f["stated"] else "bad"}"></span>'
        f'<div>{esc(f["fact"])}<span>{esc("found" if f["stated"] else "missing")}</span></div></div>'
        for f in r.get("facts") or []
    )
    if r.get("wrong_claim"):
        marks += (f'<div class="om-fact"><span class="om-dot bad"></span><div>{esc(r["wrong_claim"])}'
                  "<span>contradicts the document</span></div></div>")
    if r.get("note"):
        marks += f'<div class="om-note">{esc(r["note"])}</div>'
    if r.get("guard") == "unsearched":
        marks += '<div class="om-note">Agent skipped search; RAG pipeline answered.</div>'
    elif r.get("guard") == "error":
        marks += '<div class="om-note">Agent failed; RAG pipeline answered.</div>'
    if r["cited"]:
        marks += f'<div class="om-note">Cited: {esc(", ".join(r["cited"]))}</div>'
    markup(marks)


def eval_question(number: int, item: dict) -> None:
    scores = {m: item["results"][m]["score"] for m in MODES}
    icon = ":material/check_circle:" if min(scores.values()) == 1 else ":material/error:"
    with st.expander(f"**{number}.** {item['question']}", icon=icon):
        markup(f'<div class="om-meta">{chip(item["level"].capitalize())}{chip(item["skill"].capitalize())}'
               f'<span>from {esc(item["title"])}</span></div>')
        markup(f'<div class="om-src"><div class="t">Expected answer</div><div class="x">{esc(item["expected"])}</div>'
               + "".join(f'<div class="q">{esc(e)}</div>' for e in item["evidence"]) + "</div>")
        for col, mode in zip(st.columns(2, gap="medium"), MODES, strict=True):
            with col:
                eval_answer(mode, item["results"][mode])


def eval_results(run: dict) -> None:
    done = [i for i in run["items"] if i["graded"]]
    if run.get("error"):
        (st.error if run["status"] == "failed" else st.warning)(run["error"])
    if not done:
        if run["status"] == "stopped":
            st.info("This run was stopped before any question was finished.")
        return
    if run["status"] != "running":
        heading(eval_headline(run["summary"]))
    compare_modes(run["summary"])
    heading("Questions")
    for n, item in enumerate(done, start=1):
        eval_question(n, item)
    skipped = f" {run['rejected']} draft questions failed the checks and were not used." if run["rejected"] else ""
    st.caption(f"Answered by {run['model']}, searched with {run['embedding_model']}, written and graded by "
               f"{run['judge']}.{skipped} A model does the grading, so open a question to check a verdict yourself.")


@st.fragment(run_every=4)
def live_run(run_id: str) -> None:
    try:
        run = fetch_run(run_id)
    except Exception as exc:  # noqa: BLE001
        st.error(_api_error(exc))
        return
    if run["status"] != "running":
        st.rerun()
    finished = sum(i["graded"] for i in run["items"])
    st.progress(finished / run["requested"], text=f"{run['stage']} · {finished} of {run['requested']} finished")
    eval_results(run)


def evals_page() -> None:
    page_title("Evals", "New hard questions are written from your documents on every run, then both modes answer them.")
    try:
        runs = fetch_runs()
    except Exception as exc:  # noqa: BLE001
        st.error(_api_error(exc))
        return
    active = next((r for r in runs if r["status"] == "running"), None)
    with st.container(key="evalbar", horizontal=True, vertical_alignment="bottom"):
        count = st.number_input("Questions", 1, 20, 5, width=130, disabled=active is not None)
        if active:
            if st.button("Stop", icon=":material/stop:"):
                eval_action("/evals/stop")
                st.rerun()
        elif st.button("Run evaluation", type="primary", icon=":material/play_arrow:"):
            started = eval_action("/evals/runs", {"questions": int(count)})
            if started:
                st.session_state.pop("eval_pick", None)
                st.rerun()
    if active:
        live_run(active["id"])
        return
    if not runs:
        st.info("No evaluations yet. A run takes a few minutes on a laptop, and you can leave this page while it works.")
        return

    def label(r: dict) -> str:
        when = datetime.fromtimestamp(r["started_at"]).strftime("%d %b, %H:%M")
        if not r["summary"]:
            return f"{when} · {r['status']}"
        s = r["summary"]
        return f"{when} · {r['questions']} questions · RAG {s['rag']['score']:.0%}, Agent {s['agent']['score']:.0%}"

    by_id = {r["id"]: r for r in runs}
    picked = st.selectbox("Results", list(by_id), format_func=lambda i: label(by_id[i]), key="eval_pick")
    try:
        eval_results(fetch_run(picked))
    except Exception as exc:  # noqa: BLE001
        st.error(_api_error(exc))


# ---------- App ----------

if login_gate():
    st.logo(Path(__file__).parent / "logo.svg", size="large")
    nav = st.navigation([
        st.Page(chat_page, title="Chat", icon=":material/chat_bubble:", default=True),
        st.Page(documents_page, title="Documents", icon=":material/folder:"),
        st.Page(evals_page, title="Evals", icon=":material/fact_check:"),
        st.Page(monitoring_page, title="Monitoring", icon=":material/monitoring:"),
    ])
    alert_watch()
    nav.run()
    with st.sidebar:
        markup(status_line(fetch_summary()))
