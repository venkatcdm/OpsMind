import asyncio
import json
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.deps import get_app_state
from app.routes.conversations import append_turn
from ops.metrics import REQUESTS_TOTAL

router = APIRouter(tags=["query"])
_background: set[asyncio.Task] = set()


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class QueryRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    source: str | None = None
    mode: Literal["rag", "agent"] | None = None  # None = OPSMIND_ANSWER_MODE
    history: list[Turn] = Field(default_factory=list, max_length=20)
    # When set, the finished question and answer are appended to this saved chat.
    conversation_id: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")


class FeedbackRequest(BaseModel):
    question: str = Field(max_length=2000)
    vote: str = Field(pattern="^(up|down)$")


def _answerer(request: Request, mode: str | None):
    """The RAG pipeline or the agent; both expose the same query/stream_query interface."""
    state = get_app_state(request)
    if state.rag is None or state.agent is None:
        REQUESTS_TOTAL.labels(endpoint="query", status="503").inc()
        raise HTTPException(status_code=503, detail="Service is still starting, try again shortly")
    return state.agent if (mode or state.settings.answer_mode) == "agent" else state.rag


@router.post("/query")
async def query(body: QueryRequest, request: Request):
    answerer = _answerer(request, body.mode)
    history = [t.model_dump() for t in body.history]
    result = await answerer.query(body.question, source=body.source, history=history)
    REQUESTS_TOTAL.labels(endpoint="query", status="200").inc()
    return result


@router.post("/query/stream")
async def query_stream(body: QueryRequest, request: Request):
    """Newline-delimited JSON: {"type":"token","text":...} events, then {"type":"done","result":{...}}."""
    answerer = _answerer(request, body.mode)
    history = [t.model_dump() for t in body.history]

    user = request.headers.get("x-opsmind-user")
    queue: asyncio.Queue = asyncio.Queue()

    async def produce() -> None:
        # Runs as its own task so a saved chat still gets the answer if the browser disconnects mid-stream.
        try:
            async for event in answerer.stream_query(body.question, source=body.source, history=history):
                if event["type"] == "done" and body.conversation_id:
                    await append_turn(request, user, body.conversation_id, body.question, event["result"])
                await queue.put(event)
            REQUESTS_TOTAL.labels(endpoint="query_stream", status="200").inc()
        finally:
            await queue.put(None)

    task = asyncio.create_task(produce())
    _background.add(task)
    task.add_done_callback(_background.discard)

    async def events():
        while (event := await queue.get()) is not None:
            yield json.dumps(event) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@router.post("/feedback")
async def feedback(body: FeedbackRequest, request: Request):
    from ops.metrics import FEEDBACK

    state = get_app_state(request)
    FEEDBACK.labels(vote=body.vote).inc()
    key = f"opsmind:feedback:{body.vote}"
    await state.redis.incr(key)  # type: ignore[union-attr]
    return {"status": "ok"}