export function CassetteLogo({ className = '' }: { className?: string }) {
  return (
    <span
      className={`inline-flex items-center gap-2.5 px-3 py-1 bg-bg-raised border-2 border-text-primary shadow-[2px_2px_0px_#E5532D] ${className}`}
    >
      <svg
        width="26"
        height="18"
        viewBox="0 0 36 26"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
      >
        <rect
          x="1.5"
          y="1.5"
          width="33"
          height="23"
          rx="2"
          fill="#191815"
          stroke="#E9D2AF"
          strokeWidth="2"
        />
        <circle cx="11" cy="11.5" r="3.5" stroke="#E9D2AF" strokeWidth="1.5" />
        <circle cx="11" cy="11.5" r="1.4" fill="#E8A24A" />
        <circle cx="25" cy="11.5" r="3.5" stroke="#E9D2AF" strokeWidth="1.5" />
        <circle cx="25" cy="11.5" r="1.4" fill="#E9D2AF" />
        <rect x="15.5" y="10" width="5" height="3" fill="#E5532D" />
        <path
          d="M9 24.5L11 19.5H25L27 24.5"
          stroke="#E9D2AF"
          strokeWidth="1.5"
          strokeLinejoin="round"
        />
      </svg>
      <span className="font-display text-[18px] leading-[24px] text-text-primary">AUX</span>
    </span>
  );
}
