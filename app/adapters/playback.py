"""Abstract PlaybackAdapter interface and source registry (FR-SRC-01, FR-SRC-02)."""

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class AdapterCapabilities:
    source: str
    sub_second_seek: bool
    max_rate: float = 1.05
    min_rate: float = 0.95


class PlaybackAdapter(ABC):
    """Server-side metadata/capability contract for playback adapters (FR-SRC-01)."""

    @abstractmethod
    async def load(self, track_ref: str) -> None: ...

    @abstractmethod
    async def play(self) -> None: ...

    @abstractmethod
    async def pause(self) -> None: ...

    @abstractmethod
    async def seek(self, ms: int) -> None: ...

    @abstractmethod
    async def get_position_ms(self) -> int: ...

    @abstractmethod
    async def get_duration_ms(self) -> int: ...

    @abstractmethod
    async def set_rate(self, rate: float) -> None: ...

    @abstractmethod
    def capabilities(self) -> AdapterCapabilities: ...


class SpotifyMetadataAdapter(PlaybackAdapter):
    """Server-side Spotify adapter descriptor (client runs embedded player)."""

    def __init__(self) -> None:
        self._position_ms = 0
        self._duration_ms = 0
        self._rate = 1.0
        self._track_ref: str | None = None

    async def load(self, track_ref: str) -> None:
        self._track_ref = track_ref
        self._position_ms = 0

    async def play(self) -> None:
        pass

    async def pause(self) -> None:
        pass

    async def seek(self, ms: int) -> None:
        self._position_ms = max(0, ms)

    async def get_position_ms(self) -> int:
        return self._position_ms

    async def get_duration_ms(self) -> int:
        return self._duration_ms

    async def set_rate(self, rate: float) -> None:
        self._rate = rate

    def capabilities(self) -> AdapterCapabilities:
        # PRD §9.4: embedded third-party player seek accuracy ~500 ms
        return AdapterCapabilities(source="spotify", sub_second_seek=False)


class AudiusMetadataAdapter(PlaybackAdapter):
    """Open-source Audius HTML5 <audio> adapter descriptor (sub-second seek & rate nudge)."""

    def __init__(self) -> None:
        self._position_ms = 0
        self._duration_ms = 0
        self._rate = 1.0
        self._track_ref: str | None = None

    async def load(self, track_ref: str) -> None:
        self._track_ref = track_ref
        self._position_ms = 0

    async def play(self) -> None:
        pass

    async def pause(self) -> None:
        pass

    async def seek(self, ms: int) -> None:
        self._position_ms = max(0, ms)

    async def get_position_ms(self) -> int:
        return self._position_ms

    async def get_duration_ms(self) -> int:
        return self._duration_ms

    async def set_rate(self, rate: float) -> None:
        self._rate = rate

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(source="audius", sub_second_seek=True)


class PlaybackAdapterRegistry:
    """Registry mapping track source identifiers to PlaybackAdapter factories."""

    def __init__(self) -> None:
        self._factories: dict[str, type[PlaybackAdapter]] = {
            "ytdlp": AudiusMetadataAdapter,
            "audius": AudiusMetadataAdapter,
            "spotify": SpotifyMetadataAdapter,
            "stub": AudiusMetadataAdapter,
        }

    def register(self, source: str, adapter_cls: type[PlaybackAdapter]) -> None:
        self._factories[source] = adapter_cls

    def get(self, source: str) -> PlaybackAdapter:
        cls = self._factories.get(source)
        if cls is None:
            raise KeyError(f"Unsupported playback source: {source}")
        return cls()
