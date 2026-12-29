"""Answer generation: an OpenAI-compatible LLM when configured, otherwise an extractive answer.

Any provider exposing `/chat/completions` works: Azure OpenAI, OpenAI, Groq,
Hugging Face router, or a local Ollama server.
"""

import json
import logging
import re
import time
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.rag.dates import add_durations, today_text
from ops.embeddings import content_terms
from ops.metrics import LLM_GENERATION_SECONDS, LLM_TOKENS

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are OpsMind, a precise assistant that answers questions using ONLY the numbered "
    "document excerpts provided.\n"
    "- Read every excerpt before answering; the answer may be in any of them.\n"
    "- Answer directly in the first sentence, then add supporting detail if useful. "
    "Use short paragraphs, bullet points or numbered steps when that helps.\n"
    "- Cite the excerpts you used inline, like [1] or [2], right after the facts they support.\n"
    "- Pronouns like 'he', 'she', 'it' or 'they' refer to the person or thing the documents "
    "and the earlier conversation are about. If there is no earlier conversation to resolve a "
    "pronoun, begin with the assumption you made, for example: 'Assuming you mean <name from the "
    "excerpts>: ...'.\n"
    "- Copy dates, numbers and names exactly as written in the excerpts.\n"
    "- If a requested detail (a metric, date, configuration or threshold) is not in the "
    "excerpts, write 'not stated in the document' for it. Do not guess, estimate or "
    "describe it in vague terms like 'high accuracy'.\n"
    "- If the excerpts genuinely do not contain the answer, say so in one sentence. Never "
    "invent facts."
)

DATE_PROMPT = (
    "\n- Today is {today}. Lengths of time in brackets after a date range, like '(about 6 months)', are "
    "already correct: use them and never calculate or guess your own. Work experience means jobs and "
    "internships, not education or courses."
)

_CITATION = re.compile(r"\[(\d{1,2})\]")


def cited_indices(answer: str, n_chunks: int) -> list[int]:
    """1-based excerpt numbers the answer cites, in order of first use."""
    seen: list[int] = []
    for m in _CITATION.finditer(answer):
        i = int(m.group(1))
        if 1 <= i <= n_chunks and i not in seen:
            seen.append(i)
    return seen


def date_prompt() -> str:
    return DATE_PROMPT.format(today=today_text())


def format_excerpts(chunks: list[dict], start: int = 1) -> str:
    return "\n\n".join(
        f"[{i}] (from \"{c.get('title')}\")\n{add_durations(c.get('text') or '')}"
        for i, c in enumerate(chunks, start=start)
    )


def build_messages(question: str, chunks: list[dict], history: list[dict] | None = None) -> list[dict]:
    context = format_excerpts(chunks)
    messages = [{"role": "system", "content": SYSTEM_PROMPT + date_prompt()}]
    for turn in (history or [])[-4:]:
        if turn.get("role") in ("user", "assistant") and turn.get("content"):
            messages.append({"role": turn["role"], "content": str(turn["content"])[:1500]})
    messages.append({"role": "user", "content": f"Excerpts:\n{context}\n\nQuestion: {question}"})
    return messages


def _llm_key(settings: Settings) -> str | None:
    """The HF token is only ever sent to Hugging Face, never to other providers."""
    if settings.llm_api_key:
        return settings.llm_api_key
    host = urlparse(settings.llm_base_url).hostname or ""
    if settings.hf_api_token and host.endswith("huggingface.co"):
        return settings.hf_api_token
    return None


def _is_local(settings: Settings) -> bool:
    host = urlparse(settings.llm_base_url).hostname or ""
    return host in {"localhost", "127.0.0.1", "host.docker.internal", "model-runner.docker.internal"}


def llm_configured(settings: Settings) -> bool:
    if not settings.llm_base_url:
        return False
    return bool(_llm_key(settings)) or _is_local(settings)


async def generate_answer(
    settings: Settings, question: str, chunks: list[dict], history: list[dict] | None = None
) -> tuple[str, str, str | None]:
    """Return (answer, mode, fallback_reason). fallback_reason is None when the LLM answered."""
    if not llm_configured(settings):
        return build_extractive_answer(question, chunks), "extractive", "llm_not_configured"
    try:
        answer = await _chat_completion(settings, question, chunks, history)
        return answer, f"llm:{settings.llm_model}", None
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM call failed, using extractive answer: %s", exc)
        return build_extractive_answer(question, chunks), "extractive", "llm_error"


def _request(settings: Settings, messages: list[dict], stream: bool) -> tuple[str, dict, dict]:
    key = _llm_key(settings)
    headers = {"Authorization": f"Bearer {key}", "api-key": key} if key else {}
    payload = {
        "model": settings.llm_model,
        "temperature": 0.1,
        "max_tokens": 700,
        "messages": messages,
        "stream": stream,
    }
    return settings.llm_base_url.rstrip("/") + "/chat/completions", headers, payload


async def _chat_completion(
    settings: Settings, question: str, chunks: list[dict], history: list[dict] | None = None
) -> str:
    url, headers, payload = _request(settings, build_messages(question, chunks, history), stream=False)
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
    completion_tokens = (data.get("usage") or {}).get("completion_tokens")
    if completion_tokens:
        LLM_TOKENS.inc(completion_tokens)
        LLM_GENERATION_SECONDS.inc(time.perf_counter() - t0)
    return data["choices"][0]["message"]["content"].strip()


async def chat_json(settings: Settings, messages: list[dict], schema: dict, temperature: float = 0.0) -> dict:
    """One reply that follows a JSON schema. Uses OPSMIND_EVAL_MODEL when set. Raises ValueError if it is cut off."""
    url, headers, payload = _request(settings, messages, stream=False)
    payload.update(
        model=settings.eval_model or settings.llm_model,
        temperature=temperature,
        max_tokens=900,
        response_format={"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": schema}},
    )
    async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
    return json.loads(response.json()["choices"][0]["message"]["content"])


async def stream_answer(
    settings: Settings, question: str, chunks: list[dict], history: list[dict] | None = None
):
    """Yield answer text pieces as the LLM produces them (OpenAI-style server-sent events)."""
    url, headers, payload = _request(settings, build_messages(question, chunks, history), stream=True)
    async with (
        httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client,
        client.stream("POST", url, headers=headers, json=payload) as response,
    ):
        response.raise_for_status()
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                delta = json.loads(data)["choices"][0].get("delta", {}).get("content")
            except (ValueError, KeyError, IndexError):
                continue
            if delta:
                yield delta


_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_MARKUP = re.compile(r"^[#>*\-\d.)\s]+|[*`_]+")


def build_extractive_answer(question: str, chunks: list[dict], max_lines: int = 6) -> str:
    """Pick the sentences that best match the question, keeping document order."""
    terms = content_terms(question)
    candidates = []
    for rank, chunk in enumerate(chunks):
        for pos, raw in enumerate(_SPLIT.split(chunk.get("text", ""))):
            line = _MARKUP.sub("", raw).strip()
            if len(line) < 20:
                continue
            overlap = len(terms & content_terms(line))
            if overlap:
                candidates.append((overlap - 0.3 * rank, rank, pos, line, chunk.get("title")))

    if not candidates:
        top = chunks[0]
        lines = [_MARKUP.sub("", l).strip() for l in _SPLIT.split(top.get("text", ""))]
        picked = [(0, 0, i, l, top.get("title")) for i, l in enumerate(lines) if len(l) >= 20][:3]
    else:
        best = sorted(candidates, key=lambda c: c[0], reverse=True)[:max_lines]
        picked = sorted(best, key=lambda c: (c[1], c[2]))

    seen: set[str] = set()
    bullets = []
    for _, rank, _, line, _title in picked:
        if line.lower() in seen:
            continue
        seen.add(line.lower())
        bullets.append(f"- {line} [{rank + 1}]")

    titles = list(dict.fromkeys(c.get("title") for c in chunks if c.get("title")))
    lead = f"Here's what I found in **{titles[0]}**" if titles else "Here's what I found"
    if len(titles) > 1:
        lead += f" and {len(titles) - 1} other document(s)"
    return f"{lead}:\n\n" + "\n".join(bullets)