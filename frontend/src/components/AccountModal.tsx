import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { ModalDialog } from './ModalDialog';

interface HostedRoom {
  room_id: string;
  name: string;
  status: string;
  room_version: number;
  created_at: string;
}

interface AccountModalProps {
  open: boolean;
  onClose: () => void;
  user: { user_id: string; email: string; display_name: string | null } | null;
  vinylMode: boolean;
  onToggleVinylMode: (next: boolean) => void;
  reducedMotion: boolean;
  onToggleReducedMotion: (next: boolean) => void;
  onOpenRoom: (roomId: string) => void;
  onAccountDeleted: () => void;
}

export function AccountModal({
  open,
  onClose,
  user,
  vinylMode,
  onToggleVinylMode,
  reducedMotion,
  onToggleReducedMotion,
  onOpenRoom,
  onAccountDeleted,
}: AccountModalProps) {
  const [rooms, setRooms] = useState<HostedRoom[]>([]);
  const [loadingRooms, setLoadingRooms] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDeleteAccount, setConfirmDeleteAccount] = useState(false);
  const [deletingAccount, setDeletingAccount] = useState(false);
  const [deletingRoomId, setDeletingRoomId] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !user) return;
    let cancelled = false;
    setLoadingRooms(true);
    setError(null);
    setConfirmDeleteAccount(false);
    api
      .listHostedRooms()
      .then((list) => {
        if (!cancelled) setRooms(list);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Failed to load hosted rooms.');
      })
      .finally(() => {
        if (!cancelled) setLoadingRooms(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, user]);

  const handleDeleteRoom = async (roomId: string) => {
    setDeletingRoomId(roomId);
    setError(null);
    try {
      await api.deleteRoom(roomId);
      setRooms((prev) => prev.filter((r) => r.room_id !== roomId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not delete room.');
    } finally {
      setDeletingRoomId(null);
    }
  };

  const handleDeleteAccount = async () => {
    setDeletingAccount(true);
    setError(null);
    try {
      await api.deleteMe();
      setConfirmDeleteAccount(false);
      onAccountDeleted();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not delete account.');
    } finally {
      setDeletingAccount(false);
    }
  };

  return (
    <ModalDialog open={open} onClose={onClose} title="Account & Preferences">
      <div className="space-y-5">
        {error && (
          <div className="border-2 border-accent-hot bg-bg-base p-3 font-mono text-mono-sm text-accent-hot">
            {error}
          </div>
        )}

        {user && (
          <div className="border-2 border-line-subtle bg-bg-base p-4 space-y-1">
            <p className="font-mono text-label-sm uppercase text-text-secondary">Signed in as</p>
            <p className="font-title text-title-sm text-text-primary">{user.display_name || 'Host'}</p>
            <p className="font-mono text-mono-sm text-text-secondary">{user.email}</p>
          </div>
        )}

        <div className="border-2 border-line-subtle bg-bg-base p-4 space-y-3">
          <p className="font-mono text-label-sm uppercase text-text-primary">Playback &amp; Motion</p>

          <label className="flex items-center justify-between gap-3 cursor-pointer">
            <div>
              <span className="block font-body text-body-md text-text-primary">Vinyl Mode</span>
              <span className="block font-mono text-mono-sm text-text-secondary">
                Spinning disc deck aesthetic while playing
              </span>
            </div>
            <input
              type="checkbox"
              checked={vinylMode}
              onChange={(e) => onToggleVinylMode(e.target.checked)}
              className="h-5 w-5 accent-accent-now border-2 border-line-subtle bg-bg-raised"
            />
          </label>

          <label className="flex items-center justify-between gap-3 cursor-pointer pt-2 border-t border-line-subtle">
            <div>
              <span className="block font-body text-body-md text-text-primary">Reduced Motion</span>
              <span className="block font-mono text-mono-sm text-text-secondary">
                Disable reel spin and VU animations
              </span>
            </div>
            <input
              type="checkbox"
              checked={reducedMotion}
              onChange={(e) => onToggleReducedMotion(e.target.checked)}
              className="h-5 w-5 accent-accent-now border-2 border-line-subtle bg-bg-raised"
            />
          </label>
        </div>

        <div className="border-2 border-line-subtle bg-bg-base p-4 space-y-3">
          <div className="flex items-center justify-between">
            <p className="font-mono text-label-sm uppercase text-text-primary">Rooms I Host</p>
            <span className="font-mono text-mono-sm text-text-secondary">{rooms.length}</span>
          </div>

          {loadingRooms ? (
            <p className="font-mono text-mono-sm text-text-secondary">Loading rooms...</p>
          ) : rooms.length === 0 ? (
            <p className="font-mono text-mono-sm text-text-secondary">No active hosted rooms.</p>
          ) : (
            <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
              {rooms.map((r) => (
                <div
                  key={r.room_id}
                  className="flex flex-wrap items-center justify-between gap-2 border border-line-subtle bg-bg-raised p-2.5"
                >
                  <div className="min-w-0">
                    <p className="font-title text-title-sm text-text-primary truncate">{r.name}</p>
                    <p className="font-mono text-mono-sm text-text-secondary">
                      {r.status.toUpperCase()} · v{r.room_version}
                    </p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {r.status !== 'ended' && (
                      <button
                        type="button"
                        onClick={() => {
                          onOpenRoom(r.room_id);
                          onClose();
                        }}
                        className="px-3 py-1 rounded-full bg-accent-now text-on-accent-now border border-text-primary font-mono text-label-sm uppercase hover:bg-bg-cream hover:text-text-ink"
                      >
                        Open
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={deletingRoomId === r.room_id}
                      onClick={() => handleDeleteRoom(r.room_id)}
                      className="px-3 py-1 rounded-full bg-bg-base text-accent-hot border border-accent-hot font-mono text-label-sm uppercase hover:bg-accent-hot hover:text-on-accent-hot disabled:opacity-50"
                    >
                      {deletingRoomId === r.room_id ? '...' : 'Delete'}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* PRIV-02: Account deletion */}
        <div className="border-2 border-accent-hot/60 bg-bg-base p-4 space-y-3">
          <p className="font-mono text-label-sm uppercase text-accent-hot">Danger Zone (PRIV-02)</p>
          {!confirmDeleteAccount ? (
            <button
              type="button"
              onClick={() => setConfirmDeleteAccount(true)}
              className="w-full px-4 py-2 rounded-full bg-bg-raised text-accent-hot border-2 border-accent-hot font-mono text-label-sm uppercase hover:bg-accent-hot hover:text-on-accent-hot transition-colors"
            >
              Delete Account
            </button>
          ) : (
            <div className="space-y-2">
              <p className="font-mono text-mono-sm text-text-secondary">
                This permanently deletes your host account and signs you out. Confirm?
              </p>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={deletingAccount}
                  onClick={handleDeleteAccount}
                  className="flex-1 px-4 py-2 rounded-full bg-accent-hot text-on-accent-hot border-2 border-text-primary font-mono text-label-sm uppercase disabled:opacity-50"
                >
                  {deletingAccount ? 'Deleting...' : 'Confirm Delete'}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmDeleteAccount(false)}
                  className="px-4 py-2 rounded-full bg-bg-raised text-text-primary border-2 border-line-subtle font-mono text-label-sm uppercase"
                >
                  Cancel
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </ModalDialog>
  );
}
