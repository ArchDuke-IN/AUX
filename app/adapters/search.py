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
