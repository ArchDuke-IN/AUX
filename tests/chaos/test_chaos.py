"""Chaos tests: instance kill mid-playback (REL-04), Redis outage (REL-06), Postgres outage (REL-05)."""

import uuid

import fakeredis.aioredis
import pytest
from redis.exceptions import RedisError
from sqlalchemy.exc import OperationalError

from app.infra.rate_limiter import RateLimiter
from app.infra.redis_coord import RedisCoordinator
from app.realtime.gateway import RoomManager
from app.realtime.room_actor import ActorCommand


@pytest.mark.asyncio
async def test_chaos_kill_owning_instance_mid_playback_rehydrates(test_app) -> None:
    """REL-04: Killing owning instance mid-playback lets another instance rehydrate from PostgreSQL."""
    repo = test_app.state.repo
    rm1 = test_app.state.room_manager

    user = await repo.upsert_user(
        email="chaos1@example.com", display_name="Host", auth_provider="magic_link"
    )
    room_id = "rm_chaos_rehydrate"
    host_pid = "p_host"
    await repo.create_room(
        room_id=room_id,
        name="Chaos Room",
        host_user_id=user.id,
        host_participant_id=host_pid,
        host_display_name="Host",
        raw_invite_token="inv_chaos_1",
        feature_flags_snapshot={},
    )

    actor1 = await rm1.get_or_load_actor(room_id)
    assert actor1 is not None
    await actor1.submit(
        ActorCommand(
            command_type="command.add_track",
            command_id=str(uuid.uuid4()),
            participant_id=host_pid,
            session_id="s1",
            payload={
                "source": "stub",
                "provider_track_id": "sp-chaos",
                "title": "Chaos Track",
                "artist": "Artist",
                "duration_ms": 200_000,
                "artwork_url": None,
            },
            client_room_version=0,
            ip_address=None,
        )
    )
    saved_version = actor1.state.room_version
    saved_track_id = actor1.state.playback.track_id

    # Simulate owning instance crash
    await actor1.stop()

    # Second instance takes over and rehydrates from PostgreSQL
    coord2 = RedisCoordinator(test_app.state.redis_client, instance_id="aux-instance-2")
    rm2 = RoomManager(repo=repo, coord=coord2, rate_limiter=RateLimiter(test_app.state.redis_client))
    actor2 = await rm2.get_or_load_actor(room_id)
    assert actor2 is not None
    assert actor2.state.room_version == saved_version
    assert actor2.state.playback.track_id == saved_track_id
    await actor2.stop()


@pytest.mark.asyncio
async def test_chaos_redis_outage_degrades_gracefully(test_app) -> None:
    """REL-06: On Redis outage, rooms continue on owning instance with in-memory rate limiting."""
    repo = test_app.state.repo

    class DownRedis:
        async def eval(self, *args, **kwargs):
            raise RedisError("Redis down")

        async def get(self, *args, **kwargs):
            raise RedisError("Redis down")

        async def set(self, *args, **kwargs):
            raise RedisError("Redis down")

        async def publish(self, *args, **kwargs):
            raise RedisError("Redis down")

    down_redis = DownRedis()
    coord = RedisCoordinator(down_redis, instance_id="aux-degraded")  # type: ignore[arg-type]
    rl = RateLimiter(down_redis)  # type: ignore[arg-type]
    rm = RoomManager(repo=repo, coord=coord, rate_limiter=rl)

    user = await repo.upsert_user(
        email="chaos2@example.com", display_name="Host", auth_provider="magic_link"
    )
    room_id = "rm_chaos_redis"
    await repo.create_room(
        room_id=room_id,
        name="Redis Outage Room",
        host_user_id=user.id,
        host_participant_id="p_host",
        host_display_name="Host",
        raw_invite_token="inv_chaos_2",
        feature_flags_snapshot={},
    )
    actor = await rm.get_or_load_actor(room_id)
    assert actor is not None
    res = await actor.submit(
        ActorCommand(
            command_type="command.add_track",
            command_id=str(uuid.uuid4()),
            participant_id="p_host",
            session_id="s1",
            payload={
                "source": "stub",
                "provider_track_id": "sp-r",
                "title": "Survives Redis Outage",
                "artist": "Artist",
                "duration_ms": 180_000,
                "artwork_url": None,
            },
            client_room_version=0,
            ip_address=None,
        )
    )
    assert res["type"] == "command.ack"
    await actor.stop()


@pytest.mark.asyncio
async def test_chaos_postgres_outage_rejects_with_temporarily_unavailable_no_partial_writes(
    test_app,
) -> None:
    """REL-05: Postgres outage returns TEMPORARILY_UNAVAILABLE with zero partial state writes."""
    repo = test_app.state.repo
    rm = test_app.state.room_manager

    user = await repo.upsert_user(
        email="chaos3@example.com", display_name="Host", auth_provider="magic_link"
    )
    room_id = "rm_chaos_pg"
    await repo.create_room(
        room_id=room_id,
        name="PG Outage Room",
        host_user_id=user.id,
        host_participant_id="p_host",
        host_display_name="Host",
        raw_invite_token="inv_chaos_3",
        feature_flags_snapshot={},
    )
    actor = await rm.get_or_load_actor(room_id)
    assert actor is not None
    version_before = actor.state.room_version

    # Simulate PostgreSQL outage on persist_room_mutation
    orig_persist = repo.persist_room_mutation

    async def failing_persist(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("PostgreSQL down"))

    repo.persist_room_mutation = failing_persist  # type: ignore[method-assign]
    try:
        res = await actor.submit(
            ActorCommand(
                command_type="command.add_track",
                command_id=str(uuid.uuid4()),
                participant_id="p_host",
                session_id="s1",
                payload={
                    "source": "stub",
                    "provider_track_id": "sp-pg",
                    "title": "Should Rollback",
                    "artist": "Artist",
                    "duration_ms": 180_000,
                    "artwork_url": None,
                },
                client_room_version=0,
                ip_address=None,
            )
        )
    finally:
        repo.persist_room_mutation = orig_persist  # type: ignore[method-assign]

    assert res["type"] == "command.error"
    assert res["payload"]["code"] == "TEMPORARILY_UNAVAILABLE"
    assert actor.state.room_version == version_before
    assert actor.state.queue == []
