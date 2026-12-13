"""Pure domain logic for AUX (I/O-free)."""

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
from app.domain.room_engine import RoomEngine
from app.domain.state_machine import RoomStateMachine, TrackStateMachine

__all__ = [
    "AddMode",
    "DomainError",
    "ErrorCode",
    "ParticipantState",
    "PlaybackSnapshot",
    "QueueItemState",
    "Role",
    "RoomEngine",
    "RoomState",
    "RoomStateMachine",
    "RoomStatus",
    "TrackStateMachine",
    "TrackStatus",
    "VoteValue",
    "compute_position_ms",
    "is_track_finished",
]
