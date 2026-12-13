import { useEffect, useState } from 'react';

export function CassetteTapeWindow({
  isPlaying,
  progressPct,
}: {
  isPlaying: boolean;
  progressPct: number;
}) {
  return (
    <div className="bg-bg-raised border border-line-subtle px-3 py-2 flex items-center justify-between gap-3">
      {/* Left Supply Reel */}
      <div className="flex items-center gap-2">
        <svg
          width="26"
          height="26"
          viewBox="0 0 28 28"
          className={isPlaying ? 'animate-spin' : ''}
          style={isPlaying ? { animationDuration: '2.4s' } : undefined}
          aria-hidden="true"
        >
          <circle cx="14" cy="14" r="12" fill="#131210" stroke="#E9D2AF" strokeWidth="1.5" />
          <circle cx="14" cy="14" r="4" fill="#E8A24A" />
          <line x1="14" y1="3" x2="14" y2="8" stroke="#E9D2AF" strokeWidth="1.5" />
          <line x1="14" y1="20" x2="14" y2="25" stroke="#E9D2AF" strokeWidth="1.5" />
          <line x1="3" y1="14" x2="8" y2="14" stroke="#E9D2AF" strokeWidth="1.5" />
          <line x1="20" y1="14" x2="25" y2="14" stroke="#E9D2AF" strokeWidth="1.5" />
        </svg>
      </div>

      {/* Center Tape Window + Progress */}
      <div className="flex-1 flex flex-col gap-1">
        <div className="flex items-center justify-between font-mono text-[10px] text-text-secondary">
          <span>TYPE II CHROME</span>
          <span className={isPlaying ? 'text-accent-now' : ''}>
            {isPlaying ? 'TAPE RUNNING' : 'STANDBY'}
          </span>
        </div>
        <div className="h-2 bg-bg-base border border-line-subtle flex items-center px-0.5">
          <div
            className="h-1 bg-accent-hot transition-all duration-300"
            style={{ width: `${Math.max(4, progressPct)}%` }}
          />
        </div>
      </div>

      {/* Right Take-up Reel */}
      <div className="flex items-center gap-2">
        <svg
          width="26"
          height="26"
          viewBox="0 0 28 28"
          className={isPlaying ? 'animate-spin' : ''}
          style={isPlaying ? { animationDuration: '2.4s' } : undefined}
          aria-hidden="true"
        >
          <circle cx="14" cy="14" r="12" fill="#131210" stroke="#E9D2AF" strokeWidth="1.5" />
          <circle cx="14" cy="14" r="4" fill="#E9D2AF" />
          <line x1="14" y1="3" x2="14" y2="8" stroke="#E9D2AF" strokeWidth="1.5" />
          <line x1="14" y1="20" x2="14" y2="25" stroke="#E9D2AF" strokeWidth="1.5" />
          <line x1="3" y1="14" x2="8" y2="14" stroke="#E9D2AF" strokeWidth="1.5" />
          <line x1="20" y1="14" x2="25" y2="14" stroke="#E9D2AF" strokeWidth="1.5" />
        </svg>
      </div>
    </div>
  );
}

export function HardwareVuMeter({ isPlaying }: { isPlaying: boolean }) {
  const [levels, setLevels] = useState<number[]>(() => Array(16).fill(1));

  useEffect(() => {
    if (!isPlaying) {
      setLevels(Array(16).fill(1));
      return;
    }
    const id = window.setInterval(() => {
      setLevels(
        Array.from({ length: 16 }, (_, idx) => {
          const centerBias = 1 - Math.abs(idx - 7.5) / 10;
          return Math.max(1, Math.min(8, Math.round((Math.random() * 6 + 2) * centerBias)));
        })
      );
    }, 110);
    return () => window.clearInterval(id);
  }, [isPlaying]);

  return (
    <div
      className="bg-bg-raised border border-line-subtle px-2.5 py-2 flex items-end justify-between gap-1 h-12"
      aria-hidden="true"
    >
      {levels.map((lvl, idx) => (
        <div key={idx} className="flex-1 flex flex-col-reverse gap-[2px] h-full justify-start">
          {Array.from({ length: 8 }, (_, seg) => {
            const active = seg < lvl;
            const color =
              seg >= 6 ? 'bg-accent-hot' : seg >= 4 ? 'bg-accent-now' : 'bg-state-success';
            return (
              <span
                key={seg}
                className={`w-full h-[3px] transition-opacity duration-75 ${
                  active ? color : 'bg-bg-base opacity-40'
                }`}
              />
            );
          })}
        </div>
      ))}
    </div>
  );
}
