"""Agent-mode guards, exercised with a scripted chat model so no LLM is needed."""

import asyncio
import json
from types import SimpleNamespace

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.rag import service
from app.rag.agent import AgentService
from app.rag.service import RagService

CHUNK = {"title": "Resume", "text": "Venkat works at ManpowerGroup.", "url": "u", "source": "upload",
         "chunk_id": "c1", "score": 0.7, "vector_score": 0.7}


class _Redis(dict):
    async def get(self, key):
        return dict.get(self, key)

    async def set(self, key, value, **_):
        self[key] = value


class _Model(GenericFakeChatModel):
    offered: list

    def bind_tools(self, tools, **_):
        self.offered.append(len(tools))
        return self

    def _stream(self, messages, stop=None, run_manager=None, **_):
        reply = next(self.messages)
        calls = [{"name": c["name"], "args": json.dumps(c["args"]), "id": c["id"], "index": i}
                 for i, c in enumerate(reply.tool_calls)]
        yield ChatGenerationChunk(message=AIMessageChunk(content=reply.content, tool_call_chunks=calls))


def _search(query: str) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": "search_documents", "args": {"query": query}, "id": query}])


def _agent(replies, found=(CHUNK,)):
    rag = RagService.__new__(RagService)
    rag.settings = SimpleNamespace(llm_model="test", llm_base_url="", redis_query_ttl_seconds=60, agent_max_searches=2)
    rag.redis = _Redis()
    rag.searched = []

    async def titles():
        return ["Resume"]

    async def search(text, question, source=None):
        rag.searched.append(text)
        return list(found), 0.7 if found else 0.2

    rag.store = SimpleNamespace(list_titles=titles)
    rag.search = search
    return AgentService(rag, model=_Model(messages=iter(replies), offered=[]))


def _ask(agent, question):
    async def collect():
        return [e async for e in agent.stream_query(question)]

    events = asyncio.run(collect())
    return events, events[-1]["result"]


def test_searches_then_answers_with_citation_and_caches():
    agent = _agent([_search("Venkat employer"), AIMessage("He works at ManpowerGroup [1].")])
    events, result = _ask(agent, "Where does Venkat work?")
    assert result["model"] == "agent:test" and result["agent_searches"] == ["Venkat employer"]
    assert [c["title"] for c in result["citations"]] == ["Resume"]
    assert {"type": "status", "text": "Venkat employer"} in events
    assert _ask(agent, "where does venkat work")[1]["cache_hit"] is True


def test_nothing_found_ends_with_the_standard_refusal():
    # The scripted "Paris" must never be used: the run ends in code before the model speaks again.
    agent = _agent([_search("capital of France"), AIMessage("Paris.")], found=())
    _, result = _ask(agent, "What is the capital of France?")
    assert result["model"] == "none" and result["citations"] == [] and "Paris" not in result["answer"]
    assert agent.rag.searched == ["capital of France", "What is the capital of France?"]


def test_unsearched_factual_answer_is_replaced_and_never_streamed(monkeypatch):
    async def grounded(settings, question, chunks, history):
        return "He works at ManpowerGroup [1].", "llm:test", None

    monkeypatch.setattr(service, "generate_answer", grounded)
    events, result = _ask(_agent([AIMessage("He works at Google.")]), "Where does Venkat work?")
    assert result["agent_guard"] == "unsearched" and "ManpowerGroup" in result["answer"]
    assert not any("Google" in e.get("text", "") for e in events)


def test_greeting_needs_no_search():
    agent = _agent([AIMessage("Hello! Ask me about your documents.")])
    _, result = _ask(agent, "hi")
    assert agent.model.offered == []  # a greeting is never offered the search tool
    assert result["agent_searches"] == [] and result["citations"] == [] and "agent_guard" not in result


def test_tool_is_removed_at_the_search_limit():
    agent = _agent([_search("a"), _search("b"), AIMessage("ManpowerGroup [1].")])
    _, result = _ask(agent, "Summarize where Venkat works")
    assert result["agent_searches"] == ["a", "b"] and "agent_guard" not in result
    assert agent.model.offered == [1, 1]  # the third model call is offered no tools
