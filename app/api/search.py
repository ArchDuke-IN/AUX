"""Track search proxy route with 60s Redis cache (SCALE-06)."""

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.adapters.search import ProviderUnavailableError, SearchAdapter
from app.api.deps import get_coord, get_search_adapter
from app.infra.redis_coord import RedisCoordinator
from app.schemas.rest import TrackSearchItem, TrackSearchResponse

router = APIRouter(prefix="/v1/search", tags=["search"])


@router.get("/tracks", response_model=TrackSearchResponse)
async def search_tracks(
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    coord: RedisCoordinator = Depends(get_coord),
    adapter: SearchAdapter = Depends(get_search_adapter),
) -> TrackSearchResponse:
    cache_key = f"{q.strip().lower()}:{limit}"
    cached = await coord.get_cached_search(cache_key)
    if cached is not None:
        return TrackSearchResponse(
            items=[TrackSearchItem(**item) for item in cached],
            cached=True,
        )

    try:
        results = await adapter.search_tracks(q, limit=limit)
    except ProviderUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "PROVIDER_UNAVAILABLE", "message": str(exc)},
        ) from exc

    items = [
        TrackSearchItem(
            source=r.source,
            provider_track_id=r.provider_track_id,
            title=r.title,
            artist=r.artist,
            duration_ms=r.duration_ms,
            artwork_url=r.artwork_url,
        )
        for r in results
    ]
    await coord.set_cached_search(
        cache_key, [item.model_dump(mode="json") for item in items], ttl_s=60
    )
    return TrackSearchResponse(items=items, cached=False)
