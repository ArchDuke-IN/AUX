"""Pydantic v2 schemas for REST endpoints."""

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class MagicLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    display_name: str | None = Field(default=None, min_length=1, max_length=24)


class MagicLinkResponse(BaseModel):
    message: str
    dev_callback_url: str | None = None


class UserMeResponse(BaseModel):
    user_id: str
    email: str
    display_name: str
    is_admin: bool


class CreateRoomRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)


class CreateRoomResponse(BaseModel):
    room_id: str
    name: str
    invite_token: str
    participant_id: str
    ws_url: str
    guest_token: str | None = None


class RoomPreviewResponse(BaseModel):
    room_id: str
    name: str
    status: str
    participant_count: int
    add_mode: str
    skip_threshold: int


class JoinRoomRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=1, max_length=24)


class JoinRoomResponse(BaseModel):
    room_id: str
    participant_id: str
    display_name: str
    role: str
    session_token: str
    ws_url: str


class RegenerateInviteResponse(BaseModel):
    room_id: str
    invite_token: str


class EndRoomResponse(BaseModel):
    room_id: str
    status: str


class HostedRoomItem(BaseModel):
    room_id: str
    name: str
    status: str
    room_version: int
    created_at: str


class TrackSearchItem(BaseModel):
    source: str
    provider_track_id: str
    title: str
    artist: str
    duration_ms: int
    artwork_url: str | None = None


class TrackSearchResponse(BaseModel):
    items: list[TrackSearchItem]
    cached: bool = False


class FeatureFlagUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    rollout_percentage: int = Field(ge=0, le=100)
    description: str = Field(default="", max_length=500)


class FeatureFlagResponse(BaseModel):
    key: str
    enabled: bool
    rollout_percentage: int
    description: str
