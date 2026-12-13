export type RoomStatus = 'idle' | 'playing' | 'paused' | 'ended';
export type AddMode = 'everyone' | 'approved' | 'host_only';
export type Role = 'host' | 'guest';

export interface TrackItem {
  track_id: string;
  source: string;
  provider_track_id: string;
  title: string;
  artist: string;
  duration_ms: number;
  artwork_url: string | null;
  added_by_id: string;
  added_by_name: string;
  created_at_ms: number;
  status: string;
  upvotes: number;
  downvotes: number;
  net_score: number;
  downvoter_ids?: string[];
}

export interface Participant {
  participant_id: string;
  display_name: string;
  role: Role;
  is_approved: boolean;
  is_connected: boolean;
}

export interface PlaybackState {
  track_id: string | null;
  state: RoomStatus;
  position_at_anchor_ms: number;
  anchor_server_time_ms: number;
  playback_rate: number;
  computed_position_ms: number;
}

export interface RoomSnapshot {
  room_id: string;
  name: string;
  status: RoomStatus;
  room_version: number;
  add_mode: AddMode;
  skip_threshold: number;
  hide_threshold: number;
  current_track: TrackItem | null;
  playback: PlaybackState;
  skip_count: number;
  queued: TrackItem[];
  hidden: TrackItem[];
  history: TrackItem[];
  presence: {
    participants: Participant[];
    total_connected: number;
    overflow_count: number;
  };
}

export interface WsEnvelope<T = Record<string, unknown>> {
  v: 1;
  type: string;
  command_id: string | null;
  room_id: string;
  room_version: number;
  payload: T;
}

export interface TrackSearchItem {
  source: string;
  provider_track_id: string;
  title: string;
  artist: string;
  duration_ms: number;
  artwork_url: string | null;
}
