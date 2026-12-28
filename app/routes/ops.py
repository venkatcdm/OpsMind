import math
import time
from typing import Any

from fastapi import APIRouter, Request
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from starlette.responses import Response

from app.deps import get_app_state
from app.health import _check_qdrant, _check_redis
from app.rag.llm import llm_configured
from app.routes import alerts
from ops.metrics import DEPENDENCY_UP, INDEX_CHUNKS, INDEX_DOCUMENTS, TEST_ALERT

router = APIRouter(tags=["ops"])
protected_router = APIRouter(tags=["ops"])


async def _refresh_gauges(request: Request) -> tuple[bool, str | None, bool, str | None, int | None]:
    state = get_app_state(request)
    redis_ok, redis_err = await _check_redis(state.redis)
    qdrant_ok, qdrant_err = await _check_qdrant(state.qdrant)
    DEPENDENCY_UP.labels(name="redis").set(int(redis_ok))
    DEPENDENCY_UP.labels(name="qdrant").set(int(qdrant_ok))
    TEST_ALERT.set(int(time.time() < alerts.test_alert_until))
    chunks = None
    if qdrant_ok and state.qdrant is not None and state.ingest is not None:
        try:
            chunks = (await state.qdrant.count(state.ingest.store.collection, exact=True)).count
            INDEX_CHUNKS.set(chunks)
        except Exception:  # noqa: BLE001
            chunks = None
    return redis_ok, redis_err, qdrant_ok, qdrant_err, chunks


@router.get("/metrics")
async def metrics(request: Request) -> Response:
    await _refresh_gauges(request)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


def _quantile(buckets: list[tuple[float, float]], q: float) -> float | None:
    """Estimate a quantile from cumulative histogram buckets, like Prometheus histogram_quantile."""
    if not buckets or buckets[-1][1] == 0:
        return None
    buckets = sorted(buckets)
    rank = q * buckets[-1][1]
    prev_le, prev_count = 0.0, 0.0
    for le, count in buckets:
        if count >= rank:
            if math.isinf(le):
                return prev_le
            span = count - prev_count
            return prev_le + (le - prev_le) * ((rank - prev_count) / span if span else 0)
        prev_le, prev_count = le, count
    return prev_le


def _metric_snapshot() -> dict[str, Any]:
    counters: dict[str, float] = {}
    hist_sum: dict[str, float] = {}
    hist_count: dict[str, float] = {}
    buckets: dict[str, list[tuple[float, float]]] = {}

    for family in REGISTRY.collect():
        for sample in family.samples:
            name, labels, value = sample.name, sample.labels, sample.value
            if not name.startswith("opsmind_"):
                continue
            key = name
            if "stage" in labels:
                key = f"{name}:{labels['stage']}"
            if name.endswith("_bucket"):
                buckets.setdefault(key.replace("_bucket", ""), []).append((float(labels["le"]), value))
            elif name.endswith("_sum") and not name.endswith("_total"):
                hist_sum[key.removesuffix("_sum").replace("_sum:", ":")] = value
            elif name.endswith("_count"):
                hist_count[key.removesuffix("_count").replace("_count:", ":")] = value
            elif name.endswith("_total"):
                label = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
                ckey = f"{name}{{{label}}}" if label else name
                counters[ckey] = counters.get(ckey, 0.0) + value

    def total(prefix: str) -> float:
        return sum(v for k, v in counters.items() if k.startswith(prefix))

    def avg(key: str) -> float | None:
        return hist_sum[key] / hist_count[key] if hist_count.get(key) else None

    lat = "opsmind_request_latency_seconds"
    stages = {k.split(":", 1)[1] for k in hist_count if k.startswith(lat + ":")}
    avg_ms = {s: round(avg(f"{lat}:{s}") * 1000, 1) for s in stages if avg(f"{lat}:{s}") is not None}

    hits = total("opsmind_cache_hits_total")
    lookups = hits + total("opsmind_cache_misses_total")
    http_total = total("opsmind_http_requests_total")
    http_5xx = sum(v for k, v in counters.items() if k.startswith("opsmind_http_requests_total") and "status=5xx" in k)
    outcomes = {
        k.split("outcome=")[1].rstrip("}"): int(v)
        for k, v in counters.items() if k.startswith("opsmind_questions_total")
    }
    generated = hist_count.get("opsmind_answer_citations", 0)
    uncited = dict(buckets.get("opsmind_answer_citations", [])).get(0.0, 0)
    llm_seconds = total("opsmind_llm_generation_seconds_total")
    tokens = total("opsmind_llm_completion_tokens_total")
    p95_total = _quantile(buckets.get(f"{lat}:total", []), 0.95)
    p95_ttft = _quantile(buckets.get("opsmind_llm_first_token_seconds", []), 0.95)
    avg_ttft = avg("opsmind_llm_first_token_seconds")

    return {
        "questions_answered": sum(outcomes.values()),
        "outcomes": outcomes,
        "cache_lookups": int(lookups),
        "cache_hits": int(hits),
        "cache_hit_ratio": round(hits / lookups, 3) if lookups else None,
        "no_answer": int(total("opsmind_no_answer_total")),
        "llm_fallbacks": int(total("opsmind_llm_fallback_total")),
        "feedback_up": int(total("opsmind_feedback_total{vote=up}")),
        "feedback_down": int(total("opsmind_feedback_total{vote=down}")),
        "avg_retrieval_score": round(avg("opsmind_retrieval_top_score"), 3)
        if avg("opsmind_retrieval_top_score") is not None else None,
        "avg_latency_ms_by_stage": avg_ms,
        "p95_answer_seconds": round(p95_total, 2) if p95_total is not None else None,
        "avg_first_token_seconds": round(avg_ttft, 2) if avg_ttft is not None else None,
        "p95_first_token_seconds": round(p95_ttft, 2) if p95_ttft is not None else None,
        "tokens_generated": int(tokens),
        "tokens_per_second": round(tokens / llm_seconds, 1) if llm_seconds and tokens else None,
        "grounded_ratio": round(1 - uncited / generated, 3) if generated else None,
        "http_requests": int(http_total),
        "http_error_ratio": round(http_5xx / http_total, 4) if http_total else None,
        "auth_failures": int(total("opsmind_auth_failures_total")),
        "rate_limited": int(total("opsmind_rate_limited_total")),
    }


@protected_router.get("/ops/summary")
async def ops_summary(request: Request):
    state = get_app_state(request)
    redis_ok, redis_err, qdrant_ok, qdrant_err, chunks = await _refresh_gauges(request)
    documents = None
    if qdrant_ok and state.ingest is not None:
        try:
            documents = len(await state.ingest.store.list_documents())
            INDEX_DOCUMENTS.set(documents)
        except Exception:  # noqa: BLE001
            documents = None

    return {
        "dependencies": {
            "redis": {"ok": redis_ok, "error": redis_err},
            "qdrant": {"ok": qdrant_ok, "error": qdrant_err},
        },
        "knowledge_base": {
            "indexed_chunks": chunks,
            "documents": documents,
            "last_sync": await state.ingest.connector_status() if state.ingest else [],
        },
        "metrics": _metric_snapshot(),
        "answer_mode": (
            f"LLM ({state.settings.llm_model})" if llm_configured(state.settings) else "extractive (no LLM key)"
        ),
        "pipeline": state.settings.answer_mode,
        "embedding_backend": (
            getattr(state.embedder, "model_name", None) or type(state.embedder).__name__
            if state.embedder else None
        ),
        "auth_enabled": bool(state.settings.api_key_set),
    }
