"""Unit tests for pure domain logic (no I/O, no database)."""

import pytest

from app.domain import (
    AddMode,
    DomainError,
    ErrorCode,
    ParticipantState,
    PlaybackSnapshot,
    Role,
    RoomEngine,
    RoomState,
    RoomStateMachine,
    RoomStatus,
    TrackStateMachine,
    TrackStatus,
    VoteValue,
    compute_position_ms,
    is_track_finished,
)


def make_room() -> RoomState:
    state = RoomState(room_id="room-1", name="Chill Room", host_user_id="user-host")
    state.participants["p-host"] = ParticipantState(
        participant_id="p-host",
        display_name="Host",
        role=Role.HOST,
        joined_at_ms=100,
        user_id="user-host",
    )
    state.participants["p-g1"] = ParticipantState(
        participant_id="p-g1",
        display_name="Guest 1",
        role=Role.GUEST,
        joined_at_ms=200,
    )
    state.participants["p-g2"] = ParticipantState(
        participant_id="p-g2",
        display_name="Guest 2",
        role=Role.GUEST,
        joined_at_ms=300,
    )
    state.participants["p-g3"] = ParticipantState(
        participant_id="p-g3",
        display_name="Guest 3",
        role=Role.GUEST,
        joined_at_ms=400,
    )
    return state


def test_room_state_machine_transitions() -> None:
    assert RoomStateMachine.transition(RoomStatus.IDLE, RoomStatus.PLAYING) == RoomStatus.PLAYING
    assert RoomStateMachine.transition(RoomStatus.PLAYING, RoomStatus.PAUSED) == RoomStatus.PAUSED
    assert RoomStateMachine.transition(RoomStatus.PAUSED, RoomStatus.PLAYING) == RoomStatus.PLAYING
    assert RoomStateMachine.transition(RoomStatus.PLAYING, RoomStatus.ENDED) == RoomStatus.ENDED

    with pytest.raises(DomainError) as exc:
        RoomStateMachine.transition(RoomStatus.IDLE, RoomStatus.PAUSED)
    assert exc.value.code == ErrorCode.INVALID_MESSAGE

    with pytest.raises(DomainError) as exc2:
        RoomStateMachine.transition(RoomStatus.ENDED, RoomStatus.IDLE)
    assert exc2.value.code == ErrorCode.ROOM_ENDED


def test_track_state_machine_transitions() -> None:
    assert TrackStateMachine.transition(TrackStatus.QUEUED, TrackStatus.HIDDEN) == TrackStatus.HIDDEN
    assert TrackStateMachine.transition(TrackStatus.HIDDEN, TrackStatus.QUEUED) == TrackStatus.QUEUED
    assert TrackStateMachine.transition(TrackStatus.PLAYING, TrackStatus.SKIPPED) == TrackStatus.SKIPPED

    with pytest.raises(DomainError) as exc:
        TrackStateMachine.transition(TrackStatus.PLAYED, TrackStatus.QUEUED)
    assert exc.value.code == ErrorCode.INVALID_MESSAGE


def test_queue_ordering_by_score_and_timestamp() -> None:
    """FR-QUEUE-01: net score desc, then insertion timestamp asc."""
    room = make_room()
    # First track auto-starts playing
    RoomEngine.add_track(
        room, "p-host",
        track_id="t0", source="spotify", provider_track_id="sp0",
        title="Playing", artist="A", duration_ms=180000, artwork_url=None, now_ms=1000,
    )
    RoomEngine.add_track(
        room, "p-g1",
        track_id="t1", source="spotify", provider_track_id="sp1",
        title="Track 1", artist="A", duration_ms=180000, artwork_url=None, now_ms=2000,
    )
    RoomEngine.add_track(
        room, "p-g2",
        track_id="t2", source="spotify", provider_track_id="sp2",
        title="Track 2", artist="B", duration_ms=180000, artwork_url=None, now_ms=3000,
    )
    RoomEngine.add_track(
        room, "p-g3",
        track_id="t3", source="spotify", provider_track_id="sp3",
        title="Track 3", artist="C", duration_ms=180000, artwork_url=None, now_ms=2500,
    )
    # Upvote t2 so its net score is 2 > t1 (1) and t3 (1)
    RoomEngine.vote(room, "p-g1", track_id="t2", value=VoteValue.UP)
    ordered = [t.track_id for t in RoomEngine.sorted_queued(room)]
    assert ordered == ["t2", "t1", "t3"]


def test_hide_and_restore_threshold() -> None:
    """FR-QUEUE-02: hidden at net score <= -3, restorable by upvotes."""
    room = make_room()
    room.participants["p-g4"] = ParticipantState("p-g4", "G4", Role.GUEST, 500)
    RoomEngine.add_track(
        room, "p-host",
        track_id="t0", source="spotify", provider_track_id="sp0",
        title="Playing", artist="A", duration_ms=180000, artwork_url=None, now_ms=1000,
    )
    RoomEngine.add_track(
        room, "p-host",
        track_id="t1", source="spotify", provider_track_id="sp1",
        title="Unpopular", artist="A", duration_ms=180000, artwork_url=None, now_ms=2000,
    )
    # Remove host's initial upvote, then 3 downvotes -> -3
    RoomEngine.vote(room, "p-host", track_id="t1", value=VoteValue.NONE)
    RoomEngine.vote(room, "p-g1", track_id="t1", value=VoteValue.DOWN)
    RoomEngine.vote(room, "p-g2", track_id="t1", value=VoteValue.DOWN)
    RoomEngine.vote(room, "p-g3", track_id="t1", value=VoteValue.DOWN)

    assert [t.track_id for t in RoomEngine.hidden_items(room)] == ["t1"]
    assert RoomEngine.sorted_queued(room) == []

    # Upvote restores it above -3
    RoomEngine.vote(room, "p-g4", track_id="t1", value=VoteValue.UP)
    assert [t.track_id for t in RoomEngine.sorted_queued(room)] == ["t1"]
    assert RoomEngine.hidden_items(room) == []


def test_queue_cap_200() -> None:
    """FR-QUEUE-04: cap queue at 200 items."""
    room = make_room()
    RoomEngine.add_track(
        room, "p-host",
        track_id="t-play", source="spotify", provider_track_id="sp-play",
        title="Play", artist="A", duration_ms=180000, artwork_url=None, now_ms=100,
    )
    for i in range(200):
        RoomEngine.add_track(
            room, "p-host",
            track_id=f"t-{i}", source="spotify", provider_track_id=f"sp-{i}",
            title=f"Track {i}", artist="A", duration_ms=180000, artwork_url=None, now_ms=200 + i,
        )
    with pytest.raises(DomainError) as exc:
        RoomEngine.add_track(
            room, "p-host",
            track_id="t-overflow", source="spotify", provider_track_id="sp-overflow",
            title="Overflow", artist="A", duration_ms=180000, artwork_url=None, now_ms=1000,
        )
    assert exc.value.code == ErrorCode.QUEUE_FULL


def test_duplicate_track_upvotes() -> None:
    """FR-QUEUE-03: re-adding an existing queued track upvotes it."""
    room = make_room()
    RoomEngine.add_track(
        room, "p-host",
        track_id="t0", source="spotify", provider_track_id="sp0",
        title="Playing", artist="A", duration_ms=180000, artwork_url=None, now_ms=1000,
    )
    RoomEngine.add_track(
        room, "p-g1",
        track_id="t1", source="spotify", provider_track_id="sp1",
        title="Track 1", artist="A", duration_ms=180000, artwork_url=None, now_ms=2000,
    )
    res = RoomEngine.add_track(
        room, "p-g2",
        track_id="t1-dup", source="spotify", provider_track_id="sp1",
        title="Track 1", artist="A", duration_ms=180000, artwork_url=None, now_ms=3000,
    )
    assert res.duplicate_upvoted is True
    assert RoomEngine.sorted_queued(room)[0].net_score == 2


def test_skip_votes_stale_and_concurrent() -> None:
    """FR-VOTE-02, FR-VOTE-05, FR-VOTE-06."""
    room = make_room()
    RoomEngine.add_track(
        room, "p-host",
        track_id="t1", source="spotify", provider_track_id="sp1",
        title="One", artist="A", duration_ms=180000, artwork_url=None, now_ms=1000,
    )
    RoomEngine.add_track(
        room, "p-g1",
        track_id="t2", source="spotify", provider_track_id="sp2",
        title="Two", artist="A", duration_ms=180000, artwork_url=None, now_ms=1100,
    )

    # Stale track ID rejected
    with pytest.raises(DomainError) as exc:
        RoomEngine.vote_skip(room, "p-g1", track_id="wrong-id", now_ms=1200)
    assert exc.value.code == ErrorCode.NO_OP_STALE_TRACK

    # Default threshold is 3
    r1 = RoomEngine.vote_skip(room, "p-g1", track_id="t1", now_ms=1200)
    assert r1.ack_payload["skipped"] is False
    r2 = RoomEngine.vote_skip(room, "p-g2", track_id="t1", now_ms=1300)
    assert r2.ack_payload["skipped"] is False
    r3 = RoomEngine.vote_skip(room, "p-g3", track_id="t1", now_ms=1400)
    assert r3.ack_payload["skipped"] is True
    assert room.playback.track_id == "t2"
    assert room.skip_voters == set()

    # Subsequent skip referencing t1 is NO_OP_STALE_TRACK
    with pytest.raises(DomainError) as exc2:
        RoomEngine.vote_skip(room, "p-host", track_id="t1", now_ms=1500)
    assert exc2.value.code == ErrorCode.NO_OP_STALE_TRACK


def test_playback_position_and_auto_advance() -> None:
    """FR-SYNC-02, FR-SYNC-07."""
    snap = PlaybackSnapshot(
        track_id="t1",
        state=RoomStatus.PLAYING,
        position_at_anchor_ms=10_000,
        anchor_server_time_ms=1_000_000,
        playback_rate=1.0,
    )
    assert compute_position_ms(snap, 1_005_000, duration_ms=60_000) == 15_000
    assert is_track_finished(snap, 1_050_500, duration_ms=60_000) is False
    assert is_track_finished(snap, 1_051_000, duration_ms=60_000) is True


def test_add_modes_and_host_controls() -> None:
    """FR-HOST-01..03, FR-ROLE-01, FR-VOTE-07."""
    room = make_room()
    RoomEngine.set_add_mode(room, "p-host", add_mode=AddMode.HOST_ONLY)
    with pytest.raises(DomainError) as exc:
        RoomEngine.add_track(
            room, "p-g1",
            track_id="t1", source="spotify", provider_track_id="sp1",
            title="Denied", artist="A", duration_ms=180000, artwork_url=None, now_ms=1000,
        )
    assert exc.value.code == ErrorCode.NOT_PERMITTED

    RoomEngine.set_add_mode(room, "p-host", add_mode=AddMode.APPROVED)
    with pytest.raises(DomainError) as exc2:
        RoomEngine.add_track(
            room, "p-g1",
            track_id="t1", source="spotify", provider_track_id="sp1",
            title="Denied", artist="A", duration_ms=180000, artwork_url=None, now_ms=1000,
        )
    assert exc2.value.code == ErrorCode.NOT_APPROVED

    # Host transfer to longest-present connected guest (p-g1 at joined_at_ms=200)
    res = RoomEngine.transfer_host_if_needed(room, "p-host")
    assert res is not None
    assert room.participants["p-g1"].role == Role.HOST


def test_downvoter_visibility_host_only() -> None:
    """FR-VOTE-07: downvoter identities visible to host only."""
    room = make_room()
    RoomEngine.add_track(
        room, "p-host",
        track_id="t1", source="spotify", provider_track_id="sp1",
        title="One", artist="A", duration_ms=180000, artwork_url=None, now_ms=1000,
    )
    RoomEngine.vote(room, "p-g1", track_id="t1", value=VoteValue.DOWN)

    guest_snap = RoomEngine.build_snapshot(room, now_ms=1100, for_host=False)
    host_snap = RoomEngine.build_snapshot(room, now_ms=1100, for_host=True)
    assert "downvoter_ids" not in guest_snap["current_track"]
    assert host_snap["current_track"]["downvoter_ids"] == ["p-g1"]
