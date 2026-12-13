"""Provider SearchAdapter interface, StubSearchAdapter, and SpotifySearchAdapter (SCALE-06)."""

from abc import ABC, abstractmethod
import asyncio
from dataclasses import dataclass
import logging
import time

import httpx

logger = logging.getLogger(__name__)


class ProviderUnavailableError(Exception):
    """Raised when the upstream music provider fails or is rate-limited."""


@dataclass(frozen=True)
class SearchTrackResult:
    source: str
    provider_track_id: str
    title: str
    artist: str
    duration_ms: int
    artwork_url: str | None


class SearchAdapter(ABC):
    """Abstract interface for track catalog search."""

    @abstractmethod
    async def search_tracks(self, query: str, limit: int = 20) -> list[SearchTrackResult]: ...

    async def recommended_tracks(self, limit: int = 12) -> list[SearchTrackResult]:
        return await self.search_tracks("top hits", limit=limit)


class StubSearchAdapter(SearchAdapter):
    """Deterministic stub provider for tests and local development."""

    _CATALOG = [
        SearchTrackResult(
            source="stub",
            provider_track_id="stub-track-1",
            title="Midnight City",
            artist="M83",
            duration_ms=243_000,
            artwork_url=None,
        ),
        SearchTrackResult(
            source="stub",
            provider_track_id="stub-track-2",
            title="Resonance",
            artist="HOME",
            duration_ms=212_000,
            artwork_url=None,
        ),
        SearchTrackResult(
            source="stub",
            provider_track_id="stub-track-3",
            title="Nightcall",
            artist="Kavinsky",
            duration_ms=258_000,
            artwork_url=None,
        ),
        SearchTrackResult(
            source="stub",
            provider_track_id="stub-track-4",
            title="Instant Crush",
            artist="Daft Punk",
            duration_ms=337_000,
            artwork_url=None,
        ),
    ]

    async def search_tracks(self, query: str, limit: int = 20) -> list[SearchTrackResult]:
        q = query.strip().lower()
        if not q:
            return []
        matches = [
            item
            for item in self._CATALOG
            if q in item.title.lower() or q in item.artist.lower()
        ]
        if not matches:
            return [
                SearchTrackResult(
                    source="stub",
                    provider_track_id=f"stub-{abs(hash(q)) % 100000}",
                    title=query.strip().title(),
                    artist="Stub Artist",
                    duration_ms=210_000,
                    artwork_url=None,
                )
            ]
        return matches[:limit]

    async def recommended_tracks(self, limit: int = 12) -> list[SearchTrackResult]:
        return self._CATALOG[:limit]


class SpotifySearchAdapter(SearchAdapter):
    """Spotify Web API search adapter with token caching and 429 backoff (SCALE-06)."""

    def __init__(self, client_id: str, client_secret: str, market: str = "US") -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.market = market
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0
        self._backoff_until: float = 0.0

    async def _get_token(self, client: httpx.AsyncClient) -> str:
        now = time.monotonic()
        if self._access_token and now < self._token_expires_at - 30:
            return self._access_token
        if not self.client_id or not self.client_secret:
            raise ProviderUnavailableError("Spotify credentials not configured")

        resp = await client.post(
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "client_credentials"},
            auth=(self.client_id, self.client_secret),
            timeout=5.0,
        )
        if resp.status_code != 200:
            raise ProviderUnavailableError(f"Spotify token error: {resp.status_code}")
        data = resp.json()
        self._access_token = data["access_token"]
        self._token_expires_at = now + float(data.get("expires_in", 3600))
        return self._access_token

    async def search_tracks(self, query: str, limit: int = 20) -> list[SearchTrackResult]:
        now = time.monotonic()
        if now < self._backoff_until:
            raise ProviderUnavailableError("Spotify rate-limit backoff active")

        async with httpx.AsyncClient() as client:
            token = await self._get_token(client)
            for attempt in range(2):
                resp = await client.get(
                    "https://api.spotify.com/v1/search",
                    params={
                        "q": query,
                        "type": "track",
                        "limit": min(limit, 50),
                        "market": self.market,
                    },
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=5.0,
                )
                if resp.status_code == 429:
                    retry_after = float(resp.headers.get("Retry-After", "2"))
                    self._backoff_until = time.monotonic() + retry_after
                    if attempt == 0 and retry_after <= 2.0:
                        await asyncio.sleep(retry_after)
                        continue
                    raise ProviderUnavailableError("Spotify rate limited")
                if resp.status_code >= 500:
                    raise ProviderUnavailableError(f"Spotify upstream error {resp.status_code}")
                if resp.status_code != 200:
                    raise ProviderUnavailableError(f"Spotify error {resp.status_code}")

                items = resp.json().get("tracks", {}).get("items", [])
                results: list[SearchTrackResult] = []
                for t in items:
                    artists = ", ".join(a.get("name", "") for a in t.get("artists", []))
                    images = t.get("album", {}).get("images", [])
                    artwork = images[0].get("url") if images else None
                    results.append(
                        SearchTrackResult(
                            source="spotify",
                            provider_track_id=t["id"],
                            title=t["name"],
                            artist=artists or "Unknown Artist",
                            duration_ms=int(t.get("duration_ms", 0)),
                            artwork_url=artwork,
                        )
                    )
                return results
        raise ProviderUnavailableError("Spotify search failed")


class AudiusSearchAdapter(SearchAdapter):
    """Open-source Audius discovery API search adapter (no API key required)."""

    _DISCOVERY_FALLBACK = "https://discoveryprovider.audius.co"

    def __init__(self, app_name: str = "AUX-ListenTogether") -> None:
        self.app_name = app_name
        self._host: str | None = None
        self._host_expires_at: float = 0.0

    async def _get_host(self, client: httpx.AsyncClient) -> str:
        now = time.monotonic()
        if self._host and now < self._host_expires_at:
            return self._host
        try:
            resp = await client.get("https://api.audius.co", timeout=4.0)
            if resp.status_code == 200:
                hosts = resp.json().get("data") or []
                if hosts:
                    self._host = str(hosts[0]).rstrip("/")
                    self._host_expires_at = now + 300.0
                    return self._host
        except httpx.HTTPError:
            pass
        return self._DISCOVERY_FALLBACK

    async def search_tracks(self, query: str, limit: int = 20) -> list[SearchTrackResult]:
        async with httpx.AsyncClient() as client:
            host = await self._get_host(client)
            try:
                resp = await client.get(
                    f"{host}/v1/tracks/search",
                    params={
                        "query": query,
                        "app_name": self.app_name,
                        "limit": min(limit, 30),
                    },
                    timeout=6.0,
                )
            except httpx.HTTPError as exc:
                raise ProviderUnavailableError(f"Audius network error: {exc}") from exc

            if resp.status_code == 429:
                raise ProviderUnavailableError("Audius rate limited")
            if resp.status_code >= 500 or resp.status_code != 200:
                raise ProviderUnavailableError(f"Audius error {resp.status_code}")

            items = resp.json().get("data") or []
            results: list[SearchTrackResult] = []
            for t in items:
                track_id = t.get("id")
                if not track_id or not t.get("is_streamable", True):
                    continue
                artwork_obj = t.get("artwork") or {}
                artwork = artwork_obj.get("480x480") or artwork_obj.get("150x150")
                artist = (t.get("user") or {}).get("name") or "Unknown Artist"
                duration_s = int(t.get("duration") or 0)
                if duration_s <= 0:
                    continue
                results.append(
                    SearchTrackResult(
                        source="audius",
                        provider_track_id=str(track_id),
                        title=str(t.get("title") or "Untitled"),
                        artist=str(artist),
                        duration_ms=duration_s * 1000,
                        artwork_url=artwork,
                    )
                )
            return results[:limit]

    async def resolve_stream_url(self, provider_track_id: str) -> str:
        async with httpx.AsyncClient() as client:
            host = await self._get_host(client)
            return f"{host}/v1/tracks/{provider_track_id}/stream?app_name={self.app_name}"


class YtDlpSearchAdapter(SearchAdapter):
    """Open-source yt-dlp search & audio stream resolver (no API key required)."""

    def __init__(self) -> None:
        self._stream_cache: dict[str, tuple[str, float]] = {}

    def _run_search(self, query: str, limit: int) -> list[SearchTrackResult]:
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
        entries = (info or {}).get("entries") or []
        results: list[SearchTrackResult] = []
        for e in entries:
            if not e or not e.get("id"):
                continue
            dur_s = int(e.get("duration") or 0)
            if dur_s <= 0:
                continue
            thumbs = e.get("thumbnails") or []
            artwork = thumbs[-1].get("url") if thumbs else e.get("thumbnail")
            results.append(
                SearchTrackResult(
                    source="ytdlp",
                    provider_track_id=str(e["id"]),
                    title=str(e.get("title") or "Untitled"),
                    artist=str(e.get("channel") or e.get("uploader") or "YouTube"),
                    duration_ms=dur_s * 1000,
                    artwork_url=artwork,
                )
            )
        return results[:limit]

    async def search_tracks(self, query: str, limit: int = 12) -> list[SearchTrackResult]:
        try:
            return await asyncio.to_thread(self._run_search, query, min(limit, 20))
        except Exception as exc:
            raise ProviderUnavailableError(f"yt-dlp search failed: {exc}") from exc

    async def recommended_tracks(self, limit: int = 12) -> list[SearchTrackResult]:
        return await self.search_tracks("popular music official audio", limit=limit)

    def _extract_stream(self, video_id: str) -> str:
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        url = (info or {}).get("url")
        if not url:
            raise ProviderUnavailableError(f"No audio stream found for {video_id}")
        return str(url)

    async def resolve_stream_url(self, provider_track_id: str) -> str:
        now = time.monotonic()
        cached = self._stream_cache.get(provider_track_id)
        if cached and now < cached[1]:
            return cached[0]
        try:
            url = await asyncio.to_thread(self._extract_stream, provider_track_id)
        except ProviderUnavailableError:
            raise
        except Exception as exc:
            raise ProviderUnavailableError(f"yt-dlp stream resolve failed: {exc}") from exc
        self._stream_cache[provider_track_id] = (url, now + 900.0)
        return url
