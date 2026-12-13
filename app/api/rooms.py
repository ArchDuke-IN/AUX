"""Room lifecycle and invite REST routes."""

import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.api.deps import (
    get_auth_service,
    get_current_user,
    get_rate_limiter,
    get_repo,
    get_room_manager,
    get_settings_dep,
)
from app.domain.models import RoomStatus
from app.infra.config import Settings
from app.infra.rate_limiter import RateLimiter
from app.persistence.models import UserModel
from app.persistence.repository import RoomRepository
from app.realtime.gateway import RoomManager
from app.realtime.room_actor import ActorCommand
from app.schemas.protocol import ClientMessageType
from app.schemas.rest import (
    CreateRoomRequest,
    CreateRoomResponse,
    EndRoomResponse,
    HostedRoomItem,
    JoinRoomRequest,
    JoinRoomResponse,
    RegenerateInviteResponse,
    RoomPreviewResponse,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/v1/rooms", tags=["rooms"])


@router.post("", response_model=CreateRoomResponse, status_code=status.HTTP_201_CREATED)
async def create_room(
    body: CreateRoomRequest,
    user: UserModel = Depends(get_current_user),
    repo: RoomRepository = Depends(get_repo),
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
    settings: Settings = Depends(get_settings_dep),
) -> CreateRoomResponse:
    """FR-ROOM-01, SEC-02, SEC-06, OPS-06: Create room (auth required, 10/user/day)."""
    allowed, retry_ms = await rate_limiter.check_room_creation_limit(user.id)
    if not allowed or await repo.count_user_rooms_last_24h(user.id) >= 10:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "RATE_LIMITED", "retry_after_ms": retry_ms or 3600_000},
        )

    room_id = f"rm_{secrets.token_urlsafe(8)}"
    host_participant_id = f"p_{secrets.token_urlsafe(8)}"
    raw_invite = secrets.token_urlsafe(16)  # SEC-03: 128-bit random token
    flags = await repo.evaluate_feature_flags_for_room(room_id)

    await repo.create_room(
        room_id=room_id,
        name=body.name.strip(),
        host_user_id=user.id,
        host_participant_id=host_participant_id,
        host_display_name=user.display_name,
        raw_invite_token=raw_invite,
        feature_flags_snapshot=flags,
    )

    ws_base = settings.base_url.replace("http://", "ws://").replace("https://", "wss://")
    return CreateRoomResponse(
        room_id=room_id,
        name=body.name.strip(),
        invite_token=raw_invite,
        participant_id=host_participant_id,
        ws_url=f"{ws_base}/v1/rooms/{room_id}/ws",
    )


@router.get("/hosted", response_model=list[HostedRoomItem])
async def list_hosted_rooms(
    user: UserModel = Depends(get_current_user),
    repo: RoomRepository = Depends(get_repo),
) -> list[HostedRoomItem]:
    rooms = await repo.list_hosted_rooms(user.id)
    return [
        HostedRoomItem(
            room_id=r.id,
            name=r.name,
            status=r.status,
            room_version=r.room_version,
            created_at=r.created_at.isoformat(),
        )
        for r in rooms
    ]


@router.get("/{invite_token}/preview", response_model=RoomPreviewResponse)
async def preview_room(
    invite_token: str,
    repo: RoomRepository = Depends(get_repo),
    room_manager: RoomManager = Depends(get_room_manager),
) -> RoomPreviewResponse:
    """Public room summary; returns 404 for invalid/revoked invite tokens."""
    room = await repo.get_room_by_invite_token(invite_token)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    actor = await room_manager.get_or_load_actor(room.id)
    p_count = (
        sum(1 for p in actor.state.participants.values() if p.is_connected) if actor else 0
    )
    return RoomPreviewResponse(
        room_id=room.id,
        name=room.name,
        status=room.status,
        participant_count=p_count,
        add_mode=room.add_mode,
        skip_threshold=room.skip_threshold,
    )


@router.post("/{invite_token}/join", response_model=JoinRoomResponse)
async def join_room(
    invite_token: str,
    body: JoinRoomRequest,
    request: Request,
    repo: RoomRepository = Depends(get_repo),
    auth_service: AuthService = Depends(get_auth_service),
    room_manager: RoomManager = Depends(get_room_manager),
    settings: Settings = Depends(get_settings_dep),
) -> JoinRoomResponse:
    """SEC-01: Issue room-scoped guest session token; 404 for invalid/revoked invite."""
    room = await repo.get_room_by_invite_token(invite_token)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    if room.status == RoomStatus.ENDED.value:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Room has ended")

    participant_id = f"p_{secrets.token_urlsafe(8)}"
    display_name = body.display_name.strip()
    if not display_name or len(display_name) > 24:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="display_name must be 1 to 24 characters",
        )

    await repo.add_guest_member(
        room_id=room.id,
        participant_id=participant_id,
        display_name=display_name,
    )

    # Refresh actor state if already loaded in memory
    actor = await room_manager.get_or_load_actor(room.id)
    if actor and participant_id not in actor.state.participants:
        import time

        from app.domain.models import ParticipantState, Role

        actor.state.participants[participant_id] = ParticipantState(
            participant_id=participant_id,
            display_name=display_name,
            role=Role.GUEST,
            joined_at_ms=int(time.time() * 1000),
            is_approved=False,
            is_connected=False,
        )

    session_token, session_id, exp = auth_service.issue_guest_token(
        room_id=room.id,
        participant_id=participant_id,
    )
    await repo.record_session(
        session_id=session_id,
        user_id=None,
        room_id=room.id,
        participant_id=participant_id,
        session_type="guest",
        expires_at=exp,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )

    ws_base = settings.base_url.replace("http://", "ws://").replace("https://", "wss://")
    return JoinRoomResponse(
        room_id=room.id,
        participant_id=participant_id,
        display_name=display_name,
        role="guest",
        session_token=session_token,
        ws_url=f"{ws_base}/v1/rooms/{room.id}/ws?token={session_token}",
    )


@router.post("/{room_id}/invite/regenerate", response_model=RegenerateInviteResponse)
async def regenerate_invite(
    room_id: str,
    user: UserModel = Depends(get_current_user),
    repo: RoomRepository = Depends(get_repo),
) -> RegenerateInviteResponse:
    """SEC-03: Host regenerates 128-bit invite token, invalidating old hash immediately."""
    room = await repo.get_room(room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
    if room.host_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Host permission required")

    new_token = secrets.token_urlsafe(16)
    await repo.regenerate_invite_token(room_id, new_token)
    return RegenerateInviteResponse(room_id=room_id, invite_token=new_token)


@router.post("/{room_id}/end", response_model=EndRoomResponse)
async def end_room(
    room_id: str,
    user: UserModel = Depends(get_current_user),
    repo: RoomRepository = Depends(get_repo),
    room_manager: RoomManager = Depends(get_room_manager),
) -> EndRoomResponse:
    """FR-ROOM-04: Host ends room and notifies all connected participants."""
    room = await repo.get_room(room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
    if room.host_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Host permission required")

    actor = await room_manager.get_or_load_actor(room_id)
    if actor is not None:
        host_pid = next(
            (p.participant_id for p in actor.state.participants.values() if p.user_id == user.id),
            None,
        )
        if host_pid:
            await actor.submit(
                ActorCommand(
                    command_type=ClientMessageType.END_ROOM.value,
                    command_id=str(uuid.uuid4()),
                    participant_id=host_pid,
                    session_id="rest-host-end",
                    payload={},
                    client_room_version=actor.state.room_version,
                    ip_address=None,
                )
            )
    return EndRoomResponse(room_id=room_id, status="ended")


@router.delete("/{room_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_room(
    room_id: str,
    user: UserModel = Depends(get_current_user),
    repo: RoomRepository = Depends(get_repo),
    room_manager: RoomManager = Depends(get_room_manager),
) -> None:
    """PRIV-02: Host deletes room and its command log."""
    room = await repo.get_room(room_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
    if room.host_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Host permission required")

    actor = room_manager._actors.get(room_id)
    if actor:
        await actor.stop()
    await repo.delete_room(room_id)
