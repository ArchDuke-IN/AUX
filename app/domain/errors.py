"""Domain error codes and exceptions."""

from enum import StrEnum


class ErrorCode(StrEnum):
    """Protocol error codes defined in the AUX specification."""

    QUEUE_FULL = "QUEUE_FULL"
    NOT_PERMITTED = "NOT_PERMITTED"
    NOT_APPROVED = "NOT_APPROVED"
    DUPLICATE_UPVOTED = "DUPLICATE_UPVOTED"
    NO_OP_STALE_TRACK = "NO_OP_STALE_TRACK"
    SESSION_REVOKED = "SESSION_REVOKED"
    ROOM_ENDED = "ROOM_ENDED"
    RATE_LIMITED = "RATE_LIMITED"
    TEMPORARILY_UNAVAILABLE = "TEMPORARILY_UNAVAILABLE"
    INVALID_MESSAGE = "INVALID_MESSAGE"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"


class DomainError(Exception):
    """Raised when a domain invariant or permission rule is violated."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
