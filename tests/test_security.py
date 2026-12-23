from app.security import allow_request, key_matches


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.data[key] = self.data.get(key, 0) + 1
        return self.data[key]

    async def expire(self, key: str, seconds: int) -> None:
        pass


def test_key_matches():
    assert key_matches("abc", {"abc", "def"})
    assert not key_matches("abd", {"abc"})
    assert not key_matches(None, {"abc"})
    assert not key_matches("", {"abc"})


async def test_rate_limit_allows_up_to_limit_then_blocks():
    redis = FakeRedis()
    results = [await allow_request(redis, "ip:1.2.3.4", limit=3) for _ in range(5)]
    assert results == [True, True, True, False, False]


async def test_rate_limit_is_per_client():
    redis = FakeRedis()
    for _ in range(3):
        await allow_request(redis, "ip:a", limit=3)
    assert await allow_request(redis, "ip:b", limit=3)