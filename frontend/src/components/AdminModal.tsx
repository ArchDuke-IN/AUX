import { useState } from 'react';
import { api } from '../lib/api';
import { ModalDialog } from './ModalDialog';

interface FeatureFlag {
  key: string;
  enabled: boolean;
  rollout_percentage: number;
  description: string;
}

interface AdminModalProps {
  open: boolean;
  onClose: () => void;
}

export function AdminModal({ open, onClose }: AdminModalProps) {
  const [adminKey, setAdminKey] = useState('');
  const [roomId, setRoomId] = useState('');
  const [roomState, setRoomState] = useState<Record<string, unknown> | null>(null);
  const [flags, setFlags] = useState<FeatureFlag[]>([]);
  const [flagKey, setFlagKey] = useState('');
  const [flagEnabled, setFlagEnabled] = useState(true);
  const [flagRollout, setFlagRollout] = useState(100);
  const [flagDesc, setFlagDesc] = useState('');
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleInspectRoom = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!adminKey.trim() || !roomId.trim()) return;
    setBusy(true);
    setError(null);
    setStatusMsg(null);
    try {
      const res = await api.inspectRoom(roomId.trim(), adminKey.trim());
      setRoomState(res);
    } catch (err) {
      setRoomState(null);
      setError(err instanceof Error ? err.message : 'Room inspection failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleLoadFlags = async () => {
    if (!adminKey.trim()) {
      setError('Enter X-Admin-Key first.');
      return;
    }
    setBusy(true);
    setError(null);
    setStatusMsg(null);
    try {
      const list = await api.listFeatureFlags(adminKey.trim());
      setFlags(list);
      setStatusMsg(`Loaded ${list.length} feature flag(s).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load feature flags.');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveFlag = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!adminKey.trim() || !flagKey.trim()) return;
    setBusy(true);
    setError(null);
    setStatusMsg(null);
    try {
      const saved = await api.upsertFeatureFlag(flagKey.trim(), adminKey.trim(), {
        enabled: flagEnabled,
        rollout_percentage: flagRollout,
        description: flagDesc.trim(),
      });
      setFlags((prev) => {
        const rest = prev.filter((f) => f.key !== saved.key);
        return [...rest, saved];
      });
      setStatusMsg(`Saved flag "${saved.key}" (${saved.rollout_percentage}%).`);
      setFlagKey('');
      setFlagDesc('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save feature flag.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalDialog open={open} onClose={onClose} title="Internal Admin &amp; Flags">
      <div className="space-y-5">
        {error && (
          <div className="border-2 border-accent-hot bg-bg-base p-3 font-mono text-mono-sm text-accent-hot">
            {error}
          </div>
        )}
        {statusMsg && (
          <div className="border-2 border-state-success bg-bg-base p-3 font-mono text-mono-sm text-state-success">
            {statusMsg}
          </div>
        )}

        <div className="space-y-1.5">
          <label htmlFor="admin-key-input" className="block font-mono text-label-sm uppercase text-text-secondary">
            X-Admin-Key (OPS-05 / OPS-06)
          </label>
          <input
            id="admin-key-input"
            type="password"
            value={adminKey}
            onChange={(e) => setAdminKey(e.target.value)}
            placeholder="Enter internal admin key..."
            className="w-full bg-bg-base border-2 border-line-subtle px-3 py-2 font-mono text-mono-sm text-text-primary focus:border-accent-now focus:outline-none"
          />
        </div>

        {/* OPS-05: Read-only Room Inspector */}
        <form onSubmit={handleInspectRoom} className="border-2 border-line-subtle bg-bg-base p-4 space-y-3">
          <p className="font-mono text-label-sm uppercase text-text-primary">Room Inspector (OPS-05)</p>
          <div className="flex gap-2">
            <input
              type="text"
              value={roomId}
              onChange={(e) => setRoomId(e.target.value)}
              placeholder="Room UUID..."
              className="flex-1 bg-bg-raised border border-line-subtle px-3 py-2 font-mono text-mono-sm text-text-primary focus:border-accent-now focus:outline-none"
            />
            <button
              type="submit"
              disabled={busy || !adminKey.trim() || !roomId.trim()}
              className="px-4 py-2 rounded-full bg-accent-now text-on-accent-now border-2 border-text-primary font-mono text-label-sm uppercase disabled:opacity-50"
            >
              Inspect
            </button>
          </div>
          {roomState && (
            <pre className="max-h-48 overflow-auto bg-bg-raised border border-line-subtle p-2.5 font-mono text-[11px] text-text-secondary">
              {JSON.stringify(roomState, null, 2)}
            </pre>
          )}
        </form>

        {/* OPS-06: Feature Flags */}
        <div className="border-2 border-line-subtle bg-bg-base p-4 space-y-3">
          <div className="flex items-center justify-between">
            <p className="font-mono text-label-sm uppercase text-text-primary">Feature Flags (OPS-06)</p>
            <button
              type="button"
              disabled={busy}
              onClick={handleLoadFlags}
              className="px-3 py-1 rounded-full bg-bg-raised text-text-primary border border-line-subtle font-mono text-label-sm uppercase hover:border-text-primary disabled:opacity-50"
            >
              Refresh
            </button>
          </div>

          {flags.length > 0 && (
            <div className="space-y-2 max-h-40 overflow-y-auto pr-1">
              {flags.map((f) => (
                <div
                  key={f.key}
                  className="flex items-center justify-between gap-2 border border-line-subtle bg-bg-raised p-2"
                >
                  <div className="min-w-0">
                    <p className="font-mono text-mono-sm text-text-primary truncate">{f.key}</p>
                    <p className="font-mono text-[11px] text-text-secondary truncate">
                      {f.enabled ? 'ENABLED' : 'DISABLED'} · {f.rollout_percentage}% rollout
                      {f.description ? ` · ${f.description}` : ''}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setFlagKey(f.key);
                      setFlagEnabled(f.enabled);
                      setFlagRollout(f.rollout_percentage);
                      setFlagDesc(f.description || '');
                    }}
                    className="px-2.5 py-1 rounded-full bg-bg-base text-text-primary border border-line-subtle font-mono text-[11px] uppercase hover:border-accent-now"
                  >
                    Edit
                  </button>
                </div>
              ))}
            </div>
          )}

          <form onSubmit={handleSaveFlag} className="space-y-2.5 pt-2 border-t border-line-subtle">
            <input
              type="text"
              value={flagKey}
              onChange={(e) => setFlagKey(e.target.value)}
              placeholder="Flag key (e.g. vinyl_default)"
              className="w-full bg-bg-raised border border-line-subtle px-3 py-1.5 font-mono text-mono-sm text-text-primary focus:border-accent-now focus:outline-none"
            />
            <input
              type="text"
              value={flagDesc}
              onChange={(e) => setFlagDesc(e.target.value)}
              placeholder="Description (optional)"
              className="w-full bg-bg-raised border border-line-subtle px-3 py-1.5 font-mono text-mono-sm text-text-primary focus:border-accent-now focus:outline-none"
            />
            <div className="flex items-center justify-between gap-4">
              <label className="inline-flex items-center gap-2 font-mono text-mono-sm text-text-primary cursor-pointer">
                <input
                  type="checkbox"
                  checked={flagEnabled}
                  onChange={(e) => setFlagEnabled(e.target.checked)}
                  className="h-4 w-4 accent-accent-now"
                />
                Enabled
              </label>
              <label className="flex items-center gap-2 font-mono text-mono-sm text-text-secondary flex-1 justify-end">
                <span>Rollout {flagRollout}%</span>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={flagRollout}
                  onChange={(e) => setFlagRollout(Number(e.target.value))}
                  className="w-28 accent-accent-now"
                />
              </label>
            </div>
            <button
              type="submit"
              disabled={busy || !adminKey.trim() || !flagKey.trim()}
              className="w-full px-4 py-2 rounded-full bg-bg-cream text-text-ink border-2 border-text-ink font-mono text-label-sm uppercase hover:bg-accent-now disabled:opacity-50"
            >
              Save Feature Flag
            </button>
          </form>
        </div>
      </div>
    </ModalDialog>
  );
}
