export function Logo({ className = "" }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-2 ${className}`}>
      <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden>
        <circle cx="13" cy="17" r="9" fill="none" stroke="currentColor" strokeWidth="3" />
        <path d="M22 8 v18" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
        <circle cx="28" cy="9" r="3" fill="#9fd772" />
      </svg>
      <span className="text-lg font-semibold tracking-tight">agentfi</span>
    </span>
  );
}
