"""Internal admin-only endpoints: room inspector (OPS-05) and feature flags (OPS-06)."""

import time

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import get_repo, get_room_manager, require_admin
from app.domain.room_engine import RoomEngine
from app.persistence.repository import RoomRepository
from app.realtime.gateway import RoomManager
from app.schemas.rest import FeatureFlagResponse, FeatureFlagUpsertRequest

router = APIRouter(
    prefix="/internal",
    tags=["internal"],
    dependencies=[Depends(require_admin)],
)


@router.get("/rooms/{room_id}")
async def inspect_room(
    room_id: str,
    repo: RoomRepository = Depends(get_repo),
    room_manager: RoomManager = Depends(get_room_manager),
) -> dict:
    """OPS-05: Read-only internal room inspector."""
    actor = await room_manager.get_or_load_actor(room_id)
    if actor is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")

    room_model = await repo.get_room(room_id)
    snapshot = RoomEngine.build_snapshot(
        actor.state, int(time.time() * 1000), for_host=True
    )
    snapshot["feature_flags"] = room_model.feature_flags_snapshot if room_model else {}
    snapshot["actor_queue_depth"] = actor.inbox.qsize()
    return snapshot


@router.get("/feature-flags", response_model=list[FeatureFlagResponse])
async def list_feature_flags(
    repo: RoomRepository = Depends(get_repo),
) -> list[FeatureFlagResponse]:
    flags = await repo.list_feature_flags()
    return [
        FeatureFlagResponse(
            key=f.key,
            enabled=f.enabled,
            rollout_percentage=f.rollout_percentage,
            description=f.description,
        )
        for f in flags
    ]


@router.put("/feature-flags/{key}", response_model=FeatureFlagResponse)
async def upsert_feature_flag(
    key: str,
    body: FeatureFlagUpsertRequest,
    repo: RoomRepository = Depends(get_repo),
) -> FeatureFlagResponse:
    flag = await repo.upsert_feature_flag(
        key=key,
        enabled=body.enabled,
        rollout_percentage=body.rollout_percentage,
        description=body.description,
    )
    return FeatureFlagResponse(
        key=flag.key,
        enabled=flag.enabled,
        rollout_percentage=flag.rollout_percentage,
        description=flag.description,
    )
