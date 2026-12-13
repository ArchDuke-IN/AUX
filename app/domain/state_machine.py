"""State machines for Room and Track lifecycles (REQUIREMENTS §4.1, §4.2)."""

from app.domain.errors import DomainError, ErrorCode
from app.domain.models import RoomStatus, TrackStatus


class RoomStateMachine:
    """Enforces valid room state transitions in one place (FR-ROOM-02)."""

    _TRANSITIONS: dict[RoomStatus, frozenset[RoomStatus]] = {
        RoomStatus.IDLE: frozenset({RoomStatus.PLAYING, RoomStatus.ENDED}),
        RoomStatus.PLAYING: frozenset({RoomStatus.PAUSED, RoomStatus.IDLE, RoomStatus.ENDED}),
        RoomStatus.PAUSED: frozenset({RoomStatus.PLAYING, RoomStatus.IDLE, RoomStatus.ENDED}),
        RoomStatus.ENDED: frozenset(),  # Terminal state
    }

    @classmethod
    def can_transition(cls, current: RoomStatus, target: RoomStatus) -> bool:
        return target in cls._TRANSITIONS[current]

    @classmethod
    def transition(cls, current: RoomStatus, target: RoomStatus) -> RoomStatus:
        if current == RoomStatus.ENDED:
            raise DomainError(ErrorCode.ROOM_ENDED, "Room has ended")
        if current == target:
            return target
        if not cls.can_transition(current, target):
            raise DomainError(
                ErrorCode.INVALID_MESSAGE,
                f"Invalid room state transition: {current.value} -> {target.value}",
            )
        return target


class TrackStateMachine:
    """Enforces valid track state transitions in one place (REQUIREMENTS §4.2)."""

    _TRANSITIONS: dict[TrackStatus, frozenset[TrackStatus]] = {
        TrackStatus.QUEUED: frozenset(
            {TrackStatus.PLAYING, TrackStatus.HIDDEN, TrackStatus.UNAVAILABLE}
        ),
        TrackStatus.HIDDEN: frozenset(
            {TrackStatus.QUEUED, TrackStatus.UNAVAILABLE}
        ),
        TrackStatus.PLAYING: frozenset(
            {TrackStatus.PLAYED, TrackStatus.SKIPPED, TrackStatus.UNAVAILABLE}
        ),
        TrackStatus.PLAYED: frozenset(),
        TrackStatus.SKIPPED: frozenset(),
        TrackStatus.UNAVAILABLE: frozenset(),
    }

    @classmethod
    def can_transition(cls, current: TrackStatus, target: TrackStatus) -> bool:
        return target in cls._TRANSITIONS[current]

    @classmethod
    def transition(cls, current: TrackStatus, target: TrackStatus) -> TrackStatus:
        if current == target:
            return target
        if not cls.can_transition(current, target):
            raise DomainError(
                ErrorCode.INVALID_MESSAGE,
                f"Invalid track state transition: {current.value} -> {target.value}",
            )
        return target
