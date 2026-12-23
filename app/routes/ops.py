from typing import Any

from fastapi import APIRouter, Request
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from starlette.responses import Response

from app.deps import get_app_state
from app.health import _check_qdrant, _check_redis
from app.rag.llm import llm_configured

router = APIRouter(tags=["ops"])
protected_router = APIRouter(tags=["ops"])


@router.get("/metrics")
async def metrics() -> Response:
    data = generate_latest()
    return Response(content=data, media_type=CONTENT_TYPE_LATEST)


def _metric_snapshot() -> dict[str, Any]:
    counters: dict[str, float] = {}
    latency_sum: dict[str, float] = {}
    latency_count: dict[str, float] = {}
    score_sum = score_count = 0.0

    for family in REGISTRY.collect():
        for sample in family.samples:
            name, labels, value = sample.name, sample.labels, sample.value
            if name == "opsmind_request_latency_seconds_sum":
                latency_sum[labels["stage"]] = value
            elif name == "opsmind_request_latency_seconds_count":
                latency_count[labels["stage"]] = value
            elif name == "opsmind_retrieval_top_score_sum":
                score_sum = value
            elif name == "opsmind_retrieval_top_score_count":
                score_count = value
            elif name.endswith("_total") and name.startswith("opsmind_"):
                label = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
                key = f"{name}{{{label}}}" if label else name
                counters[key] = counters.get(key, 0.0) + value

    def total(prefix: str) -> float:
        return sum(v for k, v in counters.items() if k.startswith(prefix))

    hits = total("opsmind_cache_hits_total")
    misses = total("opsmind_cache_misses_total")
    lookups = hits + misses
    avg_ms = {
        stage: round(latency_sum[stage] / latency_count[stage] * 1000, 1)
        for stage in latency_sum
        if latency_count.get(stage)
    }
    return {
        "questions_answered": int(lookups),
        "cache_hits": int(hits),
        "cache_hit_ratio": round(hits / lookups, 3) if lookups else None,
        "no_answer": int(total("opsmind_no_answer_total")),
        "llm_fallbacks": int(total("opsmind_llm_fallback_total")),
        "feedback_up": int(total("opsmind_feedback_total{vote=up}")),
        "feedback_down": int(total("opsmind_feedback_total{vote=down}")),
        "avg_retrieval_score": round(score_sum / score_count, 3) if score_count else None,
        "avg_latency_ms_by_stage": avg_ms,
    }


@protected_router.get("/ops/summary")
async def ops_summary(request: Request):
    state = get_app_state(request)
    redis_ok, redis_err = await _check_redis(state.redis)
    qdrant_ok, qdrant_err = await _check_qdrant(state.qdrant)

    chunks = None
    if qdrant_ok and state.qdrant is not None:
        try:
            info = await state.qdrant.count(state.ingest.store.collection, exact=True)
            chunks = info.count
        except Exception:  # noqa: BLE001
            chunks = None

    return {
        "dependencies": {
            "redis": {"ok": redis_ok, "error": redis_err},
            "qdrant": {"ok": qdrant_ok, "error": qdrant_err},
        },
        "knowledge_base": {
            "indexed_chunks": chunks,
            "last_sync": await state.ingest.connector_status() if state.ingest else [],
        },
        "metrics": _metric_snapshot(),
        "answer_mode": (
            f"LLM ({state.settings.llm_model})" if llm_configured(state.settings) else "extractive (no LLM key)"
        ),
        "embedding_backend": (
            getattr(state.embedder, "model_name", None) or type(state.embedder).__name__
            if state.embedder else None
        ),
        "auth_enabled": bool(state.settings.api_key_set),
    }