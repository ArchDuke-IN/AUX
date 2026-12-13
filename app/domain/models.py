"""Pure domain state models (no I/O, no framework dependencies)."""

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum


class RoomStatus(StrEnum):
    """Room lifecycle states (FR-ROOM-02, REQUIREMENTS §4.1)."""

    IDLE = "idle"
    PLAYING = "playing"
    PAUSED = "paused"
    ENDED = "ended"


class TrackStatus(StrEnum):
    """Track lifecycle states (REQUIREMENTS §4.2)."""

    QUEUED = "queued"
    PLAYING = "playing"
    PLAYED = "played"
    SKIPPED = "skipped"
    HIDDEN = "hidden"
    UNAVAILABLE = "unavailable"


class AddMode(StrEnum):
    """Host-configurable track add permission modes (FR-HOST-01)."""

    EVERYONE = "everyone"
    APPROVED = "approved"
    HOST_ONLY = "host_only"


class Role(StrEnum):
    """Participant role within a room."""

    HOST = "host"
    GUEST = "guest"


class VoteValue(IntEnum):
    """Allowed vote values per user per track (FR-VOTE-01)."""

    DOWN = -1
    NONE = 0
    UP = 1


@dataclass
class ParticipantState:
    """In-memory state of a room participant."""

    participant_id: str
    display_name: str
    role: Role
    joined_at_ms: int
    is_approved: bool = False
    is_connected: bool = True
    last_seen_ms: int = 0
    user_id: str | None = None


@dataclass
class QueueItemState:
    """In-memory state of a track in the room queue or history."""

    track_id: str
    source: str
    provider_track_id: str
    title: str
    artist: str
    duration_ms: int
    artwork_url: str | None
    added_by_id: str
    added_by_name: str
    created_at_ms: int
    status: TrackStatus = TrackStatus.QUEUED
    votes: dict[str, int] = field(default_factory=dict)  # participant_id -> +1 / -1

    @property
    def upvotes(self) -> int:
        return sum(1 for v in self.votes.values() if v > 0)

    @property
    def downvotes(self) -> int:
        return sum(1 for v in self.votes.values() if v < 0)

    @property
    def net_score(self) -> int:
        return sum(self.votes.values())

    @property
    def downvoter_ids(self) -> list[str]:
        return [pid for pid, v in self.votes.items() if v < 0]


@dataclass
class PlaybackSnapshot:
    """Authoritative server playback state (FR-SYNC-01)."""

    track_id: str | None = None
    state: RoomStatus = RoomStatus.IDLE
    position_at_anchor_ms: int = 0
    anchor_server_time_ms: int = 0
    playback_rate: float = 1.0


@dataclass
class RoomState:
    """Complete in-memory state of a listening room."""

    room_id: str
    name: str
    host_user_id: str
    room_version: int = 0
    status: RoomStatus = RoomStatus.IDLE
    add_mode: AddMode = AddMode.EVERYONE
    skip_threshold: int = 3
    hide_threshold: int = 3
    max_queue_size: int = 200
    playback: PlaybackSnapshot = field(default_factory=PlaybackSnapshot)
    participants: dict[str, ParticipantState] = field(default_factory=dict)
    queue: list[QueueItemState] = field(default_factory=list)
    skip_voters: set[str] = field(default_factory=set)
    ended_at_ms: int | None = None
