import type { TrackSearchItem } from '../types/protocol';

const API_BASE = import.meta.env.VITE_API_BASE || '';

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body?.detail?.message || body?.detail || `HTTP ${res.status}`);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export const api = {
  requestMagicLink(email: string, displayName?: string) {
    return apiFetch<{ message: string; dev_callback_url?: string }>('/v1/auth/magic-link', {
      method: 'POST',
      body: JSON.stringify({ email, display_name: displayName || undefined }),
    });
  },
  completeMagicCallback(token: string) {
    return apiFetch<{ user_id: string; email: string; display_name: string }>(
      `/v1/auth/callback?token=${encodeURIComponent(token)}`
    );
  },
  getMe() {
    return apiFetch<{ user_id: string; email: string; display_name: string }>('/v1/me');
  },
  logout() {
    return apiFetch<{ status: string }>('/v1/auth/logout', { method: 'POST' });
  },
  createRoom(name: string) {
    return apiFetch<{
      room_id: string;
      name: string;
      invite_token: string;
      participant_id: string;
      ws_url: string;
    }>('/v1/rooms', {
      method: 'POST',
      body: JSON.stringify({ name }),
    });
  },
  previewRoom(inviteToken: string) {
    return apiFetch<{
      room_id: string;
      name: string;
      status: string;
      participant_count: number;
      add_mode: string;
      skip_threshold: number;
    }>(`/v1/rooms/${encodeURIComponent(inviteToken)}/preview`);
  },
  joinRoom(inviteToken: string, displayName: string) {
    return apiFetch<{
      room_id: string;
      participant_id: string;
      display_name: string;
      role: 'host' | 'guest';
      session_token: string;
      ws_url: string;
    }>(`/v1/rooms/${encodeURIComponent(inviteToken)}/join`, {
      method: 'POST',
      body: JSON.stringify({ display_name: displayName }),
    });
  },
  regenerateInvite(roomId: string) {
    return apiFetch<{ room_id: string; invite_token: string }>(
      `/v1/rooms/${encodeURIComponent(roomId)}/invite/regenerate`,
      { method: 'POST' }
    );
  },
  endRoom(roomId: string) {
    return apiFetch<{ room_id: string; status: string }>(
      `/v1/rooms/${encodeURIComponent(roomId)}/end`,
      { method: 'POST' }
    );
  },
  searchTracks(query: string) {
    return apiFetch<{ items: TrackSearchItem[]; cached: boolean }>(
      `/v1/search/tracks?q=${encodeURIComponent(query)}`
    );
  },
  recommendedTracks() {
    return apiFetch<{ items: TrackSearchItem[]; cached: boolean }>('/v1/search/recommended');
  },
};

export function buildWsUrl(roomId: string, token?: string | null): string {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const host = import.meta.env.VITE_WS_HOST || window.location.host;
  const qs = token ? `?token=${encodeURIComponent(token)}` : '';
  return `${proto}//${host}/v1/rooms/${encodeURIComponent(roomId)}/ws${qs}`;
}

export function getStreamUrl(source: string, providerTrackId: string): string {
  return `${API_BASE}/v1/stream/${encodeURIComponent(source)}/${encodeURIComponent(providerTrackId)}`;
}
