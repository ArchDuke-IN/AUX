"""Versioned WebSocket protocol schemas (FR-RT-01, SEC-05)."""

from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.errors import ErrorCode
from app.domain.models import AddMode


class ClientMessageType(StrEnum):
    ADD_TRACK = "command.add_track"
    VOTE = "command.vote"
    VOTE_SKIP = "command.vote_skip"
    REMOVE_TRACK = "command.remove_track"
    PLAY = "command.play"
    PAUSE = "command.pause"
    SEEK = "command.seek"
    SET_ADD_MODE = "command.set_add_mode"
    SET_SKIP_THRESHOLD = "command.set_skip_threshold"
    REMOVE_PARTICIPANT = "command.remove_participant"
    REGENERATE_INVITE = "command.regenerate_invite"
    END_ROOM = "command.end_room"
    CLOCK_PING = "clock.ping"


class ServerMessageType(StrEnum):
    SNAPSHOT = "snapshot"
    DELTA_QUEUE = "delta.queue"
    DELTA_PLAYBACK = "delta.playback"
    DELTA_VOTES = "delta.votes"
    DELTA_PRESENCE = "delta.presence"
    DELTA_ROLES = "delta.roles"
    EVENT_TRACK_CHANGED = "event.track_changed"
    EVENT_ROOM_ENDED = "event.room_ended"
    EVENT_SESSION_REVOKED = "event.session_revoked"
    COMMAND_ACK = "command.ack"
    COMMAND_ERROR = "command.error"
    CLOCK_PONG = "clock.pong"


class WsEnvelope(BaseModel):
    """Exact WebSocket JSON envelope."""

    model_config = ConfigDict(extra="forbid")

    v: Literal[1] = 1
    type: str
    command_id: UUID | None = None
    room_id: str = Field(min_length=1, max_length=64)
    room_version: int = Field(ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)


class AddTrackPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=32)
    provider_track_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=256)
    artist: str = Field(min_length=1, max_length=256)
    duration_ms: int = Field(gt=0, le=3_600_000)
    artwork_url: str | None = Field(default=None, max_length=1024)


class VotePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    track_id: str = Field(min_length=1, max_length=64)
    value: Literal[-1, 0, 1]


class VoteSkipPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    track_id: str = Field(min_length=1, max_length=64)


class RemoveTrackPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    track_id: str = Field(min_length=1, max_length=64)


class EmptyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SeekPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position_ms: int = Field(ge=0, le=3_600_000)


class SetAddModePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    add_mode: AddMode


class SetSkipThresholdPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skip_threshold: int = Field(ge=1, le=10)


class RemoveParticipantPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    participant_id: str = Field(min_length=1, max_length=64)


class ClockPingPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_send_ms: int = Field(ge=0)


class ClockPongPayload(BaseModel):
    client_send_ms: int
    server_recv_ms: int
    server_send_ms: int


class CommandAckPayload(BaseModel):
    command_id: str
    room_version: int
    result: dict[str, Any] = Field(default_factory=dict)


class CommandErrorPayload(BaseModel):
    command_id: str | None = None
    code: ErrorCode
    message: str
    retry_after_ms: int | None = None
    details: dict[str, Any] = Field(default_factory=dict)


COMMAND_PAYLOAD_MODELS: dict[str, type[BaseModel]] = {
    ClientMessageType.ADD_TRACK: AddTrackPayload,
    ClientMessageType.VOTE: VotePayload,
    ClientMessageType.VOTE_SKIP: VoteSkipPayload,
    ClientMessageType.REMOVE_TRACK: RemoveTrackPayload,
    ClientMessageType.PLAY: EmptyPayload,
    ClientMessageType.PAUSE: EmptyPayload,
    ClientMessageType.SEEK: SeekPayload,
    ClientMessageType.SET_ADD_MODE: SetAddModePayload,
    ClientMessageType.SET_SKIP_THRESHOLD: SetSkipThresholdPayload,
    ClientMessageType.REMOVE_PARTICIPANT: RemoveParticipantPayload,
    ClientMessageType.REGENERATE_INVITE: EmptyPayload,
    ClientMessageType.END_ROOM: EmptyPayload,
    ClientMessageType.CLOCK_PING: ClockPingPayload,
}


class ProtocolSchemaBundle(BaseModel):
    """Exportable root schema for /docs/protocol.schema.json."""

    envelope: WsEnvelope
    client_types: list[ClientMessageType]
    server_types: list[ServerMessageType]
    error_codes: list[ErrorCode]
    add_track: AddTrackPayload
    vote: VotePayload
    vote_skip: VoteSkipPayload
    remove_track: RemoveTrackPayload
    seek: SeekPayload
    set_add_mode: SetAddModePayload
    set_skip_threshold: SetSkipThresholdPayload
    remove_participant: RemoveParticipantPayload
    clock_ping: ClockPingPayload
    clock_pong: ClockPongPayload
    command_ack: CommandAckPayload
    command_error: CommandErrorPayload
