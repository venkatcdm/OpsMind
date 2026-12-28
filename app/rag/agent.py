"""Agent mode: a LangChain agent decides when and what to search, with retrieval exposed as a tool.

The model chooses the steps; code decides what it may claim:
  - the relevance threshold lives inside the tool, so weak matches never reach the model
  - when nothing relevant is found the run ends with the standard refusal, not a model-written one
  - the tool is taken away once the search budget is used, so the agent cannot loop
  - an answer given without searching is replaced by the RAG pipeline's answer
  - citations come only from excerpts the tool returned
"""

import json
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from app.rag import smalltalk
from app.rag.llm import _llm_key, llm_configured
from app.rag.service import RagService, _citations, _is_broad, _query_cache_key
from ops.metrics import (
    AGENT_GUARD,
    AGENT_TOOL_CALLS,
    CACHE_HITS,
    CACHE_MISSES,
    CITATIONS,
    LLM_FIRST_TOKEN,
    LLM_GENERATION_SECONDS,
    LLM_TOKENS,
    NO_ANSWER,
    QUESTIONS,
    REQUEST_LATENCY,
)

logger = logging.getLogger(__name__)

AGENT_PROMPT = (
    "You are OpsMind, an assistant that answers questions from the user's uploaded documents.\n"
    "Documents available: {titles}.\n"
    "- For any question about facts, people, systems or procedures, call search_documents first. "
    "Write a full, specific search query. Use names instead of pronouns.\n"
    "- When you have excerpts, answer from them directly. Search again only if part of the question "
    "is still not covered.\n"
    "- Answer ONLY from the excerpts, with the answer in the first sentence. Cite the excerpts you used "
    "inline, like [1] or [2]. Copy dates, numbers and names exactly. Write 'not stated in the document' "
    "for a requested detail that is missing.\n"
    "- Greetings, thanks and questions about what you can do need no search. Reply in one or two "
    "friendly sentences."
)

# A small model sometimes writes the tool call as text instead of making it.
_TOOL_CALL_TEXT = re.compile(r'^\W*(\{\s*"(name|type|function)"|<\|?tool|search_documents\s*\()')


def _search_budget(question: str, limit: int) -> int:
    """Small models search for "hi" and repeat searches that already worked, so code sets how many they get."""
    if smalltalk.classify(question):
        return 0
    return limit if _is_broad(question) else 1


class _Run:
    """State of one question, shared by the tool, the middleware and the final answer."""

    def __init__(self, rag: RagService, question: str, source: str | None, max_searches: int) -> None:
        self.rag, self.question, self.source, self.max_searches = rag, question, source, max_searches
        self.chunks: list[dict] = []
        self.queries: list[str] = []
        self.top_score = 0.0

    @property
    def found_nothing(self) -> bool:
        return bool(self.queries) and not self.chunks

    @property
    def can_search(self) -> bool:
        return len(self.queries) < self.max_searches

    def make_tool(self):
        @tool
        async def search_documents(query: str) -> str:
            """Search the user's uploaded documents and return the most relevant numbered excerpts."""
            if not self.can_search:
                return "Search limit reached. Answer from the excerpts you already have."
            self.queries.append(query)
            AGENT_TOOL_CALLS.inc()
            t = time.perf_counter()
            found, score = await self.rag.search(query, self.question, self.source)
            if not found and query.strip().lower() != self.question.strip().lower():
                # A badly worded agent query must not cause a refusal the user's own words would avoid.
                found, retry_score = await self.rag.search(self.question, self.question, self.source)
                score = max(score, retry_score)
            REQUEST_LATENCY.labels(stage="tool").observe(time.perf_counter() - t)
            self.top_score = max(self.top_score, score)
            seen = {c.get("chunk_id") for c in self.chunks}
            new = [c for c in found if c.get("chunk_id") not in seen]
            if not new:
                return "No new excerpts. Answer from the excerpts you already have."
            start = len(self.chunks) + 1
            self.chunks.extend(new)
            return "\n\n".join(
                f"[{i}] (from \"{c.get('title')}\")\n{c.get('text')}" for i, c in enumerate(new, start=start)
            )

        return search_documents


class _Guards(AgentMiddleware):
    """Limits enforced around every model call, whatever the model would like to do."""

    def __init__(self, run: _Run) -> None:
        super().__init__()
        self.run = run

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime) -> dict[str, Any] | None:
        return {"jump_to": "end"} if self.run.found_nothing else None

    async def awrap_model_call(self, request, handler):
        if not self.run.can_search:
            request = request.override(tools=[])
        return await handler(request)


def _cache_key(question: str) -> str:
    return _query_cache_key(question).replace("opsmind:query:", "opsmind:query:agent:")


def _text(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    return "".join(p.get("text", "") for p in content if isinstance(p, dict))


class AgentService:
    """Same query/stream_query interface as RagService, so routes, saved chats and metrics work unchanged."""

    def __init__(self, rag: RagService, model: Any | None = None) -> None:
        self.rag = rag
        self.settings = s = rag.settings
        self.model = model
        if model is None and llm_configured(s):
            self.model = ChatOpenAI(
                base_url=s.llm_base_url,
                api_key=_llm_key(s) or "not-needed",
                model=s.llm_model,
                temperature=0.1,
                max_tokens=700,  # same limit as RAG mode
                timeout=s.llm_timeout_seconds,
                stream_chunk_timeout=45,  # a stalled model server: give up and let the RAG pipeline answer
                max_retries=1,
            )

    async def _agent(self, run: _Run):
        titles = ", ".join((await self.rag.store.list_titles())[:10]) or "none uploaded yet"
        return create_agent(
            model=self.model,
            tools=[run.make_tool()],
            system_prompt=AGENT_PROMPT.format(titles=titles),
            middleware=[_Guards(run)],
        )

    def _inputs(self, question: str, history: list[dict] | None) -> dict[str, Any]:
        messages: list[BaseMessage] = []
        for turn in (history or [])[-4:]:
            content = str(turn.get("content") or "")[:1500]
            if content:
                messages.append(HumanMessage(content) if turn.get("role") == "user" else AIMessage(content))
        return {"messages": [*messages, HumanMessage(question)]}

    def _config(self) -> dict[str, Any]:
        # Each round is up to three graph steps (guard, model, tool).
        return {"recursion_limit": 3 * (self.settings.agent_max_searches + 1) + 4}

    async def _shortcut(self, question: str, history: list[dict] | None, t0: float) -> dict[str, Any] | None:
        """Answers that never need the agent: cached ones, and questions about its own reasoning."""
        if smalltalk.classify(question) == "explain":
            # A model asked to explain itself invents a reason; the fixed explanation is the true one.
            return await self.rag._smalltalk("explain", t0)
        if history:
            return None
        cached = await self.rag.redis.get(_cache_key(question))
        if not cached:
            if smalltalk.classify(question) is None:
                CACHE_MISSES.inc()
            return None
        CACHE_HITS.inc()
        QUESTIONS.labels(outcome="cache").inc()
        REQUEST_LATENCY.labels(stage="cache").observe(time.perf_counter() - t0)
        return {**json.loads(cached), "cache_hit": True, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

    async def _save(self, question: str, history: list[dict] | None, result: dict[str, Any]) -> None:
        if not history:
            await self.rag.redis.set(
                _cache_key(question), json.dumps(result), ex=self.settings.redis_query_ttl_seconds
            )

    async def _fallback(
        self, run: _Run, history: list[dict] | None, reason: str, t0: float
    ) -> dict[str, Any]:
        """Use the fixed pipeline when the agent failed or answered a factual question without searching."""
        AGENT_GUARD.labels(reason=reason).inc()
        result = await self.rag.query(run.question, run.source, history, use_cache=False)
        result.update(agent_guard=reason, latency_ms=round((time.perf_counter() - t0) * 1000, 1))
        if reason == "unsearched" and result["model"].startswith("llm:"):
            await self._save(run.question, history, result)
        return result

    async def _conclude(self, run: _Run, history: list[dict] | None, answer: str, t0: float) -> dict[str, Any]:
        """Apply the guards to whatever the agent produced and build the API result."""
        if run.found_nothing:
            result = self.rag._no_answer(run.top_score, t0)
            result.update(agent_searches=run.queries, latency_ms=round((time.perf_counter() - t0) * 1000, 1))
            return result
        if not run.queries and smalltalk.classify(run.question) is None:
            return await self._fallback(run, history, "unsearched", t0)
        if not re.search(r"\w", answer) or _TOOL_CALL_TEXT.match(answer):
            return await self._fallback(run, history, "error", t0)

        citations = _citations(run.chunks, answer) if run.chunks else []
        outcome = "smalltalk" if not run.queries else "llm" if citations else "declined"
        if outcome == "declined":
            NO_ANSWER.inc()
        elif outcome == "llm":
            CITATIONS.observe(len(citations))
        QUESTIONS.labels(outcome=outcome).inc()
        REQUEST_LATENCY.labels(stage="total").observe(time.perf_counter() - t0)
        result = {
            "answer": answer,
            "citations": citations,
            "model": f"agent:{self.settings.llm_model}",
            "cache_hit": False,
            "top_score": round(run.top_score, 3) if run.queries else None,
            "agent_searches": run.queries,
        }
        if run.queries:
            await self._save(run.question, history, result)
        result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return result

    async def query(
        self, question: str, source: str | None = None, history: list[dict] | None = None
    ) -> dict[str, Any]:
        result: dict[str, Any] = {}
        async for event in self.stream_query(question, source, history):
            if event["type"] == "done":
                result = event["result"]
        return result

    async def stream_query(
        self, question: str, source: str | None = None, history: list[dict] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield status (searches), token and replace events, then {"type": "done", "result": {...}}."""
        t0 = time.perf_counter()
        history = self.rag._relevant_history(question, history)
        if self.model is None:
            yield {"type": "done", "result": await self.rag.query(question, source, history)}
            return
        if ready := await self._shortcut(question, history, t0):
            yield {"type": "done", "result": ready}
            return

        run = _Run(self.rag, question, source, _search_budget(question, self.settings.agent_max_searches))
        parts: list[str] = []
        announced = 0
        first_token_t = 0.0
        streamed = False
        try:
            agent = await self._agent(run)
            async for chunk, meta in agent.astream(
                self._inputs(question, history), config=self._config(), stream_mode="messages"
            ):
                for q in run.queries[announced:]:
                    yield {"type": "status", "text": q}
                announced = len(run.queries)
                if meta.get("langgraph_node") != "model" or not isinstance(chunk, AIMessageChunk):
                    continue
                if chunk.tool_call_chunks:
                    # Text written before a tool call is the model thinking aloud, not the answer.
                    parts = []
                    if streamed:
                        streamed = False
                        yield {"type": "replace", "text": ""}
                    continue
                if not (piece := _text(chunk)):
                    continue
                if not first_token_t:
                    first_token_t = time.perf_counter()
                    LLM_FIRST_TOKEN.observe(first_token_t - t0)
                LLM_TOKENS.inc()
                parts.append(piece)
                if run.chunks:
                    # Until something was retrieved the text may come from the model's memory, so hold it back.
                    streamed = True
                    yield {"type": "token", "text": piece}
        except Exception as exc:  # noqa: BLE001
            logger.warning("Agent failed, answering with the RAG pipeline: %s", exc)
            result = await self._fallback(run, history, "error", t0)
        else:
            now = time.perf_counter()
            if first_token_t:
                LLM_GENERATION_SECONDS.inc(now - first_token_t)
            REQUEST_LATENCY.labels(stage="llm").observe(now - t0)
            result = await self._conclude(run, history, "".join(parts).strip(), t0)
        if streamed and result["answer"] != "".join(parts).strip():
            yield {"type": "replace", "text": result["answer"]}
        yield {"type": "done", "result": result}
