"""Pure domain engine for AUX room state transitions and command execution."""

from dataclasses import dataclass, field

from app.domain.errors import DomainError, ErrorCode
from app.domain.models import (
    AddMode,
    ParticipantState,
    PlaybackSnapshot,
    QueueItemState,
    Role,
    RoomState,
    RoomStatus,
    TrackStatus,
    VoteValue,
)
from app.domain.playback import compute_position_ms, is_track_finished
from app.domain.state_machine import RoomStateMachine, TrackStateMachine


@dataclass
class CommandResult:
    """Pure result of executing a domain command against RoomState."""

    room_version: int
    events: list[tuple[str, dict]] = field(default_factory=list)
    ack_payload: dict = field(default_factory=dict)
    revoked_participant_id: str | None = None
    duplicate_upvoted: bool = False


class RoomEngine:
    """Stateless pure functions operating on RoomState (no I/O)."""

    @staticmethod
    def sorted_queued(state: RoomState) -> list[QueueItemState]:
        """FR-QUEUE-01: net score desc, then insertion timestamp asc."""
        items = [t for t in state.queue if t.status == TrackStatus.QUEUED]
        items.sort(key=lambda t: (-t.net_score, t.created_at_ms, t.track_id))
        return items

    @staticmethod
    def hidden_items(state: RoomState) -> list[QueueItemState]:
        """FR-QUEUE-02: hidden items ordered by net score desc, insertion asc."""
        items = [t for t in state.queue if t.status == TrackStatus.HIDDEN]
        items.sort(key=lambda t: (-t.net_score, t.created_at_ms, t.track_id))
        return items

    @staticmethod
    def active_queue_count(state: RoomState) -> int:
        """FR-QUEUE-04: count of queued + hidden items against the 200-item cap."""
        return sum(
            1 for t in state.queue if t.status in (TrackStatus.QUEUED, TrackStatus.HIDDEN)
        )

    @staticmethod
    def get_playing_track(state: RoomState) -> QueueItemState | None:
        if state.playback.track_id is None:
            return None
        for t in state.queue:
            if t.track_id == state.playback.track_id and t.status == TrackStatus.PLAYING:
                return t
        return None

    @staticmethod
    def _ensure_active_room(state: RoomState) -> None:
        if state.status == RoomStatus.ENDED:
            raise DomainError(ErrorCode.ROOM_ENDED, "Room has ended")

    @staticmethod
    def _require_participant(state: RoomState, participant_id: str) -> ParticipantState:
        p = state.participants.get(participant_id)
        if p is None:
            raise DomainError(ErrorCode.SESSION_REVOKED, "Participant is not in this room")
        return p

    @staticmethod
    def _require_host(state: RoomState, participant_id: str) -> ParticipantState:
        p = RoomEngine._require_participant(state, participant_id)
        if p.role != Role.HOST:
            raise DomainError(ErrorCode.NOT_PERMITTED, "Host permission required")
        return p

    @staticmethod
    def _bump_version(state: RoomState) -> int:
        state.room_version += 1
        return state.room_version

    @classmethod
    def _start_next_track(
        cls,
        state: RoomState,
        now_ms: int,
        events: list[tuple[str, dict]],
        reason: str,
    ) -> None:
        """Pop the highest-ranked queued track and begin playback, or transition to idle."""
        state.skip_voters.clear()
        queued = cls.sorted_queued(state)
        if not queued:
            if state.status != RoomStatus.IDLE:
                state.status = RoomStateMachine.transition(state.status, RoomStatus.IDLE)
            state.playback = PlaybackSnapshot(
                track_id=None,
                state=RoomStatus.IDLE,
                position_at_anchor_ms=0,
                anchor_server_time_ms=now_ms,
                playback_rate=1.0,
            )
            events.append(
                (
                    "event.track_changed",
                    {
                        "track_id": None,
                        "reason": reason,
                        "playback": cls._playback_dict(state, now_ms),
                    },
                )
            )
            return

        next_track = queued[0]
        next_track.status = TrackStateMachine.transition(next_track.status, TrackStatus.PLAYING)
        state.status = RoomStateMachine.transition(state.status, RoomStatus.PLAYING)
        state.playback = PlaybackSnapshot(
            track_id=next_track.track_id,
            state=RoomStatus.PLAYING,
            position_at_anchor_ms=0,
            anchor_server_time_ms=now_ms,
            playback_rate=1.0,
        )
        events.append(
            (
                "event.track_changed",
                {
                    "track_id": next_track.track_id,
                    "track": cls.track_to_dict(next_track),
                    "reason": reason,
                    "playback": cls._playback_dict(state, now_ms),
                },
            )
        )

    @classmethod
    def add_track(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        track_id: str,
        source: str,
        provider_track_id: str,
        title: str,
        artist: str,
        duration_ms: int,
        artwork_url: str | None,
        now_ms: int,
    ) -> CommandResult:
        """FR-QUEUE-01..04, FR-HOST-01: Add track or upvote duplicate."""
        cls._ensure_active_room(state)
        actor = cls._require_participant(state, participant_id)

        if actor.role != Role.HOST:
            if state.add_mode == AddMode.HOST_ONLY:
                raise DomainError(ErrorCode.NOT_PERMITTED, "Only the host can add tracks")
            if state.add_mode == AddMode.APPROVED and not actor.is_approved:
                raise DomainError(ErrorCode.NOT_APPROVED, "Approval required to add tracks")

        # FR-QUEUE-03: Dedupe by (source, provider_track_id) in active queue
        for existing in state.queue:
            if (
                existing.status in (TrackStatus.QUEUED, TrackStatus.HIDDEN)
                and existing.source == source
                and existing.provider_track_id == provider_track_id
            ):
                if existing.votes.get(participant_id) != VoteValue.UP:
                    existing.votes[participant_id] = int(VoteValue.UP)
                    cls._apply_hide_threshold(state, existing)
                    version = cls._bump_version(state)
                    events = [
                        ("delta.votes", cls._vote_delta(existing)),
                        ("delta.queue", cls.queue_delta(state)),
                    ]
                    return CommandResult(
                        room_version=version,
                        events=events,
                        ack_payload={"track_id": existing.track_id, "duplicate_upvoted": True},
                        duplicate_upvoted=True,
                    )
                return CommandResult(
                    room_version=state.room_version,
                    events=[],
                    ack_payload={"track_id": existing.track_id, "duplicate_upvoted": True},
                    duplicate_upvoted=True,
                )

        # FR-QUEUE-04: Cap queue at 200
        if cls.active_queue_count(state) >= state.max_queue_size:
            raise DomainError(
                ErrorCode.QUEUE_FULL,
                f"Queue is full (max {state.max_queue_size} items)",
            )

        item = QueueItemState(
            track_id=track_id,
            source=source,
            provider_track_id=provider_track_id,
            title=title,
            artist=artist,
            duration_ms=duration_ms,
            artwork_url=artwork_url,
            added_by_id=actor.participant_id,
            added_by_name=actor.display_name,
            created_at_ms=now_ms,
            status=TrackStatus.QUEUED,
            votes={actor.participant_id: int(VoteValue.UP)},
        )
        state.queue.append(item)

        events: list[tuple[str, dict]] = []
        if state.status == RoomStatus.IDLE and state.playback.track_id is None:
            cls._start_next_track(state, now_ms, events, reason="auto_start")

        events.append(("delta.queue", cls.queue_delta(state)))
        version = cls._bump_version(state)
        return CommandResult(
            room_version=version,
            events=events,
            ack_payload={"track_id": item.track_id, "duplicate_upvoted": False},
        )

    @classmethod
    def _apply_hide_threshold(cls, state: RoomState, item: QueueItemState) -> None:
        """FR-QUEUE-02: Hide at <= -hide_threshold, restore when above."""
        if item.status == TrackStatus.QUEUED and item.net_score <= -state.hide_threshold:
            item.status = TrackStateMachine.transition(item.status, TrackStatus.HIDDEN)
        elif item.status == TrackStatus.HIDDEN and item.net_score > -state.hide_threshold:
            item.status = TrackStateMachine.transition(item.status, TrackStatus.QUEUED)

    @classmethod
    def vote(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        track_id: str,
        value: VoteValue,
    ) -> CommandResult:
        """FR-VOTE-01, FR-QUEUE-02: Cast, change, or clear a vote on a track."""
        cls._ensure_active_room(state)
        cls._require_participant(state, participant_id)

        target = next((t for t in state.queue if t.track_id == track_id), None)
        if target is None or target.status not in (
            TrackStatus.QUEUED,
            TrackStatus.HIDDEN,
            TrackStatus.PLAYING,
        ):
            raise DomainError(ErrorCode.NO_OP_STALE_TRACK, "Track is not active in queue")

        if value == VoteValue.NONE:
            target.votes.pop(participant_id, None)
        else:
            target.votes[participant_id] = int(value)

        cls._apply_hide_threshold(state, target)
        version = cls._bump_version(state)
        events = [
            ("delta.votes", cls._vote_delta(target)),
            ("delta.queue", cls.queue_delta(state)),
        ]
        return CommandResult(
            room_version=version,
            events=events,
            ack_payload={"track_id": target.track_id, "net_score": target.net_score},
        )

    @classmethod
    def vote_skip(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        track_id: str,
        now_ms: int,
    ) -> CommandResult:
        """FR-VOTE-02, FR-VOTE-05, FR-VOTE-06: Vote to skip current track."""
        cls._ensure_active_room(state)
        cls._require_participant(state, participant_id)

        current = cls.get_playing_track(state)
        if current is None or current.track_id != track_id:
            raise DomainError(
                ErrorCode.NO_OP_STALE_TRACK,
                "Skip vote references a stale or inactive track",
            )

        state.skip_voters.add(participant_id)
        events: list[tuple[str, dict]] = []
        skipped = False

        if len(state.skip_voters) >= state.skip_threshold:
            current.status = TrackStateMachine.transition(current.status, TrackStatus.SKIPPED)
            skipped = True
            cls._start_next_track(state, now_ms, events, reason="skipped")
            events.append(("delta.queue", cls.queue_delta(state)))
        else:
            events.append(
                (
                    "delta.votes",
                    {
                        "track_id": current.track_id,
                        "skip_count": len(state.skip_voters),
                        "skip_threshold": state.skip_threshold,
                    },
                )
            )

        version = cls._bump_version(state)
        return CommandResult(
            room_version=version,
            events=events,
            ack_payload={
                "track_id": track_id,
                "skipped": skipped,
                "skip_count": 0 if skipped else len(state.skip_voters),
                "skip_threshold": state.skip_threshold,
            },
        )

    @classmethod
    def remove_track(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        track_id: str,
        now_ms: int,
    ) -> CommandResult:
        """FR-QUEUE-06, FR-HOST-03: Remove own queued track or any track as host."""
        cls._ensure_active_room(state)
        actor = cls._require_participant(state, participant_id)

        target = next((t for t in state.queue if t.track_id == track_id), None)
        if target is None or target.status in (
            TrackStatus.PLAYED,
            TrackStatus.SKIPPED,
            TrackStatus.UNAVAILABLE,
        ):
            raise DomainError(ErrorCode.NO_OP_STALE_TRACK, "Track already finished or removed")

        if actor.role != Role.HOST:
            if target.added_by_id != actor.participant_id:
                raise DomainError(ErrorCode.NOT_PERMITTED, "Cannot remove another user's track")
            if target.status == TrackStatus.PLAYING:
                raise DomainError(ErrorCode.NOT_PERMITTED, "Guests cannot remove the playing track")

        events: list[tuple[str, dict]] = []
        was_playing = target.status == TrackStatus.PLAYING
        state.queue = [t for t in state.queue if t.track_id != track_id]

        if was_playing:
            cls._start_next_track(state, now_ms, events, reason="removed")

        events.append(("delta.queue", cls.queue_delta(state)))
        version = cls._bump_version(state)
        return CommandResult(
            room_version=version,
            events=events,
            ack_payload={"track_id": track_id, "removed": True},
        )

    @classmethod
    def play(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        now_ms: int,
    ) -> CommandResult:
        """FR-SYNC-06: Host starts or resumes playback."""
        cls._ensure_active_room(state)
        cls._require_host(state, participant_id)

        events: list[tuple[str, dict]] = []
        if state.status == RoomStatus.PAUSED and state.playback.track_id is not None:
            state.status = RoomStateMachine.transition(state.status, RoomStatus.PLAYING)
            state.playback = PlaybackSnapshot(
                track_id=state.playback.track_id,
                state=RoomStatus.PLAYING,
                position_at_anchor_ms=state.playback.position_at_anchor_ms,
                anchor_server_time_ms=now_ms,
                playback_rate=state.playback.playback_rate,
            )
            events.append(("delta.playback", cls._playback_dict(state, now_ms)))
        elif state.status == RoomStatus.IDLE:
            cls._start_next_track(state, now_ms, events, reason="host_play")
            events.append(("delta.queue", cls.queue_delta(state)))
        elif state.status == RoomStatus.PLAYING:
            return CommandResult(
                room_version=state.room_version,
                events=[],
                ack_payload=cls._playback_dict(state, now_ms),
            )

        version = cls._bump_version(state)
        return CommandResult(
            room_version=version,
            events=events,
            ack_payload=cls._playback_dict(state, now_ms),
        )

    @classmethod
    def pause(
        cls,
        state: RoomState,
        participant_id: str | None,
        *,
        now_ms: int,
        system: bool = False,
    ) -> CommandResult:
        """FR-SYNC-06, FR-ROOM-03: Host pauses playback (or system inactivity pause)."""
        cls._ensure_active_room(state)
        if not system:
            assert participant_id is not None
            cls._require_host(state, participant_id)

        if state.status != RoomStatus.PLAYING:
            return CommandResult(
                room_version=state.room_version,
                events=[],
                ack_payload=cls._playback_dict(state, now_ms),
            )

        current = cls.get_playing_track(state)
        pos = compute_position_ms(
            state.playback,
            now_ms,
            duration_ms=current.duration_ms if current else None,
        )
        state.status = RoomStateMachine.transition(state.status, RoomStatus.PAUSED)
        state.playback = PlaybackSnapshot(
            track_id=state.playback.track_id,
            state=RoomStatus.PAUSED,
            position_at_anchor_ms=pos,
            anchor_server_time_ms=now_ms,
            playback_rate=state.playback.playback_rate,
        )
        version = cls._bump_version(state)
        payload = cls._playback_dict(state, now_ms)
        return CommandResult(
            room_version=version,
            events=[("delta.playback", payload)],
            ack_payload=payload,
        )

    @classmethod
    def seek(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        position_ms: int,
        now_ms: int,
    ) -> CommandResult:
        """FR-SYNC-06: Host seeks within current track."""
        cls._ensure_active_room(state)
        cls._require_host(state, participant_id)

        current = cls.get_playing_track(state)
        if current is None or state.status not in (RoomStatus.PLAYING, RoomStatus.PAUSED):
            raise DomainError(ErrorCode.NO_OP_STALE_TRACK, "No active track to seek")

        clamped = max(0, min(position_ms, current.duration_ms))
        state.playback = PlaybackSnapshot(
            track_id=current.track_id,
            state=state.status,
            position_at_anchor_ms=clamped,
            anchor_server_time_ms=now_ms,
            playback_rate=state.playback.playback_rate,
        )
        version = cls._bump_version(state)
        payload = cls._playback_dict(state, now_ms)
        return CommandResult(
            room_version=version,
            events=[("delta.playback", payload)],
            ack_payload=payload,
        )

    @classmethod
    def set_add_mode(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        add_mode: AddMode,
    ) -> CommandResult:
        """FR-HOST-01: Host sets track add permission mode."""
        cls._ensure_active_room(state)
        cls._require_host(state, participant_id)

        state.add_mode = add_mode
        version = cls._bump_version(state)
        payload = {"add_mode": state.add_mode.value}
        return CommandResult(
            room_version=version,
            events=[("delta.roles", payload)],
            ack_payload=payload,
        )

    @classmethod
    def set_skip_threshold(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        threshold: int,
        now_ms: int,
    ) -> CommandResult:
        """FR-HOST-02: Host sets skip threshold (1..10)."""
        cls._ensure_active_room(state)
        cls._require_host(state, participant_id)

        if threshold < 1 or threshold > 10:
            raise DomainError(
                ErrorCode.INVALID_MESSAGE,
                "skip_threshold must be between 1 and 10",
            )

        state.skip_threshold = threshold
        events: list[tuple[str, dict]] = []
        current = cls.get_playing_track(state)
        if current is not None and len(state.skip_voters) >= state.skip_threshold:
            current.status = TrackStateMachine.transition(current.status, TrackStatus.SKIPPED)
            cls._start_next_track(state, now_ms, events, reason="skipped")
            events.append(("delta.queue", cls.queue_delta(state)))

        events.append(("delta.roles", {"skip_threshold": state.skip_threshold}))
        version = cls._bump_version(state)
        return CommandResult(
            room_version=version,
            events=events,
            ack_payload={"skip_threshold": state.skip_threshold},
        )

    @classmethod
    def remove_participant(
        cls,
        state: RoomState,
        participant_id: str,
        *,
        target_participant_id: str,
    ) -> CommandResult:
        """FR-HOST-03, SEC-04: Host removes a participant and revokes their session."""
        cls._ensure_active_room(state)
        cls._require_host(state, participant_id)

        if target_participant_id == participant_id:
            raise DomainError(ErrorCode.INVALID_MESSAGE, "Host cannot remove themselves")

        target = state.participants.pop(target_participant_id, None)
        if target is None:
            raise DomainError(ErrorCode.INVALID_MESSAGE, "Participant not found")

        state.skip_voters.discard(target_participant_id)
        version = cls._bump_version(state)
        return CommandResult(
            room_version=version,
            events=[
                ("delta.presence", cls.presence_delta(state)),
                (
                    "event.session_revoked",
                    {"participant_id": target_participant_id, "reason": "removed_by_host"},
                ),
            ],
            ack_payload={"removed_participant_id": target_participant_id},
            revoked_participant_id=target_participant_id,
        )

    @classmethod
    def transfer_host_if_needed(
        cls,
        state: RoomState,
        leaving_participant_id: str,
    ) -> tuple[int, list[tuple[str, dict]]] | None:
        """FR-ROLE-01: Transfer host role to longest-present connected participant."""
        if state.status == RoomStatus.ENDED:
            return None
        leaving = state.participants.get(leaving_participant_id)
        if leaving is None or leaving.role != Role.HOST:
            return None

        candidates = [
            p
            for pid, p in state.participants.items()
            if pid != leaving_participant_id and p.is_connected
        ]
        if not candidates:
            return None

        candidates.sort(key=lambda p: (p.joined_at_ms, p.participant_id))
        new_host = candidates[0]
        leaving.role = Role.GUEST
        new_host.role = Role.HOST
        if new_host.user_id:
            state.host_user_id = new_host.user_id

        version = cls._bump_version(state)
        events = [
            (
                "delta.roles",
                {
                    "host_participant_id": new_host.participant_id,
                    "participants": [
                        {"participant_id": p.participant_id, "role": p.role.value}
                        for p in state.participants.values()
                    ],
                },
            ),
            ("delta.presence", cls.presence_delta(state)),
        ]
        return version, events

    @classmethod
    def end_room(
        cls,
        state: RoomState,
        participant_id: str | None,
        *,
        now_ms: int,
        system: bool = False,
        reason: str = "ended_by_host",
    ) -> CommandResult:
        """FR-ROOM-04: End room, stop playback, notify all participants."""
        cls._ensure_active_room(state)
        if not system:
            assert participant_id is not None
            cls._require_host(state, participant_id)

        state.status = RoomStateMachine.transition(state.status, RoomStatus.ENDED)
        state.ended_at_ms = now_ms
        state.skip_voters.clear()
        state.playback = PlaybackSnapshot(
            track_id=None,
            state=RoomStatus.ENDED,
            position_at_anchor_ms=0,
            anchor_server_time_ms=now_ms,
            playback_rate=1.0,
        )
        version = cls._bump_version(state)
        payload = {"room_id": state.room_id, "reason": reason, "ended_at_ms": now_ms}
        return CommandResult(
            room_version=version,
            events=[("event.room_ended", payload)],
            ack_payload=payload,
        )

    @classmethod
    def advance_if_finished(cls, state: RoomState, now_ms: int) -> CommandResult | None:
        """FR-SYNC-07: Auto-advance when current track reaches duration + 1 s grace."""
        if state.status != RoomStatus.PLAYING:
            return None
        current = cls.get_playing_track(state)
        if current is None:
            return None
        if not is_track_finished(state.playback, now_ms, current.duration_ms):
            return None

        current.status = TrackStateMachine.transition(current.status, TrackStatus.PLAYED)
        events: list[tuple[str, dict]] = []
        cls._start_next_track(state, now_ms, events, reason="auto_advance")
        events.append(("delta.queue", cls.queue_delta(state)))
        version = cls._bump_version(state)
        return CommandResult(room_version=version, events=events)

    @classmethod
    def mark_track_unavailable(
        cls,
        state: RoomState,
        *,
        track_id: str,
        now_ms: int,
    ) -> CommandResult | None:
        """FR-SRC-03: Mark track unavailable and advance if currently playing."""
        if state.status == RoomStatus.ENDED:
            return None
        target = next((t for t in state.queue if t.track_id == track_id), None)
        if target is None or target.status in (
            TrackStatus.PLAYED,
            TrackStatus.SKIPPED,
            TrackStatus.UNAVAILABLE,
        ):
            return None

        was_playing = target.status == TrackStatus.PLAYING
        target.status = TrackStateMachine.transition(target.status, TrackStatus.UNAVAILABLE)
        events: list[tuple[str, dict]] = []
        if was_playing:
            cls._start_next_track(state, now_ms, events, reason="unavailable")
        events.append(("delta.queue", cls.queue_delta(state)))
        version = cls._bump_version(state)
        return CommandResult(room_version=version, events=events)

    @staticmethod
    def _vote_delta(item: QueueItemState) -> dict:
        return {
            "track_id": item.track_id,
            "upvotes": item.upvotes,
            "downvotes": item.downvotes,
            "net_score": item.net_score,
            "status": item.status.value,
        }

    @classmethod
    def _playback_dict(cls, state: RoomState, now_ms: int) -> dict:
        current = cls.get_playing_track(state)
        return {
            "track_id": state.playback.track_id,
            "state": state.playback.state.value,
            "position_at_anchor_ms": state.playback.position_at_anchor_ms,
            "anchor_server_time_ms": state.playback.anchor_server_time_ms,
            "playback_rate": state.playback.playback_rate,
            "computed_position_ms": compute_position_ms(
                state.playback,
                now_ms,
                duration_ms=current.duration_ms if current else None,
            ),
        }

    @staticmethod
    def track_to_dict(item: QueueItemState, *, include_downvoters: bool = False) -> dict:
        data = {
            "track_id": item.track_id,
            "source": item.source,
            "provider_track_id": item.provider_track_id,
            "title": item.title,
            "artist": item.artist,
            "duration_ms": item.duration_ms,
            "artwork_url": item.artwork_url,
            "added_by_id": item.added_by_id,
            "added_by_name": item.added_by_name,
            "created_at_ms": item.created_at_ms,
            "status": item.status.value,
            "upvotes": item.upvotes,
            "downvotes": item.downvotes,
            "net_score": item.net_score,
        }
        if include_downvoters:
            data["downvoter_ids"] = item.downvoter_ids
        return data

    @classmethod
    def queue_delta(cls, state: RoomState) -> dict:
        return {
            "queued": [cls.track_to_dict(t) for t in cls.sorted_queued(state)],
            "hidden_count": len(cls.hidden_items(state)),
            "hidden": [cls.track_to_dict(t) for t in cls.hidden_items(state)],
        }

    @staticmethod
    def presence_delta(state: RoomState) -> dict:
        """FR-PRES-02: Cap visible presence list at 50, report overflow count."""
        connected = [p for p in state.participants.values() if p.is_connected]
        connected.sort(key=lambda p: (p.joined_at_ms, p.participant_id))
        visible = connected[:50]
        overflow = max(0, len(connected) - 50)
        return {
            "participants": [
                {
                    "participant_id": p.participant_id,
                    "display_name": p.display_name,
                    "role": p.role.value,
                    "is_approved": p.is_approved,
                    "is_connected": p.is_connected,
                }
                for p in visible
            ],
            "total_connected": len(connected),
            "overflow_count": overflow,
        }

    @classmethod
    def build_snapshot(
        cls,
        state: RoomState,
        now_ms: int,
        *,
        for_host: bool = False,
    ) -> dict:
        """FR-RT-02, FR-VOTE-07: Full room snapshot; downvoter_ids included only for host."""
        current = cls.get_playing_track(state)
        history = [
            cls.track_to_dict(t, include_downvoters=for_host)
            for t in state.queue
            if t.status in (TrackStatus.PLAYED, TrackStatus.SKIPPED, TrackStatus.UNAVAILABLE)
        ]
        return {
            "room_id": state.room_id,
            "name": state.name,
            "status": state.status.value,
            "room_version": state.room_version,
            "add_mode": state.add_mode.value,
            "skip_threshold": state.skip_threshold,
            "hide_threshold": state.hide_threshold,
            "current_track": (
                cls.track_to_dict(current, include_downvoters=for_host) if current else None
            ),
            "playback": cls._playback_dict(state, now_ms),
            "skip_count": len(state.skip_voters),
            "queued": [
                cls.track_to_dict(t, include_downvoters=for_host)
                for t in cls.sorted_queued(state)
            ],
            "hidden": [
                cls.track_to_dict(t, include_downvoters=for_host)
                for t in cls.hidden_items(state)
            ],
            "history": history,
            "presence": cls.presence_delta(state),
        }
