"""Start, follow and read evaluations that compare RAG and agent mode on newly generated questions."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.deps import get_app_state
from evals.dynamic import EvalBusy, EvalRunner

router = APIRouter(prefix="/evals", tags=["evals"])


class EvalRequest(BaseModel):
    questions: int = Field(default=5, ge=1, le=20)


def _runner(request: Request) -> EvalRunner:
    runner = get_app_state(request).evals
    if runner is None:
        raise HTTPException(status_code=503, detail="Service is still starting, try again shortly")
    return runner


@router.post("/runs", status_code=202)
async def start_run(body: EvalRequest, request: Request):
    try:
        return await _runner(request).start(body.questions)
    except EvalBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/runs")
async def list_runs(request: Request):
    return {"runs": await _runner(request).history()}


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request):
    run = await _runner(request).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    return run


@router.post("/stop")
async def stop_run(request: Request):
    return {"stopped": _runner(request).stop()}