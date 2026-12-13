"""Concurrency (1,000 simultaneous skips) and idempotency tests (FR-VOTE-03, FR-VOTE-06)."""

import asyncio
import time
import uuid

import pytest

from app.domain.models import ParticipantState, Role
from app.realtime.room_actor import ActorCommand


@pytest.mark.asyncio
async def test_1000_simultaneous_skip_commands_yield_one_track_change(test_app) -> None:
    """FR-VOTE-06: 1,000 simultaneous skip commands on one track produce exactly one track change."""
    repo = test_app.state.repo
    rm = test_app.state.room_manager

    user = await repo.upsert_user(
        email="conc@example.com", display_name="Host", auth_provider="magic_link"
    )
    room_id = "rm_conc_1000"
    host_pid = "p_host"
    await repo.create_room(
        room_id=room_id,
        name="Concurrency Room",
        host_user_id=user.id,
        host_participant_id=host_pid,
        host_display_name="Host",
        raw_invite_token="inv_conc_1000",
        feature_flags_snapshot={},
    )

    actor = await rm.get_or_load_actor(room_id)
    assert actor is not None

    # Add 1000 participants to the room so rate-limit per user doesn't block distinct users
    now_ms = int(time.time() * 1000)
    for i in range(1000):
        pid = f"p_guest_{i}"
        actor.state.participants[pid] = ParticipantState(
            participant_id=pid,
            display_name=f"G{i}",
            role=Role.GUEST,
            joined_at_ms=now_ms + i,
        )

    # Add 2 tracks: t1 starts playing, t2 is queued
    r_add1 = await actor.submit(
        ActorCommand(
            command_type="command.add_track",
            command_id=str(uuid.uuid4()),
            participant_id=host_pid,
            session_id="s_host",
            payload={
                "source": "stub",
                "provider_track_id": "sp1",
                "title": "Track 1",
                "artist": "Artist",
                "duration_ms": 180_000,
                "artwork_url": None,
            },
            client_room_version=0,
            ip_address=None,
        )
    )
    t1_id = r_add1["payload"]["result"]["track_id"]

    r_add2 = await actor.submit(
        ActorCommand(
            command_type="command.add_track",
            command_id=str(uuid.uuid4()),
            participant_id=host_pid,
            session_id="s_host",
            payload={
                "source": "stub",
                "provider_track_id": "sp2",
                "title": "Track 2",
                "artist": "Artist",
                "duration_ms": 180_000,
                "artwork_url": None,
            },
            client_room_version=1,
            ip_address=None,
        )
    )
    t2_id = r_add2["payload"]["result"]["track_id"]

    # Fire 1,000 simultaneous skip commands referencing t1_id
    # Note: per-room rate limit is 100/s, so we bypass rate-limit or test actor serialization directly.
    # Let's temporarily raise room rate-limit capacity for this test via monkeypatch on rate_limiter
    async def allow_all(room_id: str, participant_id: str):
        return True, 0

    actor.rate_limiter.check_command_limits = allow_all  # type: ignore[method-assign]

    tasks = [
        actor.submit(
            ActorCommand(
                command_type="command.vote_skip",
                command_id=str(uuid.uuid4()),
                participant_id=f"p_guest_{i}",
                session_id=f"s_guest_{i}",
                payload={"track_id": t1_id},
                client_room_version=actor.state.room_version,
                ip_address=None,
            )
        )
        for i in range(1000)
    ]
    results = await asyncio.gather(*tasks)

    skipped_acks = [
        r
        for r in results
        if r["type"] == "command.ack" and r["payload"]["result"].get("skipped") is True
    ]
    stale_errors = [
        r
        for r in results
        if r["type"] == "command.error"
        and r["payload"]["code"] == "NO_OP_STALE_TRACK"
    ]

    assert len(skipped_acks) == 1
    assert len(stale_errors) == 997  # 2 votes before skip + 1 skip + 997 stale
    assert actor.state.playback.track_id == t2_id


@pytest.mark.asyncio
async def test_idempotency_repeated_command_id(test_app) -> None:
    """FR-VOTE-03: Repeated command_id returns identical result without re-mutating state."""
    repo = test_app.state.repo
    rm = test_app.state.room_manager

    user = await repo.upsert_user(
        email="idem@example.com", display_name="Host", auth_provider="magic_link"
    )
    room_id = "rm_idem"
    host_pid = "p_host"
    await repo.create_room(
        room_id=room_id,
        name="Idem Room",
        host_user_id=user.id,
        host_participant_id=host_pid,
        host_display_name="Host",
        raw_invite_token="inv_idem",
        feature_flags_snapshot={},
    )
    actor = await rm.get_or_load_actor(room_id)
    assert actor is not None

    cmd_id = str(uuid.uuid4())
    cmd = ActorCommand(
        command_type="command.add_track",
        command_id=cmd_id,
        participant_id=host_pid,
        session_id="s_host",
        payload={
            "source": "stub",
            "provider_track_id": "sp1",
            "title": "Track 1",
            "artist": "Artist",
            "duration_ms": 180_000,
            "artwork_url": None,
        },
        client_room_version=0,
        ip_address=None,
    )
    res1 = await actor.submit(cmd)
    version_after_first = actor.state.room_version
    res2 = await actor.submit(
        ActorCommand(
            command_type="command.add_track",
            command_id=cmd_id,
            participant_id=host_pid,
            session_id="s_host",
            payload=cmd.payload,
            client_room_version=0,
            ip_address=None,
        )
    )
    assert res1 == res2
    assert actor.state.room_version == version_after_first
    assert len(actor.state.queue) == 1
