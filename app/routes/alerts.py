"""Alertmanager webhook receiver, so the UI can pop up fired alerts and count fired/resolved ones."""

import json
import time
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.deps import get_app_state
from app.security import key_matches
from ops.metrics import ALERT_NOTIFICATIONS

router = APIRouter(tags=["alerts"])
protected_router = APIRouter(tags=["alerts"])

ACTIVE = "opsmind:alerts:active"
EVENTS = "opsmind:alerts:events"
COUNTS = "opsmind:alerts:counts"
MAX_EVENTS = 100

# The demo alert stays requested until this time; /metrics reports it to Prometheus.
test_alert_until = 0.0


class AmAlert(BaseModel):
    status: str
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: str | None = None
    endsAt: str | None = None
    fingerprint: str | None = None


class AmPayload(BaseModel):
    alerts: list[AmAlert] = Field(default_factory=list, max_length=500)


def _event(alert: AmAlert) -> dict[str, Any]:
    return {
        "fingerprint": alert.fingerprint or alert.labels.get("alertname", "unknown"),
        "name": alert.labels.get("alertname", "unknown"),
        "severity": alert.labels.get("severity", "none"),
        "summary": alert.annotations.get("summary", ""),
        "status": alert.status,
        "starts_at": alert.startsAt,
        "ends_at": alert.endsAt if alert.status == "resolved" else None,
        "received_at": time.time(),
    }


@router.post("/alerts/webhook")
async def alertmanager_webhook(
    payload: AmPayload, request: Request, authorization: str | None = Header(default=None)
):
    state = get_app_state(request)
    token = state.settings.alert_webhook_token
    if token and not key_matches((authorization or "").removeprefix("Bearer ").strip(), [token]):
        raise HTTPException(401, "Invalid webhook token")

    redis = state.redis
    fired = resolved = 0
    for alert in payload.alerts:
        event = _event(alert)
        fp = event["fingerprint"]
        was_active = await redis.hexists(ACTIVE, fp)
        # Alertmanager repeats notifications; only state changes count.
        if alert.status == "firing" and not was_active:
            await redis.hset(ACTIVE, fp, json.dumps(event))
            await redis.hincrby(COUNTS, "fired", 1)
            ALERT_NOTIFICATIONS.labels(status="firing").inc()
            fired += 1
        elif alert.status == "resolved" and was_active:
            await redis.hdel(ACTIVE, fp)
            await redis.hincrby(COUNTS, "resolved", 1)
            ALERT_NOTIFICATIONS.labels(status="resolved").inc()
            resolved += 1
        else:
            continue
        await redis.lpush(EVENTS, json.dumps(event))
    await redis.ltrim(EVENTS, 0, MAX_EVENTS - 1)
    return {"fired": fired, "resolved": resolved}


@protected_router.get("/alerts")
async def list_alerts(request: Request):
    redis = get_app_state(request).redis
    active = [json.loads(v) for v in (await redis.hgetall(ACTIVE)).values()]
    counts = await redis.hgetall(COUNTS)
    events = [json.loads(e) for e in await redis.lrange(EVENTS, 0, 49)]
    return {
        "active": sorted(active, key=lambda a: a["received_at"], reverse=True),
        "fired_total": int(counts.get("fired", 0)),
        "resolved_total": int(counts.get("resolved", 0)),
        "events": events,
        "test_alert_active": time.time() < test_alert_until,
    }


@protected_router.post("/alerts/test")
async def fire_test_alert(minutes: int = 2):
    """Ask Prometheus to fire OpsMindTestAlert for a few minutes, then let it resolve."""
    global test_alert_until
    test_alert_until = time.time() + max(1, min(minutes, 15)) * 60
    return {"status": "requested", "until": test_alert_until}
