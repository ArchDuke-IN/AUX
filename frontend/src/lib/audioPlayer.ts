import type { PlaybackState, TrackItem } from '../types/protocol';
import { getStreamUrl } from './api';

export interface ClockSample {
  rttMs: number;
  offsetMs: number; // server_time - client_time
}

/**
 * FR-SYNC-03: 5 NTP-style ping samples, discard RTT > 2x minRTT, return median offset.
 */
export function computeMedianClockOffset(samples: ClockSample[]): number {
  const valid = samples.filter((s) => Number.isFinite(s.rttMs) && Number.isFinite(s.offsetMs));
  if (valid.length === 0) return 0;
  const minRtt = Math.min(...valid.map((s) => s.rttMs));
  const filtered = valid.filter((s) => s.rttMs <= Math.max(2 * minRtt, minRtt + 20));
  const pool = filtered.length > 0 ? filtered : valid;
  const sorted = [...pool].sort((a, b) => a.offsetMs - b.offsetMs);
  const mid = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) {
    return sorted[mid].offsetMs;
  }
  return (sorted[mid - 1].offsetMs + sorted[mid].offsetMs) / 2;
}

/**
 * FR-SYNC-02: Expected server playback position in ms at clientNowMs.
 */
export function computeExpectedPositionMs(
  playback: PlaybackState,
  clockOffsetMs: number,
  durationMs: number,
  clientNowMs: number = Date.now()
): number {
  if (playback.state !== 'playing') {
    return Math.max(0, Math.min(playback.position_at_anchor_ms, durationMs));
  }
  const serverNowMs = clientNowMs + clockOffsetMs;
  const elapsed = Math.max(0, serverNowMs - playback.anchor_server_time_ms);
  const pos = playback.position_at_anchor_ms + elapsed * playback.playback_rate;
  return Math.max(0, Math.min(pos, durationMs));
}

/**
 * Custom open-source HTML5 <audio> PlaybackAdapter (FR-SRC-01, FR-SYNC-04).
 * Supports sub-second seek and +/-2% playbackRate drift correction.
 */
export class HtmlAudioPlaybackAdapter {
  public readonly audio: HTMLAudioElement;
  private loadedTrackId: string | null = null;
  private isSyncing = false;
  public autoplayBlocked = false;

  constructor() {
    this.audio = new Audio();
    this.audio.preload = 'auto';
  }

  async syncToState(
    track: TrackItem | null,
    playback: PlaybackState,
    clockOffsetMs: number,
    onAutoplayBlocked: () => void,
    onAutoplayCleared?: () => void
  ): Promise<void> {
    if (this.isSyncing) return;
    this.isSyncing = true;
    try {
      if (!track || playback.track_id !== track.track_id || playback.state === 'ended') {
        this.audio.pause();
        if (this.autoplayBlocked) {
          this.autoplayBlocked = false;
          onAutoplayCleared?.();
        }
        if (this.loadedTrackId !== null) {
          this.audio.removeAttribute('src');
          this.audio.load();
          this.loadedTrackId = null;
        }
        return;
      }

      if (this.loadedTrackId !== track.track_id) {
        this.loadedTrackId = track.track_id;
        this.audio.src = getStreamUrl(track.source, track.provider_track_id);
        this.audio.load();
      }

      const expectedMs = computeExpectedPositionMs(playback, clockOffsetMs, track.duration_ms);
      const localMs = this.audio.currentTime * 1000;
      const diffMs = localMs - expectedMs;

      if (playback.state === 'playing') {
        if (this.audio.readyState >= 1 && !this.audio.seeking) {
          // FR-SYNC-04: Seek if |diff| > 150ms, otherwise nudge playbackRate +/-2%
          if (Math.abs(diffMs) > 150) {
            this.audio.currentTime = expectedMs / 1000;
            this.audio.playbackRate = playback.playback_rate;
          } else if (Math.abs(diffMs) > 35) {
            this.audio.playbackRate =
              playback.playback_rate * (diffMs > 0 ? 0.98 : 1.02);
          } else {
            this.audio.playbackRate = playback.playback_rate;
          }
        }

        if (this.audio.paused && !this.autoplayBlocked) {
          try {
            await this.audio.play();
            this.autoplayBlocked = false;
            onAutoplayCleared?.();
          } catch (err) {
            if (err instanceof DOMException && err.name === 'NotAllowedError') {
              this.autoplayBlocked = true;
              onAutoplayBlocked();
            }
          }
        }
      } else {
        this.audio.pause();
        if (this.autoplayBlocked) {
          this.autoplayBlocked = false;
          onAutoplayCleared?.();
        }
        this.audio.playbackRate = playback.playback_rate;
        if (this.audio.readyState >= 1 && !this.audio.seeking && Math.abs(diffMs) > 150) {
          this.audio.currentTime = expectedMs / 1000;
        }
      }
    } finally {
      this.isSyncing = false;
    }
  }

  async unlockAutoplay(
    track: TrackItem | null = null,
    playback: PlaybackState | null = null,
    clockOffsetMs: number = 0
  ): Promise<boolean> {
    try {
      if (track && playback && playback.state === 'playing' && this.audio.readyState >= 1) {
        const expectedMs = computeExpectedPositionMs(playback, clockOffsetMs, track.duration_ms);
        this.audio.currentTime = expectedMs / 1000;
      }
      await this.audio.play();
      this.autoplayBlocked = false;
      return true;
    } catch {
      return false;
    }
  }

  destroy(): void {
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
  }
}
