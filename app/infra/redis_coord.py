"""Redis coordination: room leases, pub/sub fan-out, dedupe, revocation denylist, search cache."""

import hashlib
import json
import logging
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.infra.telemetry import LEASE_CHURN_TOTAL

logger = logging.getLogger(__name__)

_LUA_RENEW_LEASE = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("EXPIRE", KEYS[1], ARGV[2])
else
    return 0
end
"""

_LUA_RELEASE_LEASE = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""


def consistent_hash_shard(room_id: str, instance_ids: list[str]) -> str:
    """Deterministic consistent-hash shard selection by room_id (SCALE-02)."""
    if not instance_ids:
        raise ValueError("instance_ids must not be empty")
    best_id = instance_ids[0]
    best_score = ""
    for iid in instance_ids:
        score = hashlib.sha256(f"{room_id}:{iid}".encode("utf-8")).hexdigest()
        if score > best_score:
            best_score = score
            best_id = iid
    return best_id


class RedisCoordinator:
    """Encapsulates all Redis coordination primitives with graceful degradation."""

    def __init__(self, redis_client: Redis | None, instance_id: str, lease_ttl_s: int = 10) -> None:
        self.redis = redis_client
        self.instance_id = instance_id
        self.lease_ttl_s = lease_ttl_s
        self._local_revocations: set[str] = set()
        self._local_idempotency: dict[str, dict] = {}

    @staticmethod
    def _lease_key(room_id: str) -> str:
        return f"room:lease:{room_id}"

    @staticmethod
    def _channel_key(room_id: str) -> str:
        return f"room:events:{room_id}"

    async def acquire_room_lease(self, room_id: str) -> bool:
        """Acquire 10s room ownership lease (SCALE-02, REL-04)."""
        if self.redis is None:
            return True
        try:
            ok = await self.redis.set(
                self._lease_key(room_id),
                self.instance_id,
                nx=True,
                ex=self.lease_ttl_s,
            )
            if ok:
                LEASE_CHURN_TOTAL.labels(event="acquired").inc()
                return True
            owner = await self.redis.get(self._lease_key(room_id))
            if isinstance(owner, bytes):
                owner = owner.decode("utf-8")
            return owner == self.instance_id
        except RedisError as exc:
            logger.warning("Redis unavailable during lease acquire for %s: %s", room_id, exc)
            return True

    async def renew_room_lease(self, room_id: str) -> bool:
        if self.redis is None:
            return True
        try:
            res = await self.redis.eval(
                _LUA_RENEW_LEASE, 1, self._lease_key(room_id), self.instance_id, self.lease_ttl_s
            )
            if int(res) == 1:
                LEASE_CHURN_TOTAL.labels(event="renewed").inc()
                return True
            LEASE_CHURN_TOTAL.labels(event="lost").inc()
            return False
        except RedisError as exc:
            logger.warning("Redis unavailable during lease renew for %s: %s", room_id, exc)
            return True

    async def release_room_lease(self, room_id: str) -> None:
        if self.redis is None:
            return
        try:
            await self.redis.eval(_LUA_RELEASE_LEASE, 1, self._lease_key(room_id), self.instance_id)
            LEASE_CHURN_TOTAL.labels(event="released").inc()
        except RedisError:
            pass

    async def get_room_owner(self, room_id: str) -> str | None:
        if self.redis is None:
            return self.instance_id
        try:
            owner = await self.redis.get(self._lease_key(room_id))
            if isinstance(owner, bytes):
                return owner.decode("utf-8")
            return owner
        except RedisError:
            return None

    async def publish_room_event(self, room_id: str, envelope: dict[str, Any]) -> None:
        """Cross-instance fan-out via Redis pub/sub (SCALE-03)."""
        if self.redis is None:
            return
        try:
            payload = json.dumps({"origin": self.instance_id, "envelope": envelope})
            await self.redis.publish(self._channel_key(room_id), payload)
        except RedisError as exc:
            logger.warning("Redis pub/sub publish failed for %s: %s", room_id, exc)

    async def revoke_session(self, session_id: str, ttl_seconds: int = 86400) -> None:
        """SEC-04: Add session_id to Redis denylist (effective within 1s)."""
        self._local_revocations.add(session_id)
        if self.redis is None:
            return
        try:
            await self.redis.set(f"revoked:session:{session_id}", "1", ex=max(1, ttl_seconds))
        except RedisError as exc:
            logger.warning("Redis revocation write failed for %s: %s", session_id, exc)

    async def is_session_revoked(self, session_id: str) -> bool:
        if session_id in self._local_revocations:
            return True
        if self.redis is None:
            return False
        try:
            val = await self.redis.get(f"revoked:session:{session_id}")
            return val is not None
        except RedisError:
            return False

    async def get_cached_command_result(self, room_id: str, command_id: str) -> dict | None:
        key = f"idem:{room_id}:{command_id}"
        if key in self._local_idempotency:
            return self._local_idempotency[key]
        if self.redis is None:
            return None
        try:
            raw = await self.redis.get(key)
            if raw is None:
                return None
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            return json.loads(raw)
        except RedisError:
            return None

    async def cache_command_result(self, room_id: str, command_id: str, result: dict) -> None:
        """FR-VOTE-03: Store processed command_id for 24h."""
        key = f"idem:{room_id}:{command_id}"
        self._local_idempotency[key] = result
        if self.redis is None:
            return
        try:
            await self.redis.set(key, json.dumps(result), ex=86400)
        except RedisError as exc:
            logger.warning("Redis idempotency cache write failed: %s", exc)

    async def get_cached_search(self, query_key: str) -> list[dict] | None:
        if self.redis is None:
            return None
        try:
            raw = await self.redis.get(f"search:{query_key}")
            if raw is None:
                return None
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            return json.loads(raw)
        except RedisError:
            return None

    async def set_cached_search(self, query_key: str, items: list[dict], ttl_s: int = 60) -> None:
        """SCALE-06: Cache search results for 60s."""
        if self.redis is None:
            return
        try:
            await self.redis.set(f"search:{query_key}", json.dumps(items), ex=ttl_s)
        except RedisError:
            pass
