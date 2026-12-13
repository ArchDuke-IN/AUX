import type { TrackSearchItem } from '../types/protocol';

const API_BASE = (import.meta.env.VITE_API_BASE || import.meta.env.VITE_API_URL || '').replace(
  /\/+$/,
  ''
);

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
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
  listHostedRooms() {
    return apiFetch<
      Array<{
        room_id: string;
        name: string;
        status: string;
        room_version: number;
        created_at: string;
      }>
    >('/v1/rooms/hosted');
  },
  deleteRoom(roomId: string) {
    return apiFetch<void>(`/v1/rooms/${encodeURIComponent(roomId)}`, { method: 'DELETE' });
  },
  deleteMe() {
    return apiFetch<{ status: string; user_id: string }>('/v1/me', { method: 'DELETE' });
  },
  inspectRoom(roomId: string, adminKey: string) {
    return apiFetch<Record<string, unknown>>(
      `/internal/rooms/${encodeURIComponent(roomId)}`,
      { headers: { 'X-Admin-Key': adminKey } }
    );
  },
  listFeatureFlags(adminKey: string) {
    return apiFetch<
      Array<{
        key: string;
        enabled: boolean;
        rollout_percentage: number;
        description: string;
      }>
    >('/internal/feature-flags', { headers: { 'X-Admin-Key': adminKey } });
  },
  upsertFeatureFlag(
    key: string,
    adminKey: string,
    body: { enabled: boolean; rollout_percentage: number; description: string }
  ) {
    return apiFetch<{
      key: string;
      enabled: boolean;
      rollout_percentage: number;
      description: string;
    }>(`/internal/feature-flags/${encodeURIComponent(key)}`, {
      method: 'PUT',
      headers: { 'X-Admin-Key': adminKey },
      body: JSON.stringify(body),
    });
  },
};

export function buildWsUrl(roomId: string, token?: string | null): string {
  const qs = token ? `?token=${encodeURIComponent(token)}` : '';
  const wsHost = import.meta.env.VITE_WS_HOST;
  if (wsHost) {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${proto}//${wsHost}/v1/rooms/${encodeURIComponent(roomId)}/ws${qs}`;
  }
  if (API_BASE) {
    const url = new URL(API_BASE);
    const proto = url.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${proto}//${url.host}/v1/rooms/${encodeURIComponent(roomId)}/ws${qs}`;
  }
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/v1/rooms/${encodeURIComponent(roomId)}/ws${qs}`;
}

export function getStreamUrl(source: string, providerTrackId: string): string {
  return `${API_BASE}/v1/stream/${encodeURIComponent(source)}/${encodeURIComponent(providerTrackId)}`;
}
