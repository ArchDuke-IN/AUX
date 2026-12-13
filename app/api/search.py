"""Track search proxy route with 60s Redis cache (SCALE-06) and open-source stream redirect."""

import hashlib
import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse

from app.adapters.search import (
    AudiusSearchAdapter,
    ProviderUnavailableError,
    SearchAdapter,
    YtDlpSearchAdapter,
)
from app.api.deps import get_coord, get_search_adapter
from app.infra.redis_coord import RedisCoordinator
from app.schemas.rest import TrackSearchItem, TrackSearchResponse

router = APIRouter(prefix="/v1", tags=["search"])
_TRACK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


@router.get("/search/tracks", response_model=TrackSearchResponse)
async def search_tracks(
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    coord: RedisCoordinator = Depends(get_coord),
    adapter: SearchAdapter = Depends(get_search_adapter),
) -> TrackSearchResponse:
    digest = hashlib.sha256(f"{type(adapter).__name__}:{q.strip().lower()}:{limit}".encode()).hexdigest()
    cache_key = f"q:{digest}"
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


@router.get("/search/recommended", response_model=TrackSearchResponse)
async def recommended_tracks(
    limit: int = Query(default=10, ge=1, le=20),
    coord: RedisCoordinator = Depends(get_coord),
    adapter: SearchAdapter = Depends(get_search_adapter),
) -> TrackSearchResponse:
    """Return recommended tracks before the user types a search query."""
    cache_key = f"rec:{type(adapter).__name__}:{limit}"
    cached = await coord.get_cached_search(cache_key)
    if cached is not None:
        return TrackSearchResponse(
            items=[TrackSearchItem(**item) for item in cached],
            cached=True,
        )

    try:
        results = await adapter.recommended_tracks(limit=limit)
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
        cache_key, [item.model_dump(mode="json") for item in items], ttl_s=120
    )
    return TrackSearchResponse(items=items, cached=False)


@router.get("/stream/{source}/{provider_track_id}")
async def stream_track(
    source: str,
    provider_track_id: str,
    request: Request,
    adapter: SearchAdapter = Depends(get_search_adapter),
) -> RedirectResponse:
    """Resolve open-source audio stream URL for HTML5 <audio> playback."""
    if not _TRACK_ID_RE.match(provider_track_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid track ID")

    if source == "ytdlp":
        if isinstance(adapter, YtDlpSearchAdapter):
            yt = adapter
        else:
            yt = getattr(request.app.state, "_ytdlp_fallback", None)
            if yt is None:
                yt = YtDlpSearchAdapter()
                request.app.state._ytdlp_fallback = yt
        try:
            url = await yt.resolve_stream_url(provider_track_id)
        except ProviderUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": "PROVIDER_UNAVAILABLE", "message": str(exc)},
            ) from exc
        return RedirectResponse(
            url=url,
            status_code=status.HTTP_302_FOUND,
            headers={"Cache-Control": "no-store"},
        )
    if source == "audius":
        if isinstance(adapter, AudiusSearchAdapter):
            audius = adapter
        else:
            audius = getattr(request.app.state, "_audius_fallback", None)
            if audius is None:
                audius = AudiusSearchAdapter()
                request.app.state._audius_fallback = audius
        url = await audius.resolve_stream_url(provider_track_id)
        return RedirectResponse(
            url=url,
            status_code=status.HTTP_302_FOUND,
            headers={"Cache-Control": "no-store"},
        )
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Stream not available for source: {source}",
    )
