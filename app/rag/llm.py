"""Answer generation: an OpenAI-compatible LLM when configured, otherwise an extractive answer.

Any provider exposing `/chat/completions` works: Azure OpenAI, OpenAI, Groq,
Hugging Face router, or a local Ollama server.
"""

import logging
import re
from urllib.parse import urlparse

import httpx

from app.config import Settings
from ops.embeddings import content_terms

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are OpsMind, a helpful assistant that answers questions using ONLY the document "
    "excerpts provided. Be clear and concise; use short paragraphs or numbered steps when "
    "that helps. Cite excerpts inline like [1] or [2]. If the excerpts do not contain the "
    "answer, say you don't know rather than guessing."
)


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
    settings: Settings, question: str, chunks: list[dict]
) -> tuple[str, str, str | None]:
    """Return (answer, mode, fallback_reason). fallback_reason is None when the LLM answered."""
    if not llm_configured(settings):
        return build_extractive_answer(question, chunks), "extractive", "llm_not_configured"
    try:
        answer = await _chat_completion(settings, question, chunks)
        return answer, f"llm:{settings.llm_model}", None
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM call failed, using extractive answer: %s", exc)
        return build_extractive_answer(question, chunks), "extractive", "llm_error"


async def _chat_completion(settings: Settings, question: str, chunks: list[dict]) -> str:
    context = "\n\n".join(
        f"[{i}] {c.get('title')}\n{c.get('text')}" for i, c in enumerate(chunks, start=1)
    )
    key = _llm_key(settings)
    headers = {"Authorization": f"Bearer {key}", "api-key": key} if key else {}
    payload = {
        "model": settings.llm_model,
        "temperature": 0.2,
        "max_tokens": 700,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Excerpts:\n{context}\n\nQuestion: {question}"},
        ],
    }
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
    return data["choices"][0]["message"]["content"].strip()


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