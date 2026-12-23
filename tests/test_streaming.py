import asyncio
from types import SimpleNamespace

from app.rag import service
from app.rag.service import RagService

CHUNKS = [{"title": "Resume", "text": "Venkat works at ManpowerGroup as an AIOps Engineer.", "url": "u",
           "source": "upload", "chunk_id": "c1", "score": 0.7, "vector_score": 0.7}]


class _Redis:
    async def set(self, *args, **kwargs):
        return True


def _service():
    svc = RagService.__new__(RagService)
    svc.settings = SimpleNamespace(llm_model="test", redis_query_ttl_seconds=60)
    svc.redis = _Redis()

    async def retrieve(question, source, history, t0):
        return None, CHUNKS, 0.7

    svc._retrieve = retrieve
    return svc


def _run(monkeypatch, pieces):
    async def fake_stream(settings, question, chunks, history):
        for p in pieces:
            yield p

    monkeypatch.setattr(service, "llm_configured", lambda s: True)
    monkeypatch.setattr(service, "stream_answer", fake_stream)

    async def collect():
        return [e async for e in _service().stream_query("Where does Venkat work?")]

    return asyncio.run(collect())


def test_every_token_is_streamed(monkeypatch):
    events = _run(monkeypatch, ["He works ", "at ManpowerGroup", " [1]."])
    assert [e["text"] for e in events if e["type"] == "token"] == ["He works ", "at ManpowerGroup", " [1]."]
    assert events[-1]["result"]["answer"] == "He works at ManpowerGroup [1]."


def test_empty_llm_reply_is_replaced(monkeypatch):
    events = _run(monkeypatch, ["."])
    assert any(e["type"] == "replace" for e in events)
    result = events[-1]["result"]
    assert result["model"] == "extractive" and "ManpowerGroup" in result["answer"]
