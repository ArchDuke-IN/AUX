"""Unit tests for adapters, consistent hashing, and rate limiter fallback."""

import pytest
from redis.exceptions import RedisError

from app.adapters.playback import PlaybackAdapterRegistry
from app.adapters.search import StubSearchAdapter
from app.infra.rate_limiter import RateLimiter
from app.infra.redis_coord import consistent_hash_shard


@pytest.mark.asyncio
async def test_playback_adapter_registry() -> None:
    registry = PlaybackAdapterRegistry()
    adapter = registry.get("spotify")
    assert adapter.capabilities().source == "spotify"
    assert adapter.capabilities().sub_second_seek is False
    await adapter.load("sp-123")
    await adapter.seek(15_000)
    assert await adapter.get_position_ms() == 15_000

    with pytest.raises(KeyError):
        registry.get("unknown-provider")


@pytest.mark.asyncio
async def test_stub_search_adapter() -> None:
    adapter = StubSearchAdapter()
    results = await adapter.search_tracks("midnight")
    assert len(results) >= 1
    assert results[0].title == "Midnight City"


def test_consistent_hash_shard_deterministic() -> None:
    instances = ["inst-a", "inst-b", "inst-c"]
    s1 = consistent_hash_shard("room-42", instances)
    s2 = consistent_hash_shard("room-42", instances)
    assert s1 == s2
    assert s1 in instances


@pytest.mark.asyncio
async def test_rate_limiter_falls_back_to_memory_when_redis_fails() -> None:
    class BrokenRedis:
        async def eval(self, *args, **kwargs):
            raise RedisError("connection lost")

    rl = RateLimiter(redis_client=BrokenRedis())  # type: ignore[arg-type]
    for _ in range(20):
        ok, _ = await rl.check_command_limits("rm-1", "p-1")
        assert ok is True

    ok21, retry_ms = await rl.check_command_limits("rm-1", "p-1")
    assert ok21 is False
    assert retry_ms > 0
