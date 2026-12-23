import asyncio
from types import SimpleNamespace

from app.routes.alerts import AmAlert, AmPayload, alertmanager_webhook, list_alerts
from app.routes.ops import _quantile


class FakeRedis:
    def __init__(self):
        self.hashes: dict[str, dict] = {}
        self.lists: dict[str, list] = {}

    async def hexists(self, key, field):
        return field in self.hashes.get(key, {})

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value

    async def hdel(self, key, field):
        self.hashes.get(key, {}).pop(field, None)

    async def hincrby(self, key, field, n):
        h = self.hashes.setdefault(key, {})
        h[field] = str(int(h.get(field, 0)) + n)

    async def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    async def lpush(self, key, value):
        self.lists.setdefault(key, []).insert(0, value)

    async def ltrim(self, key, start, end):
        self.lists[key] = self.lists.get(key, [])[start : end + 1]

    async def lrange(self, key, start, end):
        return self.lists.get(key, [])[start : end + 1]


def _request(redis, token=None):
    state = SimpleNamespace(redis=redis, settings=SimpleNamespace(alert_webhook_token=token))
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(opsmind=state)))


def _payload(status):
    return AmPayload(alerts=[AmAlert(
        status=status, fingerprint="abc", labels={"alertname": "OpsMindRedisDown", "severity": "page"},
        annotations={"summary": "Redis is unreachable"},
    )])


def test_repeated_notifications_count_once_and_resolve():
    redis = FakeRedis()
    req = _request(redis)

    async def run():
        await alertmanager_webhook(_payload("firing"), req)
        await alertmanager_webhook(_payload("firing"), req)  # Alertmanager repeat
        firing = await list_alerts(req)
        await alertmanager_webhook(_payload("resolved"), req)
        return firing, await list_alerts(req)

    firing, after = asyncio.run(run())
    assert [a["name"] for a in firing["active"]] == ["OpsMindRedisDown"]
    assert firing["fired_total"] == 1
    assert after["active"] == [] and after["fired_total"] == 1 and after["resolved_total"] == 1
    assert [e["status"] for e in after["events"]] == ["resolved", "firing"]


def test_webhook_rejects_wrong_token():
    req = _request(FakeRedis(), token="secret")
    try:
        asyncio.run(alertmanager_webhook(_payload("firing"), req, authorization="Bearer nope"))
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "status_code", None) == 401
    else:
        raise AssertionError("expected 401")


def test_quantile_interpolates_like_prometheus():
    buckets = [(1.0, 50.0), (2.0, 90.0), (5.0, 100.0), (float("inf"), 100.0)]
    assert _quantile(buckets, 0.5) == 1.0
    assert abs(_quantile(buckets, 0.95) - 3.5) < 1e-9
    assert _quantile([], 0.95) is None
