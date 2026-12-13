import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronDown,
  ChevronUp,
  Copy,
  Disc,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Settings,
  Share2,
  SkipForward,
  Square,
  Trash2,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { api, buildWsUrl, getStreamUrl } from '../lib/api';
import {
  type ClockSample,
  computeExpectedPositionMs,
  computeMedianClockOffset,
  HtmlAudioPlaybackAdapter,
} from '../lib/audioPlayer';
import type { AddMode, RoomSnapshot, TrackSearchItem, WsEnvelope } from '../types/protocol';
import { CassetteLogo } from './CassetteLogo';
import { CassetteTapeWindow, HardwareVuMeter } from './CassetteDeckVisuals';
import { ModalDialog } from './ModalDialog';

interface RoomViewProps {
  roomId: string;
  participantId: string;
  sessionToken: string | null; // null when host uses HttpOnly cookie
  initialInviteToken?: string | null;
  onLeave: () => void;
}

function formatMs(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  return `${m}:${s.toString().padStart(2, '0')}`;
}

function titleGradient(title: string): string {
  let h = 0;
  for (let i = 0; i < title.length; i++) h = (h * 31 + title.charCodeAt(i)) % 360;
  return `linear-gradient(135deg, hsl(${h}, 55%, 32%), hsl(${(h + 45) % 360}, 65%, 20%))`;
}

export function RoomView({
  roomId,
  participantId,
  sessionToken,
  initialInviteToken = null,
  onLeave,
}: RoomViewProps) {
  const [snapshot, setSnapshot] = useState<RoomSnapshot | null>(null);
  const [connStatus, setConnStatus] = useState<
    'connecting' | 'connected' | 'reconnecting' | 'rejected'
  >('connecting');
  const [clockOffsetMs, setClockOffsetMs] = useState(0);
  const [positionMs, setPositionMs] = useState(0);
  const [autoplayBlocked, setAutoplayBlocked] = useState(false);
  const [muted, setMuted] = useState(false);
  const [vinylMode, setVinylMode] = useState<boolean>(
    () => localStorage.getItem('aux_pref_vinyl') === 'true'
  );
  const [confirmEndRoom, setConfirmEndRoom] = useState(false);
  const [showHidden, setShowHidden] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState('');

  // Modals
  const [addOpen, setAddOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  // Search & Recommended state
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<TrackSearchItem[]>([]);
  const [hasSearched, setHasSearched] = useState(false);
  const [recommended, setRecommended] = useState<TrackSearchItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [loadingRecommended, setLoadingRecommended] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [previewTrackId, setPreviewTrackId] = useState<string | null>(null);
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);
  const hasFetchedRecommendedRef = useRef(false);
  const roomEndedRef = useRef(false);

  const [inviteToken, setInviteToken] = useState<string | null>(initialInviteToken);

  const wsRef = useRef<WebSocket | null>(null);
  const playerRef = useRef<HtmlAudioPlaybackAdapter | null>(null);
  const clockSamplesRef = useRef<ClockSample[]>([]);
  const versionRef = useRef(0);
  const reconnectAttemptRef = useRef(0);
  const toastTimerRef = useRef<number | null>(null);
  const onLeaveRef = useRef(onLeave);
  onLeaveRef.current = onLeave;

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(null), 3500);
  }, []);

  const sendCommand = useCallback(
    (type: string, payload: Record<string, unknown> = {}) => {
      const ws = wsRef.current;
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        showToast('Signal slipped. Reconnecting to the room...');
        return;
      }
      const env: WsEnvelope = {
        v: 1,
        type,
        command_id: crypto.randomUUID(),
        room_id: roomId,
        room_version: versionRef.current,
        payload,
      };
      ws.send(JSON.stringify(env));
    },
    [roomId, showToast]
  );

  // Initialize HTML5 <audio> adapter
  useEffect(() => {
    const adapter = new HtmlAudioPlaybackAdapter();
    playerRef.current = adapter;
    return () => {
      adapter.destroy();
      playerRef.current = null;
    };
  }, []);

  // WebSocket lifecycle with exponential backoff + full jitter capped at 30s (FR-RT-03)
  useEffect(() => {
    let cancelled = false;
    let reconnectTimer: number | null = null;

    const runClockSync = (ws: WebSocket) => {
      clockSamplesRef.current = [];
      for (let i = 0; i < 5; i++) {
        window.setTimeout(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(
              JSON.stringify({
                v: 1,
                type: 'clock.ping',
                command_id: crypto.randomUUID(),
                room_id: roomId,
                room_version: versionRef.current,
                payload: { client_send_ms: Date.now() },
              })
            );
          }
        }, i * 120);
      }
    };

    const connect = () => {
      if (cancelled) return;
      setConnStatus(reconnectAttemptRef.current > 0 ? 'reconnecting' : 'connecting');
      const ws = new WebSocket(buildWsUrl(roomId, sessionToken));
      wsRef.current = ws;

      ws.onopen = () => {
        reconnectAttemptRef.current = 0;
        setConnStatus('connected');
        runClockSync(ws);
      };

      ws.onmessage = (ev) => {
        const msg: WsEnvelope = JSON.parse(ev.data);
        if (typeof msg.room_version === 'number') {
          versionRef.current = Math.max(versionRef.current, msg.room_version);
        }

        if (msg.type === 'clock.pong') {
          const t3 = Date.now();
          const t0 = Number(msg.payload.client_send_ms);
          const t1 = Number(msg.payload.server_recv_ms);
          const t2 = Number(msg.payload.server_send_ms);
          const rttMs = Math.max(0, t3 - t0 - (t2 - t1));
          const offsetMs = (t1 - t0 + (t2 - t3)) / 2;
          clockSamplesRef.current.push({ rttMs, offsetMs });
          setClockOffsetMs(computeMedianClockOffset(clockSamplesRef.current));
          return;
        }

        if (msg.type === 'snapshot') {
          const snap = msg.payload as unknown as RoomSnapshot;
          setSnapshot(snap);
          return;
        }

        if (msg.type === 'delta.queue') {
          const p = msg.payload as { queued: RoomSnapshot['queued']; hidden: RoomSnapshot['hidden'] };
          setSnapshot((prev) => (prev ? { ...prev, queued: p.queued, hidden: p.hidden } : prev));
          return;
        }

        if (msg.type === 'delta.playback') {
          const pb = msg.payload as unknown as RoomSnapshot['playback'];
          setSnapshot((prev) => (prev ? { ...prev, status: pb.state, playback: pb } : prev));
          return;
        }

        if (msg.type === 'delta.votes') {
          const p = msg.payload as Record<string, unknown>;
          setSnapshot((prev) => {
            if (!prev) return prev;
            if (typeof p.skip_count === 'number') {
              return { ...prev, skip_count: p.skip_count };
            }
            const tid = p.track_id as string;
            const patch = (arr: RoomSnapshot['queued']) =>
              arr.map((t) =>
                t.track_id === tid
                  ? {
                      ...t,
                      upvotes: Number(p.upvotes),
                      downvotes: Number(p.downvotes),
                      net_score: Number(p.net_score),
                      status: String(p.status),
                    }
                  : t
              );
            return { ...prev, queued: patch(prev.queued), hidden: patch(prev.hidden) };
          });
          return;
        }

        if (msg.type === 'delta.presence') {
          const pres = msg.payload as unknown as RoomSnapshot['presence'];
          setSnapshot((prev) => (prev ? { ...prev, presence: pres } : prev));
          return;
        }

        if (msg.type === 'delta.roles') {
          const p = msg.payload as Record<string, unknown>;
          setSnapshot((prev) => {
            if (!prev) return prev;
            const next = { ...prev };
            if (p.add_mode) next.add_mode = p.add_mode as AddMode;
            if (typeof p.skip_threshold === 'number') next.skip_threshold = p.skip_threshold;
            return next;
          });
          return;
        }

        if (msg.type === 'event.track_changed') {
          const p = msg.payload as {
            track_id: string | null;
            track?: RoomSnapshot['current_track'];
            playback: RoomSnapshot['playback'];
          };
          setSnapshot((prev) =>
            prev
              ? {
                  ...prev,
                  current_track: p.track ?? null,
                  playback: p.playback,
                  status: p.playback.state,
                  skip_count: 0,
                }
              : prev
          );
          if (p.track) {
            setAnnouncement(`Now playing ${p.track.title} by ${p.track.artist}`);
          }
          return;
        }

        if (msg.type === 'event.room_ended') {
          roomEndedRef.current = true;
          setSnapshot((prev) =>
            prev
              ? {
                  ...prev,
                  status: 'ended',
                  current_track: null,
                  playback: { ...prev.playback, state: 'ended', track_id: null },
                }
              : prev
          );
          playerRef.current?.destroy();
          previewAudioRef.current?.pause();
          showToast('Room ended by host.');
          return;
        }

        if (msg.type === 'event.session_revoked') {
          const targetId = msg.payload.participant_id;
          if (targetId === participantId) {
            roomEndedRef.current = true;
            playerRef.current?.destroy();
            showToast('You were removed from the room.');
            onLeaveRef.current();
          }
          return;
        }

        if (msg.type === 'command.error') {
          const code = String(msg.payload.code || '');
          const message = String(msg.payload.message || 'Command rejected');
          showToast(`${code}: ${message}`);
        }
      };

      ws.onclose = (ev) => {
        if (cancelled || roomEndedRef.current) return;
        if (ev.code === 1008) {
          setConnStatus('rejected');
          return;
        }
        setConnStatus('reconnecting');
        const exp = Math.min(30_000, 500 * Math.pow(2, reconnectAttemptRef.current));
        const jitter = Math.random() * exp;
        reconnectAttemptRef.current += 1;
        reconnectTimer = window.setTimeout(connect, jitter);
      };
    };

    connect();
    return () => {
      cancelled = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      wsRef.current?.close();
    };
  }, [roomId, sessionToken, participantId, showToast]);

  // Sync audio player & UI progress timer
  useEffect(() => {
    if (!snapshot || !playerRef.current) return;
    playerRef.current.syncToState(
      snapshot.current_track,
      snapshot.playback,
      clockOffsetMs,
      () => setAutoplayBlocked(true)
    );
  }, [snapshot, clockOffsetMs]);

  useEffect(() => {
    const id = window.setInterval(() => {
      if (!snapshot?.current_track) {
        setPositionMs(0);
        return;
      }
      const expected = computeExpectedPositionMs(
        snapshot.playback,
        clockOffsetMs,
        snapshot.current_track.duration_ms
      );
      setPositionMs(expected);
      playerRef.current?.syncToState(
        snapshot.current_track,
        snapshot.playback,
        clockOffsetMs,
        () => setAutoplayBlocked(true)
      );
    }, 500);
    return () => window.clearInterval(id);
  }, [snapshot, clockOffsetMs]);

  const isHost = useMemo(() => {
    const me = snapshot?.presence.participants.find((p) => p.participant_id === participantId);
    return me?.role === 'host';
  }, [snapshot, participantId]);

  // Load recommended tracks when Add Track modal opens; stop preview on close
  useEffect(() => {
    if (!addOpen) {
      if (previewAudioRef.current) {
        previewAudioRef.current.pause();
        previewAudioRef.current.removeAttribute('src');
        previewAudioRef.current = null;
      }
      setPreviewTrackId(null);
      return;
    }
    if (!hasFetchedRecommendedRef.current) {
      hasFetchedRecommendedRef.current = true;
      setLoadingRecommended(true);
      api
        .recommendedTracks()
        .then((res) => setRecommended(res.items))
        .catch((err) =>
          setSearchError(err instanceof Error ? err.message : 'Failed to load recommendations')
        )
        .finally(() => setLoadingRecommended(false));
    }
  }, [addOpen]);

  useEffect(() => {
    return () => {
      previewAudioRef.current?.pause();
    };
  }, []);

  const togglePreview = (item: TrackSearchItem) => {
    const key = `${item.source}:${item.provider_track_id}`;
    if (previewTrackId === key) {
      previewAudioRef.current?.pause();
      setPreviewTrackId(null);
      return;
    }
    if (!previewAudioRef.current) {
      previewAudioRef.current = new Audio();
    }
    const audio = previewAudioRef.current;
    audio.src = getStreamUrl(item.source, item.provider_track_id);
    audio.volume = 0.7;
    audio
      .play()
      .then(() => setPreviewTrackId(key))
      .catch(() => {
        setPreviewTrackId(null);
        showToast('Could not preview this track.');
      });
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) {
      setHasSearched(false);
      setSearchResults([]);
      return;
    }
    setSearching(true);
    setHasSearched(true);
    setSearchError(null);
    try {
      const res = await api.searchTracks(searchQuery.trim());
      setSearchResults(res.items);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : 'Search unavailable');
    } finally {
      setSearching(false);
    }
  };

  const handleAddTrack = (item: TrackSearchItem) => {
    sendCommand('command.add_track', {
      source: item.source,
      provider_track_id: item.provider_track_id,
      title: item.title,
      artist: item.artist,
      duration_ms: item.duration_ms,
      artwork_url: item.artwork_url,
    });
    showToast(`Queued "${item.title}"`);
  };

  const handleUnlockAudio = async () => {
    if (
      await playerRef.current?.unlockAutoplay(
        snapshot?.current_track ?? null,
        snapshot?.playback ?? null,
        clockOffsetMs
      )
    ) {
      setAutoplayBlocked(false);
      showToast("You're in sync with the room.");
    }
  };

  const inviteUrl = inviteToken ? `${window.location.origin}/?invite=${inviteToken}` : '';

  if (connStatus === 'rejected') {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-6 p-6 text-center">
        <CassetteLogo />
        <div
          data-surface="cream"
          className="max-w-md border-[3px] border-text-ink bg-bg-cream text-text-ink rounded-lg p-6 shadow-[5px_5px_0px_#E5532D]"
        >
          <h1 className="font-display text-2xl uppercase mb-2">Session Unavailable</h1>
          <p className="text-sm mb-6">Your room session expired or was revoked.</p>
          <button
            type="button"
            onClick={onLeave}
            className="px-5 py-2.5 rounded-full bg-accent-now text-on-primary font-mono text-xs font-bold border-2 border-text-ink shadow-[2px_2px_0px_#191815]"
          >
            BACK TO HOME
          </button>
        </div>
      </div>
    );
  }

  if (!snapshot) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-4 p-6">
        <CassetteLogo />
        <p className="font-mono text-sm text-text-secondary">TUNING INTO ROOM...</p>
      </div>
    );
  }

  if (snapshot.status === 'ended') {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-6 p-6 text-center">
        <CassetteLogo />
        <div className="max-w-md border-2 border-text-primary bg-bg-raised p-6 shadow-[4px_4px_0px_#E5532D]">
          <h1 className="font-display text-2xl uppercase mb-2">Tape Ejected</h1>
          <p className="text-text-secondary mb-6">This listening room has ended.</p>
          <button
            type="button"
            onClick={onLeave}
            className="px-5 py-2.5 bg-bg-cream text-text-ink font-mono font-bold border-2 border-text-ink shadow-[3px_3px_0px_#E5532D]"
          >
            BACK TO HOME
          </button>
        </div>
      </div>
    );
  }

  const current = snapshot.current_track;
  const progressPct =
    current && current.duration_ms > 0 ? Math.min(100, (positionMs / current.duration_ms) * 100) : 0;
  const totalQueuedMs = snapshot.queued.reduce((acc, t) => acc + t.duration_ms, 0);

  return (
    <div className="min-h-screen flex flex-col max-w-6xl mx-auto px-6 py-6 pb-24 lg:pb-6 gap-6">
      <div className="sr-only" aria-live="polite">
        {announcement}
      </div>

      {/* Symmetrical Pixel-Pill Header matching Stitch */}
      <header className="flex flex-wrap items-center justify-between gap-4 border-b-2 border-line-subtle pb-4">
        <div className="flex items-center gap-2">
          <span className="px-4 py-1.5 rounded-full bg-bg-cream text-text-ink border-2 border-text-ink shadow-[2px_2px_0px_#38342C] font-mono text-xs font-bold uppercase">
            {snapshot.name}
          </span>
          <span className="hidden sm:inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-bg-raised text-text-primary border-2 border-line-subtle font-mono text-xs font-bold">
            <span
              className={`w-2 h-2 rounded-full ${
                connStatus === 'connected' ? 'bg-state-success' : 'bg-state-warning'
              }`}
            />
            {connStatus === 'connected'
              ? `${snapshot.presence.total_connected} IN SYNC`
              : 'RECONNECTING...'}
          </span>
        </div>

        <button type="button" onClick={onLeave} aria-label="AUX Home">
          <CassetteLogo />
        </button>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setShareOpen(true)}
            className="px-4 py-1.5 rounded-full bg-bg-raised text-text-primary border-2 border-line-subtle font-mono text-xs font-bold uppercase inline-flex items-center gap-2 hover:border-text-primary"
          >
            <Share2 className="w-3.5 h-3.5" />
            <span>Share</span>
          </button>
          {isHost && (
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              aria-label="Room settings and options"
              className="w-9 h-9 rounded-full bg-bg-raised text-text-primary border-2 border-line-subtle flex items-center justify-center hover:border-accent-now"
            >
              <Settings className="w-4 h-4" />
            </button>
          )}
        </div>
      </header>

      {/* Autoplay Gate Banner */}
      {autoplayBlocked && (
        <div className="flex items-center justify-between gap-4 p-4 rounded-md bg-accent-hot text-on-primary border-2 border-text-primary shadow-[3px_3px_0px_#E9D2AF]">
          <div className="flex items-center gap-3 font-mono text-sm font-bold">
            <Volume2 className="w-5 h-5" />
            <span>BROWSER PAUSED AUTOPLAY — TAP TO UNLOCK ROOM AUDIO</span>
          </div>
          <button
            type="button"
            onClick={handleUnlockAudio}
            className="px-4 py-2 rounded-full bg-bg-cream text-text-ink font-mono text-xs font-bold border-2 border-text-ink shadow-[2px_2px_0px_#191815]"
          >
            TAP TO LISTEN
          </button>
        </div>
      )}

      {/* Two-Column Core Room Layout matching Stitch */}
      <main className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-start flex-1">
        {/* Left Column: Portable Cassette Console (Cream Housing + Dark LCD Screen) */}
        <section className="lg:col-span-5 flex flex-col gap-4">
          <div
            data-surface="cream"
            className="bg-bg-cream text-text-ink border-[3px] border-text-ink rounded-lg p-6 space-y-4 shadow-[6px_6px_0px_#38342C]"
          >
            <div className="flex items-center justify-between border-b-2 border-text-ink pb-1">
              <span className="font-mono text-xs font-bold uppercase">
                {snapshot.status === 'playing'
                  ? 'NOW PLAYING · SIDE A'
                  : snapshot.status === 'paused'
                    ? 'PAUSED · SIDE A'
                    : 'DECK IDLE · SIDE A'}
              </span>
              <div className="flex items-center gap-2">
                {current && (
                  <span className="font-mono text-xs uppercase">
                    QUEUED BY {current.added_by_name}
                  </span>
                )}
                <button
                  type="button"
                  aria-pressed={vinylMode}
                  onClick={() => setVinylMode((v) => !v)}
                  title="Toggle Vinyl Mode"
                  className={`px-2 py-0.5 font-mono text-[10px] font-bold border border-text-ink ${
                    vinylMode ? 'bg-accent-now text-on-primary' : 'bg-transparent text-text-ink'
                  } inline-flex items-center gap-1`}
                >
                  <Disc className="w-3 h-3" /> VINYL
                </button>
              </div>
            </div>

            {/* Inset Dark LCD Screen */}
            <div
              key={current?.track_id ?? 'empty'}
              className={`aux-track-enter bg-bg-base border-2 border-text-ink p-4 space-y-3 transition-shadow duration-300 ${
                snapshot.status === 'playing'
                  ? 'shadow-[inset_0_0_24px_rgba(232,162,74,0.14)]'
                  : ''
              }`}
            >
              <div className="aspect-square w-full border border-line-subtle overflow-hidden flex items-center justify-center relative">
                {current ? (
                  current.artwork_url ? (
                    <img
                      src={current.artwork_url}
                      alt={`${current.title} cover`}
                      className={`w-full h-full object-cover transition-all duration-300 ${
                        vinylMode ? 'rounded-full scale-90 border-4 border-text-ink' : ''
                      } ${vinylMode && snapshot.status === 'playing' ? 'animate-spin' : ''}`}
                      style={vinylMode ? { animationDuration: '6s' } : undefined}
                    />
                  ) : (
                    <div
                      className="w-full h-full flex items-center justify-center p-6 text-center"
                      style={{ background: titleGradient(current.title) }}
                    >
                      <span className="font-display text-2xl text-text-primary">{current.title}</span>
                    </div>
                  )
                ) : (
                  <div className="hatch-bg w-full h-full flex flex-col items-center justify-center p-6 text-center gap-3">
                    <p className="font-mono text-xs text-text-secondary">
                      NOTHING QUEUED YET. ADD THE FIRST TRACK.
                    </p>
                    <button
                      type="button"
                      onClick={() => setAddOpen(true)}
                      className="px-4 py-2 rounded-full bg-accent-now text-on-primary font-mono text-xs font-bold border-2 border-text-primary"
                    >
                      + ADD TRACK
                    </button>
                  </div>
                )}
              </div>

              {current && (
                <>
                  <div className="space-y-0.5">
                    <h1 className="font-title text-[20px] leading-[26px] font-bold text-text-primary truncate">
                      {current.title}
                    </h1>
                    <p className="font-body text-sm text-text-secondary truncate">{current.artist}</p>
                  </div>

                  {/* Animated Dual-Reel Cassette Window & LED VU Meter */}
                  <CassetteTapeWindow
                    isPlaying={snapshot.status === 'playing'}
                    progressPct={progressPct}
                  />
                  <HardwareVuMeter isPlaying={snapshot.status === 'playing'} />

                  <div className="space-y-1.5">
                    <input
                      type="range"
                      aria-label="Seek track position"
                      min={0}
                      max={Math.max(1, current.duration_ms)}
                      value={Math.min(positionMs, current.duration_ms)}
                      disabled={!isHost}
                      onChange={(e) => {
                        if (!isHost) return;
                        sendCommand('command.seek', { position_ms: Number(e.target.value) });
                      }}
                      className="w-full h-3 accent-accent-now cursor-pointer disabled:cursor-default"
                    />
                    <div className="flex items-center justify-between font-mono text-xs tabular-nums text-text-secondary">
                      <span className="text-accent-now">{formatMs(positionMs)}</span>
                      <span className="text-[10px] tracking-wider uppercase">
                        OFFSET {Math.round(clockOffsetMs)}MS · {snapshot.playback.playback_rate.toFixed(2)}X
                      </span>
                      <span>{formatMs(current.duration_ms)}</span>
                    </div>
                  </div>
                </>
              )}
            </div>

            {/* Physical Console Buttons Row */}
            <div className="flex items-center justify-between pt-1">
              <div className="flex items-center gap-2">
                {isHost && current && (
                  <button
                    type="button"
                    aria-label={snapshot.status === 'playing' ? 'Pause playback' : 'Play playback'}
                    onClick={() =>
                      sendCommand(snapshot.status === 'playing' ? 'command.pause' : 'command.play')
                    }
                    className="aux-press w-11 h-11 rounded-full bg-accent-now text-on-primary border-2 border-text-ink flex items-center justify-center shadow-[2px_2px_0px_#191815] hover:opacity-90"
                  >
                    {snapshot.status === 'playing' ? (
                      <Pause className="w-4 h-4 fill-current" />
                    ) : (
                      <Play className="w-4 h-4 fill-current" />
                    )}
                  </button>
                )}

                <button
                  type="button"
                  aria-label={muted ? 'Unmute audio' : 'Mute audio'}
                  title={muted ? 'Unmute audio' : 'Mute audio'}
                  onClick={() => {
                    const next = !muted;
                    setMuted(next);
                    if (playerRef.current) {
                      playerRef.current.audio.muted = next;
                    }
                  }}
                  className={`aux-press w-11 h-11 rounded-full border-2 border-text-ink flex items-center justify-center shadow-[2px_2px_0px_#191815] ${
                    muted
                      ? 'bg-accent-hot text-on-primary'
                      : 'bg-bg-raised text-text-primary hover:bg-bg-hover'
                  }`}
                >
                  {muted ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}
                </button>

                <button
                  type="button"
                  aria-label="Resync audio"
                  title="Resync audio"
                  onClick={() => {
                    if (playerRef.current && current) {
                      playerRef.current.syncToState(
                        current,
                        snapshot.playback,
                        clockOffsetMs,
                        () => setAutoplayBlocked(true)
                      );
                      showToast("You're in sync with the room.");
                    }
                  }}
                  className="aux-press w-11 h-11 rounded-full bg-bg-raised text-text-primary border-2 border-text-ink flex items-center justify-center shadow-[2px_2px_0px_#191815] hover:bg-bg-hover"
                >
                  <RefreshCw className="w-4 h-4" />
                </button>
              </div>

              {current && (
                <button
                  type="button"
                  onClick={() =>
                    sendCommand('command.vote_skip', { track_id: current.track_id })
                  }
                  className="aux-press px-4 py-2 rounded-full bg-accent-hot text-on-primary border-2 border-text-ink font-mono text-xs font-bold uppercase shadow-[2px_2px_0px_#191815] hover:opacity-90 inline-flex items-center gap-1.5"
                >
                  <SkipForward className="w-3.5 h-3.5" />
                  <span>
                    Vote Skip · {snapshot.skip_count}/{snapshot.skip_threshold}
                  </span>
                </button>
              )}
            </div>
          </div>

          {/* Listeners Strip */}
          <div className="rounded-md border-2 border-line-subtle bg-bg-raised p-4">
            <div className="flex items-center justify-between mb-2">
              <span className="font-mono text-xs font-bold uppercase text-text-secondary">
                LISTENERS ({snapshot.presence.total_connected})
              </span>
              <span className="font-mono text-[11px] text-text-secondary">
                ADD: {snapshot.add_mode.toUpperCase()}
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {snapshot.presence.participants.map((p) => (
                <span
                  key={p.participant_id}
                  className={`px-2.5 py-1 rounded-full font-mono text-xs border ${
                    p.role === 'host'
                      ? 'border-accent-now text-accent-now bg-bg-base'
                      : 'border-line-subtle text-text-primary bg-bg-base'
                  }`}
                >
                  {p.display_name}
                  {p.role === 'host' ? ' ★' : ''}
                </span>
              ))}
              {snapshot.presence.overflow_count > 0 && (
                <span className="px-2.5 py-1 rounded-full font-mono text-xs border border-line-subtle text-text-secondary">
                  +{snapshot.presence.overflow_count} MORE
                </span>
              )}
            </div>
          </div>
        </section>

        {/* Right Column: Up Next Queue matching Stitch */}
        <section className="lg:col-span-7 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-2">
              <h2 className="font-display text-[26px] leading-[30px] text-text-primary">Up Next</h2>
              <span className="px-3 py-0.5 rounded-full bg-bg-raised border border-line-subtle font-mono text-xs font-bold text-text-secondary">
                {snapshot.queued.length} {snapshot.queued.length === 1 ? 'TRACK' : 'TRACKS'}
              </span>
            </div>

            <button
              type="button"
              onClick={() => setAddOpen(true)}
              className="px-5 py-2.5 rounded-full bg-accent-now text-on-primary border-2 border-text-primary font-mono text-xs font-bold uppercase tracking-wider shadow-[2px_2px_0px_#E9D2AF] hover:bg-bg-cream hover:text-text-ink inline-flex items-center gap-2"
            >
              <Plus className="w-4 h-4" />
              <span>Add track</span>
            </button>
          </div>

          {snapshot.queued.length === 0 ? (
            <div className="rounded-md border-2 border-line-subtle bg-bg-raised py-12 text-center font-mono text-sm text-text-secondary">
              Nothing queued yet. Click <span className="text-accent-now">Add track</span> to browse
              recommendations.
            </div>
          ) : (
            <ul className="space-y-2">
              {snapshot.queued.map((t, idx) => {
                const isHot = idx === 0 && t.net_score > 1;
                return (
                  <li
                    key={t.track_id}
                    className={`rounded-md bg-bg-raised p-4 flex items-center justify-between gap-4 hover:bg-bg-hover ${
                      isHot
                        ? 'border-2 border-accent-hot shadow-[3px_3px_0px_#38342C]'
                        : 'border-2 border-line-subtle'
                    }`}
                  >
                    <div className="flex items-center gap-4 min-w-0">
                      {t.artwork_url ? (
                        <img
                          src={t.artwork_url}
                          alt={`${t.title} cover`}
                          className={`w-14 h-14 object-cover shrink-0 ${
                            isHot
                              ? 'border-2 border-text-primary'
                              : 'border border-line-subtle'
                          }`}
                        />
                      ) : (
                        <div
                          className="w-14 h-14 border border-line-subtle shrink-0"
                          style={{ background: titleGradient(t.title) }}
                        />
                      )}
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <h3 className="font-title text-base font-semibold text-text-primary truncate">
                            {t.title}
                          </h3>
                          {isHot && (
                            <span className="px-2 py-0.5 rounded-full bg-accent-hot text-on-primary font-mono text-[11px] font-bold uppercase shrink-0">
                              HOT
                            </span>
                          )}
                        </div>
                        <p className="font-body text-sm text-text-secondary truncate">{t.artist}</p>
                        <span className="font-mono text-xs text-text-secondary">
                          Added by {t.added_by_name} · {formatMs(t.duration_ms)}
                        </span>
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        aria-label={`Upvote ${t.title}`}
                        onClick={() =>
                          sendCommand('command.vote', { track_id: t.track_id, value: 1 })
                        }
                        className={`px-3.5 py-2 rounded-full border-2 font-mono text-xs font-bold inline-flex items-center gap-1.5 ${
                          isHot
                            ? 'bg-accent-hot text-on-primary border-text-primary'
                            : 'bg-bg-base text-text-primary border-line-subtle hover:border-accent-now'
                        }`}
                      >
                        <ChevronUp className="w-3.5 h-3.5" />
                        <span className="tabular-nums">{t.net_score}</span>
                      </button>
                      <button
                        type="button"
                        aria-label={`Downvote ${t.title}`}
                        onClick={() =>
                          sendCommand('command.vote', { track_id: t.track_id, value: -1 })
                        }
                        className="w-9 h-9 rounded-full bg-bg-base border-2 border-line-subtle hover:border-accent-hot text-text-secondary hover:text-accent-hot inline-flex items-center justify-center"
                      >
                        <ChevronDown className="w-3.5 h-3.5" />
                      </button>
                      {(isHost || t.added_by_id === participantId) && (
                        <button
                          type="button"
                          aria-label={`Remove ${t.title}`}
                          onClick={() =>
                            sendCommand('command.remove_track', { track_id: t.track_id })
                          }
                          className="w-9 h-9 rounded-full bg-bg-base border-2 border-line-subtle hover:border-accent-hot text-text-secondary hover:text-accent-hot inline-flex items-center justify-center"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}

          <div className="pt-2 border-t border-line-subtle flex flex-wrap items-center justify-between gap-2">
            <div>
              {snapshot.hidden.length > 0 && (
                <button
                  type="button"
                  onClick={() => setShowHidden((h) => !h)}
                  className="font-mono text-xs text-text-secondary hover:text-text-primary"
                >
                  Hidden ({snapshot.hidden.length}) {showHidden ? '▴' : '▾'}
                </button>
              )}
            </div>
            <span className="font-mono text-xs text-text-secondary">
              {formatMs(totalQueuedMs)} total queued
            </span>
          </div>

          {showHidden && snapshot.hidden.length > 0 && (
            <ul className="flex flex-col gap-1.5 opacity-80">
              {snapshot.hidden.map((t) => (
                <li
                  key={t.track_id}
                  className="flex items-center justify-between p-2.5 rounded-md bg-bg-raised border border-line-subtle text-xs"
                >
                  <span className="truncate">
                    {t.title} — {t.artist} ({t.net_score})
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      sendCommand('command.vote', { track_id: t.track_id, value: 1 })
                    }
                    className="px-2.5 py-1 rounded-full border border-line-subtle font-mono hover:border-accent-now"
                  >
                    RESTORE (+1)
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </main>

      {/* Toast (Sonner-inspired floating pill) */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="aux-toast-enter fixed bottom-6 left-1/2 z-50 px-5 py-2.5 rounded-full bg-bg-cream text-text-ink font-mono text-xs font-bold border-2 border-text-ink shadow-[0_12px_28px_rgba(0,0,0,0.45),3px_3px_0px_#E5532D] max-w-[90vw] truncate"
        >
          {toast}
        </div>
      )}

      {/* Add Track Modal */}
      <ModalDialog open={addOpen} onClose={() => setAddOpen(false)} title="Add Track">
        <form onSubmit={handleSearch} className="flex gap-2 mb-4">
          <input
            type="search"
            aria-label="Search any song or artist"
            data-autofocus
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              if (!e.target.value.trim()) setHasSearched(false);
            }}
            placeholder="Search any song or artist..."
            className="flex-1 min-w-0 px-3 py-2.5 bg-bg-base border-2 border-[#6E6556] text-text-primary font-body text-sm focus:border-primary"
          />
          <button
            type="submit"
            disabled={searching}
            className="px-4 py-2.5 bg-primary text-on-primary font-mono text-xs font-bold border-2 border-text-ink"
          >
            {searching ? '...' : 'SEARCH'}
          </button>
        </form>
        {searchError && (
          <p role="alert" className="font-mono text-xs text-accent-hot mb-3">
            {searchError}
          </p>
        )}

        {(() => {
          const showingSearch = hasSearched && searchQuery.trim().length > 0;
          const list = showingSearch ? searchResults : recommended;
          const heading = showingSearch ? 'SEARCH RESULTS' : 'RECOMMENDED FOR THE DECK';
          const queuedIds = new Set([
            ...(current ? [`${current.source}:${current.provider_track_id}`] : []),
            ...snapshot.queued.map((q) => `${q.source}:${q.provider_track_id}`),
          ]);
          return (
            <div>
              <div className="flex items-center justify-between mb-2">
                <span className="font-mono text-[11px] font-bold text-accent-now uppercase">
                  {heading}
                </span>
                {loadingRecommended && !showingSearch && (
                  <span className="font-mono text-[11px] text-text-secondary">LOADING...</span>
                )}
              </div>
              {list.length === 0 && !loadingRecommended && !searching ? (
                <p className="py-6 text-center font-mono text-xs text-text-secondary">
                  {showingSearch ? 'No tracks matched your search.' : 'No recommendations available.'}
                </p>
              ) : (
                <ul className="max-h-80 overflow-y-auto flex flex-col gap-2">
                  {list.map((item) => {
                    const pKey = `${item.source}:${item.provider_track_id}`;
                    const isPreviewing = previewTrackId === pKey;
                    const alreadyQueued = queuedIds.has(pKey);
                    return (
                      <li
                        key={`${item.source}-${item.provider_track_id}`}
                        className="flex items-center justify-between gap-2 p-2.5 bg-bg-base border border-line-subtle"
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          {item.artwork_url && (
                            <img
                              src={item.artwork_url}
                              alt=""
                              className="w-10 h-10 object-cover shrink-0"
                            />
                          )}
                          <div className="min-w-0">
                            <p className="font-title text-sm font-bold truncate">{item.title}</p>
                            <p className="text-xs text-text-secondary truncate">
                              {item.artist} · {formatMs(item.duration_ms)}
                            </p>
                          </div>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <button
                            type="button"
                            aria-label={
                              isPreviewing ? `Stop preview ${item.title}` : `Preview ${item.title}`
                            }
                            onClick={() => togglePreview(item)}
                            className={`w-9 h-9 inline-flex items-center justify-center border ${
                              isPreviewing
                                ? 'border-accent-now text-accent-now bg-bg-hover'
                                : 'border-line-subtle text-text-secondary hover:border-text-primary'
                            }`}
                          >
                            {isPreviewing ? (
                              <Square className="w-3.5 h-3.5" />
                            ) : (
                              <Play className="w-3.5 h-3.5" />
                            )}
                          </button>
                          <button
                            type="button"
                            onClick={() => handleAddTrack(item)}
                            className={`px-3 py-2 font-mono text-xs font-bold border border-text-ink ${
                              alreadyQueued
                                ? 'bg-state-success text-on-primary'
                                : 'bg-bg-cream text-text-ink'
                            }`}
                          >
                            {alreadyQueued ? 'ADDED ✓' : '+ ADD'}
                          </button>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          );
        })()}
      </ModalDialog>

      {/* Share Modal */}
      <ModalDialog open={shareOpen} onClose={() => setShareOpen(false)} title="Share Room">
        {inviteUrl ? (
          <div className="flex flex-col gap-3">
            <p className="text-sm text-text-secondary">
              Anyone with this link can join and listen in sync.
            </p>
            <div className="flex gap-2">
              <input
                type="text"
                aria-label="Room invite link"
                readOnly
                value={inviteUrl}
                className="flex-1 min-w-0 px-3 py-2 bg-bg-base border-2 border-[#6E6556] font-mono text-xs"
              />
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard
                    .writeText(inviteUrl)
                    .then(() => showToast('Invite link copied.'))
                    .catch(() => showToast('Could not copy invite link.'));
                }}
                className="px-4 py-2 rounded-full bg-primary text-on-primary font-mono text-xs font-bold border-2 border-text-ink inline-flex items-center gap-1"
              >
                <Copy className="w-3.5 h-3.5" /> COPY
              </button>
            </div>
          </div>
        ) : (
          <p className="text-sm text-text-secondary">
            Only the host can view or regenerate the invite link.
          </p>
        )}
      </ModalDialog>

      {/* Host Settings Modal */}
      <ModalDialog
        open={settingsOpen}
        onClose={() => {
          setSettingsOpen(false);
          setConfirmEndRoom(false);
        }}
        title="Host Deck Settings"
      >
        <div className="flex flex-col gap-4">
          <div>
            <label className="block font-mono text-xs font-bold mb-1.5">ADD PERMISSIONS</label>
            <div className="grid grid-cols-3 gap-2">
              {(['everyone', 'approved', 'host_only'] as AddMode[]).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => sendCommand('command.set_add_mode', { add_mode: mode })}
                  className={`py-2 font-mono text-xs border-2 ${
                    snapshot.add_mode === mode
                      ? 'bg-primary text-on-primary border-text-ink font-bold'
                      : 'bg-bg-base border-line-subtle'
                  }`}
                >
                  {mode.toUpperCase()}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block font-mono text-xs font-bold mb-1.5">
              SKIP THRESHOLD ({snapshot.skip_threshold})
            </label>
            <input
              type="range"
              min={1}
              max={10}
              value={snapshot.skip_threshold}
              onChange={(e) =>
                sendCommand('command.set_skip_threshold', {
                  skip_threshold: Number(e.target.value),
                })
              }
              className="w-full accent-primary"
            />
          </div>

          {/* FR-HOST-03 / SEC-04: Participants list & removal */}
          <div className="pt-2 border-t border-line-subtle">
            <div className="flex items-center justify-between mb-2">
              <span className="font-mono text-xs font-bold">
                PARTICIPANTS ({snapshot.presence.participants.length})
              </span>
            </div>
            <div className="space-y-1.5 max-h-44 overflow-y-auto pr-1">
              {snapshot.presence.participants.map((p) => (
                <div
                  key={p.participant_id}
                  className="flex items-center justify-between gap-2 px-2.5 py-1.5 bg-bg-base border border-line-subtle"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className={`w-2 h-2 rounded-full shrink-0 ${
                        p.is_connected ? 'bg-state-success' : 'bg-line-subtle'
                      }`}
                    />
                    <span className="font-mono text-xs text-text-primary truncate">
                      {p.display_name}
                    </span>
                    <span className="font-mono text-[10px] uppercase text-text-secondary shrink-0">
                      {p.role}
                    </span>
                  </div>
                  {p.participant_id !== participantId && (
                    <button
                      type="button"
                      onClick={() => {
                        sendCommand('command.remove_participant', {
                          participant_id: p.participant_id,
                        });
                        showToast(`Removed ${p.display_name}.`);
                      }}
                      className="px-2.5 py-0.5 rounded-full bg-bg-raised text-accent-hot border border-accent-hot font-mono text-[10px] font-bold uppercase hover:bg-accent-hot hover:text-on-accent-hot shrink-0"
                    >
                      REMOVE
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-line-subtle">
            <button
              type="button"
              onClick={async () => {
                const res = await api.regenerateInvite(roomId);
                setInviteToken(res.invite_token);
                showToast('Invite link rotated.');
              }}
              className="px-3 py-2 bg-bg-base border-2 border-line-subtle hover:border-text-primary font-mono text-xs"
            >
              ROTATE INVITE LINK
            </button>

            {!confirmEndRoom ? (
              <button
                type="button"
                onClick={() => setConfirmEndRoom(true)}
                className="px-3 py-2 bg-accent-hot text-on-primary border-2 border-text-ink font-mono text-xs font-bold"
              >
                END ROOM
              </button>
            ) : (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    sendCommand('command.end_room', {});
                    setConfirmEndRoom(false);
                    setSettingsOpen(false);
                  }}
                  className="px-3 py-2 bg-accent-hot text-on-primary border-2 border-text-ink font-mono text-xs font-bold"
                >
                  CONFIRM END ROOM
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmEndRoom(false)}
                  className="px-3 py-2 bg-bg-base border-2 border-line-subtle font-mono text-xs"
                >
                  CANCEL
                </button>
              </div>
            )}
          </div>
        </div>
      </ModalDialog>

      {/* Mobile Floating Add Track Pill matching Stitch room_view_mobile */}
      <button
        type="button"
        onClick={() => setAddOpen(true)}
        className="aux-press fixed bottom-5 right-5 z-40 lg:hidden px-5 py-3 rounded-full bg-accent-now text-on-accent-now border-2 border-text-primary font-mono text-xs font-bold uppercase tracking-wider shadow-[3px_3px_0px_#E9D2AF] inline-flex items-center gap-2 hover:bg-bg-cream hover:text-text-ink"
      >
        <Plus className="w-4 h-4" />
        <span>Add track</span>
      </button>
    </div>
  );
}
