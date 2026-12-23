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

st.set_page_config(page_title="OpsMind", page_icon="🧠", layout="wide")

st.markdown(f"<style>{(Path(__file__).parent / 'theme.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)

SUGGESTIONS = [
    "Where is Venkat currently working?",
    "Pods are restarting with exit code 137, what do I do?",
    "Summarize the on-call escalation process",
    "What projects has Venkat built and how accurate were they?",
]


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
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid, st.form("login"):
        st.markdown("### 🧠 Sign in to OpsMind")
        user = st.text_input("Username")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary", width="stretch"):
            ok = hmac.compare_digest(user, SETTINGS.ui_username) and hmac.compare_digest(
                password, SETTINGS.ui_password
            )
            st.session_state.authed = ok
            if ok:
                st.session_state.username = user
                st.rerun()
            st.error("Wrong username or password.")
    return False


# ---------- Shared pieces ----------

def hero(summary: dict | None) -> None:
    if summary:
        deps = summary["dependencies"]
        healthy = all(d["ok"] for d in deps.values())
        pills = [
            ("🟢 All systems healthy" if healthy else "🟠 Degraded"),
            f"🤖 {summary.get('answer_mode', '')}",
            f"🧬 {summary.get('embedding_backend') or 'n/a'}",
            f"📚 {summary['knowledge_base'].get('indexed_chunks') or 0} chunks indexed",
        ]
    else:
        pills = ["🔴 API offline"]
    pill_html = "".join(f'<span class="om-pill">{p}</span>' for p in pills)
    st.markdown(
        '<div class="om-hero"><h1>🧠 OpsMind</h1>'
        "<p>Grounded answers from your documents, with sources, caching and live monitoring.</p>"
        f'<div class="om-pills">{pill_html}</div></div>',
        unsafe_allow_html=True,
    )


def card(label: str, value: str, sub: str = "") -> str:
    return f'<div class="om-card"><div class="k">{label}</div><div class="v">{value}</div><div class="s">{sub}</div></div>'


def badges(result: dict) -> str:
    ms = result.get("latency_ms")
    timing = f"{ms:.0f} ms" if ms is not None and ms < 1000 else (f"{ms / 1000:.1f} s" if ms else "")
    model = result.get("model") or ""
    out = []
    if result.get("cache_hit"):
        out.append(f'<span class="om-badge om-cache">⚡ Cache hit · served from Redis in {timing}</span>')
    elif model == "smalltalk":
        out.append('<span class="om-badge om-muted">💬 Small talk · no search needed</span>')
    elif model == "none":
        out.append('<span class="om-badge om-none">🛡️ Not in documents · declined to guess</span>')
    else:
        out.append(f'<span class="om-badge om-llm">🧠 Generated by {model.removeprefix("llm:")} · {timing}</span>')
        out.append('<span class="om-badge om-muted">💾 Cached for next time</span>')
    if result.get("top_score") is not None and model not in ("smalltalk", "none"):
        out.append(f'<span class="om-badge om-muted">🎯 Relevance {result["top_score"]:.2f}</span>')
    return "".join(out)


def render_sources(citations: list[dict]) -> None:
    if not citations:
        return
    with st.expander(f"📎 Sources ({len(citations)})"):
        for c in citations:
            snippet = html.escape(c.get("snippet") or "")
            st.markdown(
                f'<div class="om-src"><b>[{c["index"]}] {html.escape(str(c.get("title")))}</b>'
                f'<span class="sc">relevance {c.get("score", 0):.2f}</span><br>{snippet}…</div>',
                unsafe_allow_html=True,
            )


def render_meta(result: dict, key: str) -> None:
    st.markdown(badges(result), unsafe_allow_html=True)
    render_sources(result.get("citations") or [])
    if result.get("model") not in ("smalltalk", None):
        vote = st.feedback("thumbs", key=f"fb_{key}")
        if vote is not None and not st.session_state.get(f"sent_{key}"):
            st.session_state[f"sent_{key}"] = True
            try:
                with _client() as client:
                    client.post(
                        "/feedback",
                        json={"question": result.get("question", "")[:2000], "vote": "up" if vote else "down"},
                    ).raise_for_status()
                st.toast("Thanks for the feedback!", icon="🙏")
            except Exception as exc:  # noqa: BLE001
                st.toast(_api_error(exc), icon="⚠️")


# ---------- Alerts ----------

SEVERITY_ICON = {"page": "🚨", "ticket": "⚠️", "info": "🔔"}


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
            icon = SEVERITY_ICON.get(a["severity"], "🔔")
            st.toast(f"**Alert fired: {a['name']}**\n\n{a['summary']}", icon=icon, duration="long")
    for fp, a in seen.items():
        if fp not in active and not first_poll:
            st.toast(f"**Resolved: {a['name']}**", icon="✅")
    st.session_state.seen_alerts = active
    for a in active.values():
        icon = SEVERITY_ICON.get(a["severity"], "🔔")
        st.error(f"{icon} **{a['name']}** ({a['severity']}): {a['summary']}")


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
        st.query_params["chat"] = wanted
    except Exception:  # noqa: BLE001
        st.toast("That chat no longer exists. Starting a new one.", icon="🗂️")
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
        st.toast(f"This chat won't be saved: {_api_error(exc)}", icon="⚠️")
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


def chat_sidebar() -> None:
    with st.sidebar:
        if st.button("＋ New chat", type="primary", width="stretch"):
            start_new_chat()
            st.rerun()
        chats = list_chats()
        st.markdown('<div class="om-side-h">Recent chats</div>', unsafe_allow_html=True)
        if not chats:
            st.caption("Your chats are saved here, so you can come back and continue them.")
        for c in chats[:15]:
            current = c["id"] == st.session_state.conv_id
            label = f"{'💬' if current else '🗨️'} {c['title']}"
            if st.button(label, key=f"chat_{c['id']}", width="stretch",
                         help=f"{c['messages']} messages · {_ago(c['updated_at'])}",
                         type="secondary" if not current else "tertiary"):
                st.query_params["chat"] = c["id"]
                st.rerun()
        if st.session_state.conv_id:
            st.write("")
            if st.button("🗑️ Delete this chat", width="stretch"):
                try:
                    with _client() as client:
                        client.delete(f"/conversations/{st.session_state.conv_id}").raise_for_status()
                except Exception as exc:  # noqa: BLE001
                    st.toast(_api_error(exc), icon="⚠️")
                start_new_chat()
                st.rerun()


# ---------- Pages ----------

def chat_page() -> None:
    hero(fetch_summary())
    open_requested_chat()
    try:
        chat_body()
    finally:
        # Drawn last so a chat saved during this run is already listed.
        chat_sidebar()


def chat_body() -> None:
    messages: list[dict] = st.session_state.messages

    if not messages:
        st.markdown(
            '<div class="om-welcome"><div class="icon">💬</div><h3>What would you like to know?</h3>'
            "<p>Answers come only from your documents, with sources. Ask the same question twice to see the "
            "⚡ cache hit.</p></div>",
            unsafe_allow_html=True,
        )
        cols = st.columns(2)
        for i, s in enumerate(SUGGESTIONS):
            if cols[i % 2].button(s, key=f"sugg_{i}", width="stretch"):
                st.session_state.pending = s

    for i, m in enumerate(messages):
        with st.chat_message(m["role"], avatar="🧑‍💻" if m["role"] == "user" else "🧠"):
            st.markdown(m["content"])
            if m.get("result"):
                render_meta(m["result"], f"{st.session_state.conv_id}_{i}")

    prompt = st.chat_input("Ask about your documents…") or st.session_state.pop("pending", None)
    if not prompt:
        return

    history = [{"role": m["role"], "content": m["content"]} for m in messages][-6:]
    conv_id = ensure_chat_id()
    messages.append({"role": "user", "content": prompt})
    with st.chat_message("user", avatar="🧑‍💻"):
        st.markdown(prompt)

    with st.chat_message("assistant", avatar="🧠"):
        final: dict = {}

        def tokens():
            with _client(300.0) as client, client.stream(
                "POST", "/query/stream", json={"question": prompt, "history": history, "conversation_id": conv_id}
            ) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line:
                        continue
                    event = json.loads(line)
                    if event["type"] == "token":
                        yield event["text"]
                    elif event["type"] == "done":
                        final.update(event["result"])

        placeholder = st.empty()
        try:
            with st.spinner("Searching your documents…"), placeholder.container():
                streamed = st.write_stream(tokens())
        except Exception as exc:  # noqa: BLE001
            placeholder.empty()
            st.error(_api_error(exc))
            messages.pop()
            return
        answer = final.get("answer") or (streamed if isinstance(streamed, str) else "")
        # The API's final answer wins: it may replace an empty or failed stream.
        placeholder.markdown(answer)
        final["question"] = prompt
        messages.append({"role": "assistant", "content": answer, "result": final})
        render_meta(final, f"{st.session_state.conv_id}_{len(messages) - 1}")
    fetch_summary.clear()


def documents_page() -> None:
    hero(fetch_summary())
    left, right = st.columns([1, 1.6], gap="large")

    with left:
        st.subheader("Upload")
        files = st.file_uploader(
            "PDF, Word, Markdown, text or HTML", accept_multiple_files=True,
            type=["pdf", "docx", "md", "txt", "html", "htm"],
        )
        if st.button("Index files", type="primary", disabled=not files, width="stretch"):
            with st.spinner("Reading, chunking and embedding…"):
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
        st.subheader("Knowledge base")
        try:
            docs = fetch_documents()
        except Exception as exc:  # noqa: BLE001
            st.error(_api_error(exc))
            return
        if not docs:
            st.info("No documents yet. Upload a file or load the samples.")
            return
        a, b, c = st.columns(3)
        a.markdown(card("Documents", str(len(docs))), unsafe_allow_html=True)
        b.markdown(card("Chunks", str(sum(d["chunks"] for d in docs))), unsafe_allow_html=True)
        c.markdown(card("Uploaded", str(sum(d["source"] == "upload" for d in docs))), unsafe_allow_html=True)
        st.write("")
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
        choice = st.selectbox("Remove a document", ["—"] + list(labels))
        if choice != "—" and st.button("🗑️ Delete", type="secondary"):
            try:
                with _client() as client:
                    client.delete(f"/documents/{labels[choice]}").raise_for_status()
                st.success(f"Removed {choice}. Cached answers were cleared.")
                refresh()
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(_api_error(exc))


def alerts_section() -> None:
    st.subheader("Alerts")
    data = fetch_alerts()
    if data is None:
        st.warning("Could not load alerts from the API.")
        return
    a, b, c, d = st.columns([1, 1, 1, 1.3])
    a.markdown(card("🔴 Firing now", str(len(data["active"])), "from Prometheus"), unsafe_allow_html=True)
    b.markdown(card("🔥 Fired", str(data["fired_total"]), "total alerts fired"), unsafe_allow_html=True)
    c.markdown(card("✅ Resolved", str(data["resolved_total"]), "total alerts resolved"), unsafe_allow_html=True)
    with d:
        st.markdown(
            '<div class="om-card"><div class="k">Try it</div><div class="s" style="margin:4px 0 8px;">'
            "Fires a real Prometheus alert. A popup appears in about 30s, and it resolves after about 2 min."
            "</div></div>",
            unsafe_allow_html=True,
        )
        if st.button("🔔 Fire test alert", width="stretch", disabled=data.get("test_alert_active")):
            try:
                with _client() as client:
                    client.post("/alerts/test", params={"minutes": 1}).raise_for_status()
                st.toast("Test alert requested. Watch for the popup.", icon="⏳")
            except Exception as exc:  # noqa: BLE001
                st.toast(_api_error(exc), icon="⚠️")
    st.write("")
    if data["events"]:
        table = pd.DataFrame([
            {
                "When": datetime.fromtimestamp(e["received_at"]).strftime("%d %b %H:%M:%S"),
                "Status": "🔥 Fired" if e["status"] == "firing" else "✅ Resolved",
                "Alert": e["name"],
                "Severity": e["severity"],
                "Summary": e["summary"],
            }
            for e in data["events"]
        ])
        st.dataframe(table, hide_index=True, width="stretch", height=min(38 * (len(table) + 1), 320))
    else:
        st.info("No alerts yet. All 16 Prometheus rules are quiet.")


def monitoring_page() -> None:
    summary = fetch_summary()
    hero(summary)
    top = st.columns([4, 1])
    top[0].subheader("Live metrics")
    if top[1].button("↻ Refresh", width="stretch"):
        refresh()
        st.rerun()
    if not summary:
        st.error(f"Cannot reach the OpsMind API at {API_BASE}.")
        return

    m = summary["metrics"]
    ratio = m.get("cache_hit_ratio")
    fb_total = m["feedback_up"] + m["feedback_down"]

    def pct(v: float | None, digits: int = 0) -> str:
        return f"{v:.{digits}%}" if v is not None else "—"

    def secs(v: float | None) -> str:
        return f"{v:.1f} s" if v is not None else "—"

    cards = [
        ("Questions answered", str(m["questions_answered"]), "since API start"),
        ("Cache hit ratio", pct(ratio), f"{m['cache_hits']} hits / {m.get('cache_lookups', 0)} lookups"),
        ("Time to first token", secs(m.get("avg_first_token_seconds")),
         f"p95 {secs(m.get('p95_first_token_seconds'))}, what users feel"),
        ("p95 full answer", secs(m.get("p95_answer_seconds")), "95% of answers finish faster"),
        ("Grounded answers", pct(m.get("grounded_ratio")), "answers that cite a source"),
        ("LLM speed", f"{m['tokens_per_second']} tok/s" if m.get("tokens_per_second") else "—",
         f"{m.get('tokens_generated', 0):,} tokens generated"),
        ("5xx error rate", pct(m.get("http_error_ratio"), 1), f"{m.get('http_requests', 0):,} HTTP requests"),
        ("Feedback", f"👍 {m['feedback_up']}  👎 {m['feedback_down']}",
         f"{m['feedback_up'] / fb_total:.0%} positive" if fb_total else "no votes yet"),
    ]
    for row in (cards[:4], cards[4:]):
        for col, (k, v, s) in zip(st.columns(4), row, strict=True):
            col.markdown(card(k, v, s), unsafe_allow_html=True)
        st.write("")

    outcomes = m.get("outcomes") or {}
    if outcomes:
        labels = {"llm": "🧠 LLM", "cache": "⚡ Cache", "declined": "🛡️ Declined",
                  "smalltalk": "💬 Small talk", "extractive": "📄 Extractive"}
        total_q = sum(outcomes.values()) or 1
        st.caption("How questions were answered")
        for col, (k, v) in zip(st.columns(len(outcomes)), sorted(outcomes.items(), key=lambda kv: -kv[1]),
                               strict=True):
            col.markdown(card(labels.get(k, k), str(v), f"{v / total_q:.0%} of questions"), unsafe_allow_html=True)
        st.write("")
    st.caption(
        f"🚫 {m['no_answer']} declined · ↩️ {m['llm_fallbacks']} LLM fallbacks · "
        f"🔑 {m.get('auth_failures', 0)} bad API keys · ⏱️ {m.get('rate_limited', 0)} rate-limited"
    )

    alerts_section()

    left, right = st.columns([1.5, 1], gap="large")
    with left:
        st.subheader("Average latency by stage")
        lat = m.get("avg_latency_ms_by_stage") or {}
        if lat:
            peak = max(lat.values()) or 1
            rows = "".join(
                f'<div style="display:flex;align-items:center;gap:10px;margin:7px 0;font-size:.86rem;">'
                f'<div style="width:80px;color:#94a3b8;">{stage}</div>'
                f'<div style="flex:1;background:#1f2937;border-radius:6px;height:14px;">'
                f'<div style="width:{max(ms / peak * 100, 1.5):.1f}%;height:14px;border-radius:6px;'
                f'background:{"linear-gradient(90deg,#059669,#34d399)" if stage == "cache" else "linear-gradient(90deg,#6d28d9,#a78bfa)"};"></div></div>'
                f'<div style="width:90px;text-align:right;font-variant-numeric:tabular-nums;">'
                f'{f"{ms:.1f} ms" if ms < 1000 else f"{ms / 1000:.2f} s"}</div></div>'
                for stage, ms in sorted(lat.items(), key=lambda kv: -kv[1])
            )
            st.markdown(f'<div class="om-card">{rows}</div>', unsafe_allow_html=True)
            if "cache" in lat and "total" in lat:
                st.success(
                    f"⚡ Cache hits answer in **{lat['cache']:.0f} ms** vs **{lat['total'] / 1000:.1f} s** "
                    f"for a full answer, about {lat['total'] / max(lat['cache'], 0.1):,.0f}× faster."
                )
        else:
            st.info("Ask a question to see latency.")
    with right:
        st.subheader("Dependencies")
        for name, d in summary["dependencies"].items():
            st.markdown(f"{'🟢' if d['ok'] else '🔴'} **{name.title()}** {'' if d['ok'] else d.get('error') or ''}")
        st.markdown(f"🔐 **API auth** {'enabled' if summary.get('auth_enabled') else 'off'}")
        st.divider()
        st.markdown("[📈 Grafana dashboard](http://localhost:3000) · [🔥 Prometheus](http://localhost:9090) · "
                    "[🚨 Alertmanager](http://localhost:9093)")


# ---------- App ----------

if login_gate():
    with st.sidebar:
        st.markdown(
            '<div class="om-brand"><div class="logo">🧠</div><div><div class="name">OpsMind</div>'
            '<div class="tag">Ops knowledge assistant</div></div></div>',
            unsafe_allow_html=True,
        )
    alert_watch()
    nav = st.navigation([
        st.Page(chat_page, title="Chat", icon="💬", default=True),
        st.Page(documents_page, title="Documents", icon="📚"),
        st.Page(monitoring_page, title="Monitoring", icon="📊"),
    ])
    nav.run()
