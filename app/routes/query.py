from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.deps import get_app_state
from ops.metrics import REQUESTS_TOTAL

router = APIRouter(tags=["query"])


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    source: str | None = None


class FeedbackRequest(BaseModel):
    question: str = Field(max_length=2000)
    vote: str = Field(pattern="^(up|down)$")


@router.post("/query")
async def query(body: QueryRequest, request: Request):
    state = get_app_state(request)
    if state.rag is None:
        REQUESTS_TOTAL.labels(endpoint="query", status="503").inc()
        raise HTTPException(status_code=503, detail="Service is still starting, try again shortly")
    result = await state.rag.query(body.question, source=body.source)
    REQUESTS_TOTAL.labels(endpoint="query", status="200").inc()
    return result


@router.post("/feedback")
async def feedback(body: FeedbackRequest, request: Request):
    from ops.metrics import FEEDBACK

    state = get_app_state(request)
    FEEDBACK.labels(vote=body.vote).inc()
    key = f"opsmind:feedback:{body.vote}"
    await state.redis.incr(key)  # type: ignore[union-attr]
    return {"status": "ok"}