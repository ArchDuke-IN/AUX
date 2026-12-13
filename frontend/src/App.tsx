import { useEffect, useState } from 'react';
import { CassetteLogo } from './components/CassetteLogo';
import { RoomView } from './components/RoomView';
import { api } from './lib/api';

interface ActiveRoom {
  roomId: string;
  participantId: string;
  sessionToken: string | null;
  inviteToken?: string | null;
}

export function App() {
  const [user, setUser] = useState<{ user_id: string; email: string; display_name: string } | null>(
    null
  );
  const [activeRoom, setActiveRoom] = useState<ActiveRoom | null>(null);

  // Auth form
  const [email, setEmail] = useState('');
  const [hostName, setHostName] = useState('');
  const [authStatus, setAuthStatus] = useState<string | null>(null);

  // Create room form
  const [roomName, setRoomName] = useState('Late Night Tape');

  // Join room flow (?invite=...)
  const [inviteParam] = useState<string | null>(() =>
    new URLSearchParams(window.location.search).get('invite')
  );
  const [preview, setPreview] = useState<{
    room_id: string;
    name: string;
    status: string;
    participant_count: number;
  } | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [guestName, setGuestName] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getMe()
      .then(setUser)
      .catch(() => setUser(null));
  }, []);

  useEffect(() => {
    if (!inviteParam) return;
    api
      .previewRoom(inviteParam)
      .then(setPreview)
      .catch(() => setPreviewError('Invite link is invalid or expired.'));
  }, [inviteParam]);

  const handleMagicLink = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const res = await api.requestMagicLink(email, hostName || undefined);
      if (res.dev_callback_url) {
        const token = new URL(res.dev_callback_url).searchParams.get('token');
        if (token) {
          const u = await api.completeMagicCallback(token);
          setUser(u);
          setAuthStatus('Signed in.');
          return;
        }
      }
      setAuthStatus(res.message);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed');
    }
  };

  const handleCreateRoom = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const res = await api.createRoom(roomName);
      setActiveRoom({
        roomId: res.room_id,
        participantId: res.participant_id,
        sessionToken: null, // Uses HttpOnly host cookie
        inviteToken: res.invite_token,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create room');
    }
  };

  const handleJoinRoom = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inviteParam) return;
    setError(null);
    try {
      const res = await api.joinRoom(inviteParam, guestName);
      setActiveRoom({
        roomId: res.room_id,
        participantId: res.participant_id,
        sessionToken: res.session_token,
        inviteToken: inviteParam,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not join room');
    }
  };

  if (activeRoom) {
    return (
      <RoomView
        roomId={activeRoom.roomId}
        participantId={activeRoom.participantId}
        sessionToken={activeRoom.sessionToken}
        initialInviteToken={activeRoom.inviteToken}
        onLeave={() => {
          setActiveRoom(null);
          window.history.replaceState({}, '', '/');
        }}
      />
    );
  }

  return (
    <div className="min-h-screen flex flex-col max-w-5xl mx-auto px-6 py-8 gap-10">
      <header className="flex items-center justify-between border-b-2 border-line-subtle pb-4">
        <CassetteLogo />
        {user ? (
          <div className="flex items-center gap-3">
            <span className="font-mono text-xs text-text-secondary">{user.email}</span>
            <button
              type="button"
              onClick={async () => {
                await api.logout();
                setUser(null);
              }}
              className="px-3 py-1.5 border-2 border-line-subtle font-mono text-xs hover:border-text-primary"
            >
              SIGN OUT
            </button>
          </div>
        ) : (
          <span className="font-mono text-xs text-text-secondary">TYPE II CHROME · SYNC DECK</span>
        )}
      </header>

      {inviteParam ? (
        <main className="max-w-md mx-auto w-full border-2 border-text-primary bg-bg-raised p-6 shadow-[4px_4px_0px_#E5532D]">
          {previewError ? (
            <>
              <h1 className="font-display text-2xl uppercase mb-2">Invalid Link</h1>
              <p className="text-text-secondary text-sm mb-4">{previewError}</p>
              <a
                href="/"
                className="inline-block px-4 py-2 bg-bg-cream text-text-ink font-mono text-xs font-bold border-2 border-text-ink"
              >
                GO HOME
              </a>
            </>
          ) : preview ? (
            <form onSubmit={handleJoinRoom} className="flex flex-col gap-4">
              <span className="font-mono text-xs text-accent-now font-bold uppercase">
                INVITED TO LISTEN
              </span>
              <h1 className="font-display text-2xl uppercase">{preview.name}</h1>
              <p className="font-mono text-xs text-text-secondary">
                {preview.participant_count} IN SYNC · STATUS: {preview.status.toUpperCase()}
              </p>
              <label className="flex flex-col gap-1.5">
                <span className="font-mono text-xs font-bold">DISPLAY NAME (1–24 CHARS)</span>
                <input
                  type="text"
                  required
                  minLength={1}
                  maxLength={24}
                  value={guestName}
                  onChange={(e) => setGuestName(e.target.value)}
                  placeholder="e.g. Kai"
                  className="px-3 py-2.5 bg-bg-base border-2 border-line-subtle text-text-primary focus:border-primary"
                />
              </label>
              {error && <p className="font-mono text-xs text-accent-hot">{error}</p>}
              <button
                type="submit"
                className="py-3 bg-primary text-on-primary font-mono text-sm font-bold border-2 border-text-ink shadow-[3px_3px_0px_#E9D2AF]"
              >
                TAP TO LISTEN
              </button>
            </form>
          ) : (
            <p className="font-mono text-xs text-text-secondary">LOADING ROOM PREVIEW...</p>
          )}
        </main>
      ) : (
        <main className="grid grid-cols-1 md:grid-cols-12 gap-8 items-start">
          <div className="md:col-span-7 flex flex-col gap-5">
            <span className="inline-block self-start px-3 py-1 bg-bg-cream text-text-ink font-mono text-xs font-bold border-2 border-text-ink">
              OPEN-SOURCE AUDIO · NO LOGIN FOR GUESTS
            </span>
            <h1 className="font-display text-4xl sm:text-5xl leading-tight uppercase">
              PASS THE AUX. HEAR IT TOGETHER.
            </h1>
            <p className="text-text-secondary text-base max-w-xl">
              Create a shared listening room, drop tracks from Audius, vote the queue up or down,
              and stay locked in sync down to the millisecond.
            </p>
          </div>

          <div className="md:col-span-5 border-2 border-text-primary bg-bg-raised p-6 shadow-[4px_4px_0px_#E8A24A]">
            {!user ? (
              <form onSubmit={handleMagicLink} className="flex flex-col gap-4">
                <h2 className="font-display text-xl uppercase">HOST SIGN IN</h2>
                <label className="flex flex-col gap-1">
                  <span className="font-mono text-xs font-bold">EMAIL</span>
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com"
                    className="px-3 py-2 bg-bg-base border-2 border-line-subtle text-text-primary"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="font-mono text-xs font-bold">DISPLAY NAME (OPTIONAL)</span>
                  <input
                    type="text"
                    maxLength={24}
                    value={hostName}
                    onChange={(e) => setHostName(e.target.value)}
                    placeholder="DJ Host"
                    className="px-3 py-2 bg-bg-base border-2 border-line-subtle text-text-primary"
                  />
                </label>
                {authStatus && <p className="font-mono text-xs text-state-success">{authStatus}</p>}
                {error && <p className="font-mono text-xs text-accent-hot">{error}</p>}
                <button
                  type="submit"
                  className="py-3 bg-bg-cream text-text-ink font-mono text-xs font-bold border-2 border-text-ink shadow-[3px_3px_0px_#E5532D]"
                >
                  SEND MAGIC LINK
                </button>
              </form>
            ) : (
              <form onSubmit={handleCreateRoom} className="flex flex-col gap-4">
                <h2 className="font-display text-xl uppercase">START A ROOM</h2>
                <label className="flex flex-col gap-1">
                  <span className="font-mono text-xs font-bold">ROOM NAME</span>
                  <input
                    type="text"
                    required
                    minLength={1}
                    maxLength={120}
                    value={roomName}
                    onChange={(e) => setRoomName(e.target.value)}
                    className="px-3 py-2 bg-bg-base border-2 border-line-subtle text-text-primary"
                  />
                </label>
                {error && <p className="font-mono text-xs text-accent-hot">{error}</p>}
                <button
                  type="submit"
                  className="py-3 bg-primary text-on-primary font-mono text-xs font-bold border-2 border-text-ink shadow-[3px_3px_0px_#E9D2AF]"
                >
                  CREATE LISTENING ROOM
                </button>
              </form>
            )}
          </div>
        </main>
      )}
    </div>
  );
}
