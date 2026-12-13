"""Pure playback position math and auto-advance evaluation (FR-SYNC-01..07)."""

from app.domain.models import PlaybackSnapshot, RoomStatus

AUTO_ADVANCE_GRACE_MS = 1000  # FR-SYNC-07: 1s grace window


def compute_position_ms(
    playback: PlaybackSnapshot,
    server_now_ms: int,
    duration_ms: int | None = None,
) -> int:
    """Compute authoritative track position at server_now_ms (FR-SYNC-02)."""
    if playback.state != RoomStatus.PLAYING:
        pos = playback.position_at_anchor_ms
    else:
        elapsed = max(0, server_now_ms - playback.anchor_server_time_ms)
        pos = playback.position_at_anchor_ms + int(elapsed * playback.playback_rate)

    if pos < 0:
        pos = 0
    if duration_ms is not None and duration_ms >= 0 and pos > duration_ms:
        pos = duration_ms
    return pos


def is_track_finished(
    playback: PlaybackSnapshot,
    server_now_ms: int,
    duration_ms: int | None,
    grace_ms: int = AUTO_ADVANCE_GRACE_MS,
) -> bool:
    """Return True when a playing track has exceeded duration + grace (FR-SYNC-07)."""
    if playback.state != RoomStatus.PLAYING or playback.track_id is None:
        return False
    if duration_ms is None or duration_ms <= 0:
        return False
    elapsed = max(0, server_now_ms - playback.anchor_server_time_ms)
    raw_pos = playback.position_at_anchor_ms + int(elapsed * playback.playback_rate)
    return raw_pos >= duration_ms + grace_ms
