import { useCallback, useEffect, useState } from 'react';
import { AccountModal } from './components/AccountModal';
import { AdminModal } from './components/AdminModal';
import { CassetteLogo } from './components/CassetteLogo';
import { ModalDialog } from './components/ModalDialog';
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

  // Modals & forms
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [accountModalOpen, setAccountModalOpen] = useState(false);
  const [adminModalOpen, setAdminModalOpen] = useState(false);
  const [vinylMode, setVinylMode] = useState<boolean>(
    () => localStorage.getItem('aux_pref_vinyl') === 'true'
  );
  const [reducedMotion, setReducedMotion] = useState<boolean>(
    () => localStorage.getItem('aux_pref_reduced_motion') === 'true'
  );
  const [showLinkInput, setShowLinkInput] = useState(true);
  const [pasteLink, setPasteLink] = useState('');

  const handleToggleVinylMode = (next: boolean) => {
    setVinylMode(next);
    localStorage.setItem('aux_pref_vinyl', String(next));
  };

  const handleToggleReducedMotion = (next: boolean) => {
    setReducedMotion(next);
    localStorage.setItem('aux_pref_reduced_motion', String(next));
  };

  useEffect(() => {
    if (reducedMotion) {
      document.documentElement.setAttribute('data-reduced-motion', 'true');
    } else {
      document.documentElement.removeAttribute('data-reduced-motion');
    }
  }, [reducedMotion]);

  // Auth form
  const [email, setEmail] = useState('');
  const [hostName, setHostName] = useState('');
  const [authStatus, setAuthStatus] = useState<string | null>(null);

  // Create room form
  const [roomName, setRoomName] = useState('Late Night Tape');

  // Join room flow (?invite=...)
  const [inviteParam, setInviteParam] = useState<string | null>(() =>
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
    setPreviewError(null);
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
      setAuthModalOpen(false);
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

  const handlePasteJoin = (e: React.FormEvent) => {
    e.preventDefault();
    const raw = pasteLink.trim();
    if (!raw) return;
    let token = raw;
    try {
      const u = new URL(raw);
      token = u.searchParams.get('invite') || u.pathname.split('/').filter(Boolean).pop() || raw;
    } catch {
      // treat raw string as invite token
    }
    window.history.replaceState({}, '', `/?invite=${encodeURIComponent(token)}`);
    setInviteParam(token);
  };

  const handleLeave = useCallback(() => {
    setActiveRoom(null);
    setInviteParam(null);
    window.history.replaceState({}, '', '/');
  }, []);

  if (activeRoom) {
    return (
      <RoomView
        roomId={activeRoom.roomId}
        participantId={activeRoom.participantId}
        sessionToken={activeRoom.sessionToken}
        initialInviteToken={activeRoom.inviteToken}
        onLeave={handleLeave}
      />
    );
  }

  // Join Room Screen (when ?invite=... is present)
  if (inviteParam) {
    return (
      <div className="min-h-screen flex flex-col justify-between max-w-md mx-auto px-4 py-6">
        <header className="flex items-center justify-between">
          <button
            type="button"
            onClick={() => {
              setInviteParam(null);
              window.history.replaceState({}, '', '/');
            }}
            aria-label="AUX Home"
          >
            <CassetteLogo />
          </button>
          {preview && (
            <span className="px-3 py-1 rounded-full bg-bg-raised border border-line-subtle font-mono text-xs font-bold text-state-success uppercase">
              {preview.participant_count} IN SYNC
            </span>
          )}
        </header>

        <main className="my-auto py-6">
          <section
            data-surface="cream"
            className="bg-bg-cream text-text-ink border-[3px] border-text-ink rounded-lg p-6 shadow-[5px_5px_0px_#38342C]"
          >
            {previewError || preview?.status === 'ended' ? (
              <>
                <h1 className="font-display text-[26px] uppercase mb-2">
                  {preview?.status === 'ended' ? 'Tape Ejected' : 'Invalid Link'}
                </h1>
                <p className="text-sm mb-4">
                  {preview?.status === 'ended'
                    ? 'This listening room has ended.'
                    : previewError}
                </p>
                <button
                  type="button"
                  onClick={() => {
                    setInviteParam(null);
                    window.history.replaceState({}, '', '/');
                  }}
                  className="px-5 py-2.5 rounded-full bg-accent-now text-on-primary font-mono text-xs font-bold border-2 border-text-ink shadow-[2px_2px_0px_#191815]"
                >
                  GO HOME
                </button>
              </>
            ) : preview ? (
              <form onSubmit={handleJoinRoom} className="flex flex-col gap-5">
                <div className="space-y-2 border-b-2 border-text-ink pb-4">
                  <span className="font-mono text-xs font-bold uppercase text-text-ink">
                    INVITE TO ROOM
                  </span>
                  <h1 className="font-display text-[26px] leading-[30px] text-text-ink truncate">
                    {preview.name}
                  </h1>
                  <div className="flex items-center gap-2 pt-1">
                    <span className="w-7 h-7 rounded-full bg-accent-now text-on-accent-now border border-text-ink font-mono text-xs font-bold flex items-center justify-center">
                      {preview.name.charAt(0).toUpperCase()}
                    </span>
                    <span className="font-body text-sm text-text-ink">
                      {preview.participant_count} listening · {preview.status}
                    </span>
                  </div>
                </div>
                <div className="space-y-1.5">
                  <label
                    htmlFor="display-name-input"
                    className="block font-mono text-xs font-bold uppercase text-text-ink"
                  >
                    Your display name
                  </label>
                  <input
                    id="display-name-input"
                    type="text"
                    required
                    minLength={1}
                    maxLength={24}
                    value={guestName}
                    onChange={(e) => setGuestName(e.target.value)}
                    placeholder="Sam"
                    className="w-full bg-bg-base border-2 border-text-ink rounded-none px-3.5 py-2.5 font-mono text-xs text-text-primary placeholder:text-text-secondary focus:border-accent-now"
                  />
                </div>
                {error && (
                <p role="alert" className="font-mono text-xs text-[#9E2A12] font-bold">
                  {error}
                </p>
              )}
                <button
                  type="submit"
                  className="w-full py-3 rounded-full bg-accent-now text-on-accent-now border-2 border-text-ink font-mono text-xs font-bold uppercase shadow-[2px_2px_0px_#191815] hover:opacity-90"
                >
                  Join room
                </button>
                <p className="font-mono text-xs text-text-ink">
                  Temporary guest session. Your name is cleared when the room ends.
                </p>
              </form>
            ) : (
              <p className="font-mono text-xs text-text-ink">LOADING ROOM PREVIEW...</p>
            )}
          </section>
        </main>
        <div />
      </div>
    );
  }

  // Landing Page matching Stitch landing_page/code.html
  return (
    <div id="top" className="min-h-screen flex flex-col">
      {/* BAND 1: Symmetrical Pill Nav + Refined Hero */}
      <section className="bg-bg-base border-b-2 border-line-subtle">
        <div className="max-w-6xl mx-auto px-6 pt-6 pb-12 space-y-8">
          <header className="flex flex-wrap items-center justify-between gap-4">
            <nav aria-label="Primary" className="flex items-center gap-2">
              <a
                href="#deck"
                className="px-4 py-1.5 rounded-full bg-bg-cream text-text-ink border-2 border-text-ink shadow-[2px_2px_0px_#38342C] font-mono text-xs font-bold uppercase hover:bg-accent-now transition-colors"
              >
                Live Deck
              </a>
              <a
                href="#story"
                className="hidden sm:inline-flex px-4 py-1.5 rounded-full bg-bg-raised text-text-primary border-2 border-line-subtle font-mono text-xs font-bold uppercase hover:border-text-primary transition-colors"
              >
                About
              </a>
            </nav>

            <a href="#top" aria-label="AUX Home">
              <CassetteLogo />
            </a>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setAdminModalOpen(true)}
                className="hidden sm:inline-flex px-3 py-1.5 rounded-full bg-bg-raised text-text-secondary border-2 border-line-subtle font-mono text-xs font-bold uppercase hover:border-text-primary hover:text-text-primary transition-colors"
              >
                Admin
              </button>
              {user ? (
                <>
                  <button
                    type="button"
                    onClick={() => setAccountModalOpen(true)}
                    className="hidden sm:inline-flex px-4 py-1.5 rounded-full bg-bg-raised text-text-primary border-2 border-line-subtle font-mono text-xs font-bold uppercase hover:border-text-primary"
                  >
                    Account
                  </button>
                  <button
                    type="button"
                    onClick={() => setAuthModalOpen(true)}
                    className="hidden sm:inline-flex px-4 py-1.5 rounded-full bg-bg-raised text-text-primary border-2 border-line-subtle font-mono text-xs font-bold uppercase hover:border-text-primary"
                  >
                    New Room
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await api.logout();
                      setUser(null);
                    }}
                    className="px-4 py-1.5 rounded-full bg-bg-cream text-text-ink border-2 border-text-ink shadow-[2px_2px_0px_#38342C] font-mono text-xs font-bold uppercase hover:bg-accent-now"
                  >
                    Sign out
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  onClick={() => setAuthModalOpen(true)}
                  className="px-4 py-1.5 rounded-full bg-bg-cream text-text-ink border-2 border-text-ink shadow-[2px_2px_0px_#38342C] font-mono text-xs font-bold uppercase hover:bg-accent-now transition-colors"
                >
                  Sign in
                </button>
              )}
            </div>
          </header>

          <main>
            <div className="max-w-3xl mx-auto text-center space-y-6 pt-4">
              <h1 className="font-display text-[34px] leading-[38px] sm:text-[48px] sm:leading-[50px] tracking-[-1.2px] text-text-primary">
                Pull up a chair. Queue something good.
              </h1>

              <p className="font-body text-sm sm:text-base text-text-secondary max-w-xl mx-auto">
                Start a room, drop a link in the group chat, and hear the exact same bar at the
                exact same moment.
              </p>

              <div className="flex flex-col items-center gap-4 pt-1">
                <div className="flex flex-wrap items-center justify-center gap-4">
                  <button
                    type="button"
                    onClick={() => setAuthModalOpen(true)}
                    className="aux-press px-7 py-3 rounded-full bg-accent-now text-on-primary border-2 border-text-primary font-mono text-xs font-bold uppercase tracking-wider shadow-[3px_3px_0px_#E9D2AF] hover:bg-bg-cream hover:text-text-ink"
                  >
                    {user ? 'Create a room' : 'Start a room'}
                  </button>

                  <button
                    type="button"
                    onClick={() => setShowLinkInput((s) => !s)}
                    className="px-6 py-3 rounded-full bg-bg-raised text-text-primary border-2 border-line-subtle font-mono text-xs font-bold uppercase tracking-wider hover:bg-bg-hover hover:border-text-primary transition-colors"
                  >
                    I have a link
                  </button>
                </div>

                {showLinkInput && (
                  <form
                    onSubmit={handlePasteJoin}
                    className="w-full max-w-md bg-bg-raised border-2 border-line-subtle p-2 rounded-md flex items-center gap-2"
                  >
                    <label htmlFor="invite-link-input" className="sr-only">
                      Paste room invite link
                    </label>
                    <input
                      id="invite-link-input"
                      type="text"
                      value={pasteLink}
                      onChange={(e) => setPasteLink(e.target.value)}
                      placeholder="Paste invite link or token..."
                      className="flex-1 bg-bg-base border border-line-subtle px-3 py-2 font-mono text-xs text-text-primary placeholder:text-text-secondary focus:border-accent-now"
                    />
                    <button
                      type="submit"
                      className="px-4 py-2 bg-accent-hot text-on-primary font-mono text-xs font-bold uppercase hover:opacity-90 shrink-0"
                    >
                      Join
                    </button>
                  </form>
                )}
              </div>
            </div>
          </main>
        </div>
      </section>

      {/* BAND 2: Cream Hardware Console Showcase */}
      <section id="deck" className="bg-bg-cream text-text-ink border-b-2 border-text-ink py-12">
        <div className="max-w-5xl mx-auto px-6 space-y-6">
          <div className="text-center space-y-1">
            <h2 className="font-display text-[26px] leading-[30px] text-text-ink uppercase">
              LATE NIGHT TAPE · DECK 04
            </h2>
            <p className="font-body text-sm text-text-ink">Six friends listening in sync</p>
          </div>

          <div className="bg-bg-raised border-[3px] border-text-ink rounded-lg p-6 shadow-[6px_6px_0px_#191815] grid grid-cols-1 md:grid-cols-12 gap-6 items-center">
            <div className="md:col-span-2 flex md:flex-col items-center justify-center gap-4">
              <div className="flex md:flex-col items-center gap-2">
                <span className="w-10 h-10 rounded-full bg-accent-hot text-on-primary border-2 border-text-primary font-mono text-xs font-bold flex items-center justify-center shadow-[2px_2px_0px_#E9D2AF]">
                  ◄
                </span>
                <span className="font-mono text-xs text-text-secondary">PREV</span>
              </div>
              <div className="flex md:flex-col items-center gap-2">
                <span className="w-10 h-10 rounded-full bg-accent-now text-on-primary border-2 border-text-primary font-mono text-xs font-bold flex items-center justify-center shadow-[2px_2px_0px_#E9D2AF]">
                  ▶
                </span>
                <span className="font-mono text-xs text-accent-now">PLAY</span>
              </div>
            </div>

            <div className="md:col-span-8 bg-bg-base border-2 border-line-subtle p-4 space-y-4">
              <div className="flex items-center justify-between border-b border-line-subtle pb-1">
                <span className="font-mono text-xs font-bold text-accent-now uppercase">
                  ● IN SYNC · 6 LISTENERS
                </span>
                <span className="font-mono text-xs text-text-secondary tabular-nums">
                  02:41 / 05:07
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-12 gap-4 items-center">
                <div className="sm:col-span-5 aspect-square border border-text-primary overflow-hidden">
                  <img
                    src="/images/aux_studio_desk.jpg"
                    alt="Warm-lit analog studio desk"
                    className="w-full h-full object-cover"
                  />
                </div>
                <div className="sm:col-span-7 space-y-2">
                  <span className="inline-block px-2 py-0.5 bg-accent-hot text-on-primary font-mono text-xs font-bold uppercase">
                    NOW PLAYING
                  </span>
                  <h3 className="font-title text-xl font-bold text-text-primary">
                    Shared Queue · Real-Time Sync
                  </h3>
                  <p className="font-body text-sm text-text-secondary">
                    Open-source audio streaming with NTP clock sync and sub-second drift correction
                  </p>
                  <div className="w-full h-2 bg-bg-raised border border-line-subtle">
                    <div className="h-full bg-accent-now w-[53%]" />
                  </div>
                  <p className="font-mono text-xs text-text-secondary pt-1">
                    Vote tracks up or down · Skip by consensus
                  </p>
                </div>
              </div>
            </div>

            <div className="md:col-span-2 flex md:flex-col items-center justify-center gap-4">
              <div className="flex md:flex-col items-center gap-2">
                <span className="w-10 h-10 rounded-full bg-bg-cream text-text-ink border-2 border-text-ink font-mono text-xs font-bold flex items-center justify-center">
                  +
                </span>
                <span className="font-mono text-xs text-text-secondary">ADD</span>
              </div>
              <div className="flex md:flex-col items-center gap-2">
                <span className="w-10 h-10 rounded-full bg-accent-hot text-on-primary border-2 border-text-primary font-mono text-xs font-bold flex items-center justify-center shadow-[2px_2px_0px_#E9D2AF]">
                  ▲
                </span>
                <span className="font-mono text-xs text-accent-hot">VOTE</span>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* BAND 3: Editorial Story Block */}
      <section id="story" className="bg-bg-raised py-12 flex-1">
        <div className="max-w-5xl mx-auto px-6 grid grid-cols-1 md:grid-cols-12 gap-8 items-center">
          <div className="md:col-span-5 flex flex-col items-center md:items-start gap-4">
            <div className="w-64 border-2 border-text-primary shadow-[4px_4px_0px_#E5532D] overflow-hidden">
              <img
                src="/images/aux_logo_banner.jpg"
                alt="AUX cassette deck brand lockup"
                className="w-full h-auto object-cover"
              />
            </div>
          </div>

          <div className="md:col-span-7 space-y-4">
            <span className="font-mono text-xs font-bold uppercase text-accent-now">
              HOW IT WORKS
            </span>
            <h2 className="font-display text-[26px] leading-[30px] text-text-primary uppercase">
              No screen sharing. No pressing play on three.
            </h2>
            <p className="font-body text-sm text-text-secondary leading-relaxed">
              Every participant joins with one link and a display name. Search any track, preview it
              before queuing, upvote favorites to the top, and let the room vote to skip—all
              serialized in real time.
            </p>
            <button
              type="button"
              onClick={() => setAuthModalOpen(true)}
              className="px-6 py-2.5 rounded-full bg-bg-cream text-text-ink border-2 border-text-ink font-mono text-xs font-bold uppercase shadow-[2px_2px_0px_#E5532D] hover:bg-accent-now"
            >
              {user ? 'Open New Room' : 'Sign in to Host'}
            </button>
          </div>
        </div>
      </section>

      {/* Host Sign-In / Create Room Modal */}
      <ModalDialog
        open={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        title={user ? 'Start a Room' : 'Host Sign In'}
      >
        {!user ? (
          <form onSubmit={handleMagicLink} className="flex flex-col gap-4">
            <label className="flex flex-col gap-1">
              <span className="font-mono text-xs font-bold">EMAIL</span>
              <input
                type="email"
                required
                autoFocus
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="px-3 py-2.5 bg-bg-base border-2 border-line-subtle text-text-primary font-mono text-xs focus:border-accent-now"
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
                className="px-3 py-2.5 bg-bg-base border-2 border-line-subtle text-text-primary font-mono text-xs focus:border-accent-now"
              />
            </label>
            {authStatus && <p className="font-mono text-xs text-state-success">{authStatus}</p>}
            {error && <p className="font-mono text-xs text-accent-hot">{error}</p>}
            <button
              type="submit"
              className="py-3 rounded-full bg-bg-cream text-text-ink font-mono text-xs font-bold uppercase border-2 border-text-ink shadow-[2px_2px_0px_#E5532D] hover:bg-accent-now"
            >
              SEND MAGIC LINK
            </button>
          </form>
        ) : (
          <form onSubmit={handleCreateRoom} className="flex flex-col gap-4">
            <label className="flex flex-col gap-1">
              <span className="font-mono text-xs font-bold">ROOM NAME</span>
              <input
                type="text"
                required
                autoFocus
                minLength={1}
                maxLength={120}
                value={roomName}
                onChange={(e) => setRoomName(e.target.value)}
                className="px-3 py-2.5 bg-bg-base border-2 border-line-subtle text-text-primary font-mono text-xs focus:border-accent-now"
              />
            </label>
            {error && <p className="font-mono text-xs text-accent-hot">{error}</p>}
            <button
              type="submit"
              className="py-3 rounded-full bg-accent-now text-on-primary font-mono text-xs font-bold uppercase border-2 border-text-primary shadow-[2px_2px_0px_#E9D2AF]"
            >
              CREATE LISTENING ROOM
            </button>
          </form>
        )}
      </ModalDialog>

      <AccountModal
        open={accountModalOpen}
        onClose={() => setAccountModalOpen(false)}
        user={user}
        vinylMode={vinylMode}
        onToggleVinylMode={handleToggleVinylMode}
        reducedMotion={reducedMotion}
        onToggleReducedMotion={handleToggleReducedMotion}
        onOpenRoom={(roomId) => {
          if (!user) return;
          setActiveRoom({
            roomId,
            participantId: user.user_id,
            sessionToken: null,
            inviteToken: null,
          });
        }}
        onAccountDeleted={() => {
          setUser(null);
          setActiveRoom(null);
        }}
      />

      <AdminModal
        open={adminModalOpen}
        onClose={() => setAdminModalOpen(false)}
      />
    </div>
  );
}
