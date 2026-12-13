"""Redis token-bucket rate limiter with in-memory fallback (SEC-06, REL-06)."""

import logging
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

_LUA_TOKEN_BUCKET = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_per_sec = tonumber(ARGV[2])
local now_ms = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])

local data = redis.call("HMGET", key, "tokens", "last_ms")
local tokens = tonumber(data[1])
local last_ms = tonumber(data[2])

if tokens == nil then
    tokens = capacity
    last_ms = now_ms
else
    local elapsed = math.max(0, now_ms - last_ms) / 1000.0
    tokens = math.min(capacity, tokens + elapsed * refill_per_sec)
    last_ms = now_ms
end

if tokens >= cost then
    tokens = tokens - cost
    redis.call("HMSET", key, "tokens", tokens, "last_ms", last_ms)
    redis.call("EXPIRE", key, math.ceil(capacity / refill_per_sec) + 60)
    return {1, 0}
else
    local deficit = cost - tokens
    local retry_ms = math.ceil((deficit / refill_per_sec) * 1000)
    redis.call("HMSET", key, "tokens", tokens, "last_ms", last_ms)
    redis.call("EXPIRE", key, math.ceil(capacity / refill_per_sec) + 60)
    return {0, retry_ms}
end
"""


@dataclass
class _LocalBucket:
    tokens: float
    last_ms: int


class RateLimiter:
    """Rate limiter supporting Redis token buckets with per-instance fallback (REL-06)."""

    def __init__(self, redis_client: Redis | None = None) -> None:
        self._redis = redis_client
        self._local: dict[str, _LocalBucket] = {}

    def set_redis(self, redis_client: Redis | None) -> None:
        self._redis = redis_client

    async def allow(
        self,
        key: str,
        *,
        capacity: int,
        refill_per_sec: float,
        cost: int = 1,
    ) -> tuple[bool, int]:
        now_ms = int(time.time() * 1000)
        if self._redis is not None:
            try:
                res = await self._redis.eval(
                    _LUA_TOKEN_BUCKET,
                    1,
                    f"rl:{key}",
                    capacity,
                    refill_per_sec,
                    now_ms,
                    cost,
                )
                return bool(int(res[0])), int(res[1])
            except RedisError as exc:
                logger.warning("Redis rate limiter fallback activated: %s", exc)

        return self._allow_local(
            key, capacity=capacity, refill_per_sec=refill_per_sec, now_ms=now_ms, cost=cost
        )

    def _allow_local(
        self,
        key: str,
        *,
        capacity: int,
        refill_per_sec: float,
        now_ms: int,
        cost: int,
    ) -> tuple[bool, int]:
        bucket = self._local.get(key)
        if bucket is None:
            bucket = _LocalBucket(tokens=float(capacity), last_ms=now_ms)
            self._local[key] = bucket
        else:
            elapsed = max(0, now_ms - bucket.last_ms) / 1000.0
            bucket.tokens = min(float(capacity), bucket.tokens + elapsed * refill_per_sec)
            bucket.last_ms = now_ms

        if bucket.tokens >= cost:
            bucket.tokens -= cost
            return True, 0

        deficit = cost - bucket.tokens
        retry_ms = max(1, int((deficit / refill_per_sec) * 1000))
        return False, retry_ms

    async def check_command_limits(self, room_id: str, participant_id: str) -> tuple[bool, int]:
        """SEC-06: 20 cmds/s per user per room, 100 cmds/s per room."""
        ok_user, retry_user = await self.allow(
            f"cmd:user:{room_id}:{participant_id}",
            capacity=20,
            refill_per_sec=20.0,
        )
        if not ok_user:
            return False, retry_user

        ok_room, retry_room = await self.allow(
            f"cmd:room:{room_id}",
            capacity=100,
            refill_per_sec=100.0,
        )
        if not ok_room:
            return False, retry_room

        return True, 0

    async def check_room_creation_limit(self, user_id: str) -> tuple[bool, int]:
        """SEC-06: 10 room creations per user per day."""
        return await self.allow(
            f"create_room:{user_id}",
            capacity=10,
            refill_per_sec=10.0 / 86400.0,
        )
