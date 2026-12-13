"""Additional unit tests for RoomEngine edge cases & >90% coverage (MAINT-01)."""

import pytest

from app.domain import (
    DomainError,
    ErrorCode,
    ParticipantState,
    Role,
    RoomEngine,
    RoomState,
    RoomStatus,
    TrackStatus,
    VoteValue,
)


def _room() -> RoomState:
    s = RoomState(room_id="r1", name="R1", host_user_id="u-host")
    s.participants["p-host"] = ParticipantState("p-host", "Host", Role.HOST, 100, user_id="u-host")
    s.participants["p-g1"] = ParticipantState("p-g1", "G1", Role.GUEST, 200)
    s.participants["p-g2"] = ParticipantState("p-g2", "G2", Role.GUEST, 300)
    return s


def test_remove_track_guest_and_host_and_playing() -> None:
    room = _room()
    RoomEngine.add_track(
        room, "p-host", track_id="t1", source="stub", provider_track_id="s1",
        title="One", artist="A", duration_ms=10000, artwork_url=None, now_ms=100,
    )
    RoomEngine.add_track(
        room, "p-g1", track_id="t2", source="stub", provider_track_id="s2",
        title="Two", artist="A", duration_ms=10000, artwork_url=None, now_ms=200,
    )

    # Guest cannot remove playing track
    with pytest.raises(DomainError) as exc:
        RoomEngine.remove_track(room, "p-g1", track_id="t1", now_ms=300)
    assert exc.value.code == ErrorCode.NOT_PERMITTED

    # Guest cannot remove another user's track
    with pytest.raises(DomainError) as exc2:
        RoomEngine.remove_track(room, "p-g2", track_id="t2", now_ms=300)
    assert exc2.value.code == ErrorCode.NOT_PERMITTED

    # Host removes playing track -> advances to t2
    RoomEngine.remove_track(room, "p-host", track_id="t1", now_ms=300)
    assert room.playback.track_id == "t2"

    # Host removes last playing track -> transitions to idle
    RoomEngine.remove_track(room, "p-host", track_id="t2", now_ms=400)
    assert room.status == RoomStatus.IDLE
    assert room.playback.track_id is None


def test_play_pause_seek_and_unavailable() -> None:
    room = _room()
    # Seek when idle fails
    with pytest.raises(DomainError) as exc:
        RoomEngine.seek(room, "p-host", position_ms=1000, now_ms=100)
    assert exc.value.code == ErrorCode.NO_OP_STALE_TRACK

    RoomEngine.add_track(
        room, "p-host", track_id="t1", source="stub", provider_track_id="s1",
        title="One", artist="A", duration_ms=10000, artwork_url=None, now_ms=100,
    )
    RoomEngine.add_track(
        room, "p-host", track_id="t2", source="stub", provider_track_id="s2",
        title="Two", artist="A", duration_ms=10000, artwork_url=None, now_ms=200,
    )
    # Pause -> Play -> Seek
    RoomEngine.pause(room, "p-host", now_ms=2000)
    assert room.status == RoomStatus.PAUSED
    RoomEngine.play(room, "p-host", now_ms=3000)
    assert room.status == RoomStatus.PLAYING
    RoomEngine.seek(room, "p-host", position_ms=5000, now_ms=4000)
    assert room.playback.position_at_anchor_ms == 5000

    # Mark playing track unavailable -> advances to t2
    res = RoomEngine.mark_track_unavailable(room, track_id="t1", now_ms=5000)
    assert res is not None
    assert room.playback.track_id == "t2"
    assert next(t for t in room.queue if t.track_id == "t1").status == TrackStatus.UNAVAILABLE


def test_skip_threshold_lowered_triggers_skip_and_presence_cap_50() -> None:
    room = _room()
    for i in range(55):
        room.participants[f"px-{i}"] = ParticipantState(f"px-{i}", f"User {i}", Role.GUEST, 1000 + i)

    pres = RoomEngine.presence_delta(room)
    assert len(pres["participants"]) == 50
    assert pres["overflow_count"] == 8  # 58 total - 50 visible

    RoomEngine.add_track(
        room, "p-host", track_id="t1", source="stub", provider_track_id="s1",
        title="One", artist="A", duration_ms=10000, artwork_url=None, now_ms=100,
    )
    RoomEngine.add_track(
        room, "p-host", track_id="t2", source="stub", provider_track_id="s2",
        title="Two", artist="A", duration_ms=10000, artwork_url=None, now_ms=200,
    )
    RoomEngine.vote_skip(room, "p-g1", track_id="t1", now_ms=300)
    RoomEngine.vote_skip(room, "p-g2", track_id="t1", now_ms=300)
    # Lowering threshold from 3 to 2 triggers immediate skip
    RoomEngine.set_skip_threshold(room, "p-host", threshold=2, now_ms=400)
    assert room.playback.track_id == "t2"
