"use client";

import { AlertTriangle, Check, Loader2, X } from "lucide-react";
import { useEffect } from "react";
import { currencySymbol, formatAmount, humanize } from "@/lib/format";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

/* ---------- Big number with superscript currency (signature style) ---------- */
export function BigNumber({
  value,
  currency = "INR",
  size = "xl",
  decimals = 0,
  suffix,
  className,
}: {
  value: string | number | null | undefined;
  currency?: string | null;
  size?: "md" | "lg" | "xl";
  decimals?: number;
  suffix?: React.ReactNode;
  className?: string;
}) {
  const sizes = {
    md: "text-3xl sm:text-4xl",
    lg: "text-4xl sm:text-5xl",
    xl: "text-5xl sm:text-6xl",
  };
  return (
    <span className={cx("num inline-flex items-start font-medium leading-none", sizes[size], className)}>
      {formatAmount(value, decimals)}
      {currency ? (
        <sup className="ml-1 mt-1 text-sm font-normal opacity-60">{currencySymbol(currency)}</sup>
      ) : null}
      {suffix ? <sup className="ml-1 mt-1 text-sm font-normal opacity-60">{suffix}</sup> : null}
    </span>
  );
}

export function Stat({
  label,
  children,
  hint,
  className,
}: {
  label: string;
  children: React.ReactNode;
  hint?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("min-w-0", className)}>
      <div className="mb-2 text-sm opacity-75">{label}</div>
      {children}
      {hint ? <div className="mt-2 text-xs opacity-70">{hint}</div> : null}
    </div>
  );
}

/* ---------- Pills ---------- */
export function Pill({
  active,
  children,
  onClick,
  tone = "outline",
  size = "md",
  className,
  ...rest
}: {
  active?: boolean;
  children: React.ReactNode;
  onClick?: () => void;
  tone?: "outline" | "dark" | "light";
  size?: "sm" | "md" | "lg";
  className?: string;
} & Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, "onClick">) {
  const sizes = { sm: "px-3 py-1 text-xs", md: "px-4 py-2 text-sm", lg: "px-5 py-2.5 text-base" };
  const tones = {
    outline: active
      ? "bg-ink-950 text-cream-50 border-ink-950"
      : "border-white/35 text-cream-50 hover:bg-white/10",
    dark: active ? "bg-cream-50 text-ink-950 border-cream-50" : "border-white/20 text-cream-100 hover:bg-white/10",
    light: active ? "bg-ink-950 text-cream-50 border-ink-950" : "border-ink-900/20 text-ink-900 hover:bg-ink-900/5",
  };
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cx(
        "whitespace-nowrap rounded-full border transition-colors disabled:opacity-50",
        sizes[size],
        tones[tone],
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
}

export function IconButton({
  label,
  children,
  onClick,
  tone = "glass",
  className,
  disabled,
  type = "button",
}: {
  label: string;
  children: React.ReactNode;
  onClick?: () => void;
  tone?: "glass" | "dark" | "light" | "lime";
  className?: string;
  disabled?: boolean;
  type?: "button" | "submit";
}) {
  const tones = {
    glass: "bg-white/10 hover:bg-white/20 text-cream-50",
    dark: "bg-ink-800 hover:bg-ink-700 text-cream-50",
    light: "border border-ink-900/25 hover:bg-ink-900/5 text-ink-900",
    lime: "bg-lime-500 hover:bg-lime-400 text-ink-950",
  };
  return (
    <button
      type={type}
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className={cx(
        "inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition-colors disabled:opacity-40",
        tones[tone],
        className,
      )}
    >
      {children}
    </button>
  );
}

export function Button({
  children,
  tone = "dark",
  loading,
  className,
  ...rest
}: {
  children: React.ReactNode;
  tone?: "dark" | "lime" | "light" | "ghost" | "danger";
  loading?: boolean;
} & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  const tones = {
    dark: "bg-ink-950 text-cream-50 hover:bg-ink-800",
    lime: "bg-lime-500 text-ink-950 hover:bg-lime-400",
    light: "bg-cream-50 text-ink-950 hover:bg-cream-100",
    ghost: "border border-current/30 hover:bg-white/10",
    danger: "bg-coral-400 text-ink-950 hover:brightness-105",
  };
  return (
    <button
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-full px-5 py-2.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-50",
        tones[tone],
        className,
      )}
      disabled={loading || rest.disabled}
      {...rest}
    >
      {loading ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : null}
      {children}
    </button>
  );
}

/* ---------- Approve / reject toggle (the check/cross capsule) ---------- */
export function DecisionToggle({
  onApprove,
  onReject,
  disabled,
  busy,
}: {
  onApprove: () => void;
  onReject: () => void;
  disabled?: boolean;
  busy?: "approve" | "reject" | null;
}) {
  return (
    <div className="inline-flex items-center rounded-full bg-cream-200 p-1" role="group" aria-label="Decision">
      <button
        type="button"
        onClick={onReject}
        disabled={disabled || !!busy}
        aria-label="Reject"
        className="flex h-10 w-10 items-center justify-center rounded-full text-ink-700 hover:bg-white/60 disabled:opacity-40"
      >
        {busy === "reject" ? <Loader2 className="h-4 w-4 animate-spin" /> : <X className="h-4 w-4" />}
      </button>
      <button
        type="button"
        onClick={onApprove}
        disabled={disabled || !!busy}
        aria-label="Approve"
        className="flex h-12 w-12 items-center justify-center rounded-full bg-lime-500 text-ink-950 hover:bg-lime-400 disabled:opacity-40"
      >
        {busy === "approve" ? <Loader2 className="h-5 w-5 animate-spin" /> : <Check className="h-5 w-5" />}
      </button>
    </div>
  );
}

/* ---------- Status & risk tags (Day 11) ---------- */
const STATUS_STYLES: Record<string, string> = {
  pending: "bg-amber-400/20 text-amber-400 border-amber-400/40",
  approved: "bg-lime-400/20 text-lime-400 border-lime-400/40",
  executed: "bg-lime-500 text-ink-950 border-lime-500",
  rejected: "bg-coral-400/20 text-coral-400 border-coral-400/40",
  failed: "bg-coral-400 text-ink-950 border-coral-400",
  expired: "bg-white/10 text-cream-200 border-white/20",
  cancelled: "bg-white/10 text-cream-200 border-white/20",
  // invoices / imports
  paid: "bg-lime-400/20 text-lime-400 border-lime-400/40",
  partially_paid: "bg-amber-400/20 text-amber-400 border-amber-400/40",
  overdue: "bg-coral-400/20 text-coral-400 border-coral-400/40",
  sent: "bg-white/10 text-cream-100 border-white/25",
  draft: "bg-white/10 text-cream-200 border-white/20",
  void: "bg-white/10 text-cream-200 border-white/20",
  completed: "bg-lime-400/20 text-lime-400 border-lime-400/40",
  completed_with_errors: "bg-amber-400/20 text-amber-400 border-amber-400/40",
  processing: "bg-white/10 text-cream-100 border-white/25",
  connected: "bg-lime-400/20 text-lime-400 border-lime-400/40",
  ok: "bg-lime-400/20 text-lime-400 border-lime-400/40",
  error: "bg-coral-400/20 text-coral-400 border-coral-400/40",
};

const STATUS_STYLES_LIGHT: Record<string, string> = {
  pending: "bg-amber-400/25 text-[#7a5a00] border-amber-400/60",
  approved: "bg-lime-400/30 text-[#2f5a17] border-lime-500/60",
  executed: "bg-lime-500 text-ink-950 border-lime-500",
  rejected: "bg-coral-400/20 text-[#8a2f1c] border-coral-400/60",
  failed: "bg-coral-400 text-ink-950 border-coral-400",
  paid: "bg-lime-400/30 text-[#2f5a17] border-lime-500/60",
  partially_paid: "bg-amber-400/25 text-[#7a5a00] border-amber-400/60",
  overdue: "bg-coral-400/20 text-[#8a2f1c] border-coral-400/60",
  completed: "bg-lime-400/30 text-[#2f5a17] border-lime-500/60",
  completed_with_errors: "bg-amber-400/25 text-[#7a5a00] border-amber-400/60",
  inflow: "bg-lime-400/30 text-[#2f5a17] border-lime-500/60",
  outflow: "bg-coral-400/15 text-[#8a2f1c] border-coral-400/50",
};

export function StatusTag({ status, light, className }: { status: string; light?: boolean; className?: string }) {
  const s = (status || "").toLowerCase();
  const style = light
    ? STATUS_STYLES_LIGHT[s] || "bg-ink-900/5 text-ink-800 border-ink-900/20"
    : STATUS_STYLES[s] || "bg-white/10 text-cream-100 border-white/25";
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium",
        style,
        className,
      )}
    >
      <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
      {humanize(s)}
    </span>
  );
}

export function RiskTag({ risk, light }: { risk: string; light?: boolean }) {
  const map: Record<string, string> = light
    ? {
        high: "bg-coral-400 text-ink-950",
        medium: "bg-amber-400 text-ink-950",
        low: "bg-ink-900/10 text-ink-800",
      }
    : {
        high: "bg-coral-400 text-ink-950",
        medium: "bg-amber-400 text-ink-950",
        low: "bg-white/15 text-cream-100",
      };
  return (
    <span className={cx("rounded-full px-2.5 py-0.5 text-xs font-semibold uppercase tracking-wide", map[risk] || map.low)}>
      {risk} risk
    </span>
  );
}

/* ---------- Feedback ---------- */
export function Spinner({ label = "Loading", className }: { label?: string; className?: string }) {
  return (
    <div role="status" className={cx("flex items-center gap-2 text-sm opacity-80", className)}>
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
      <span>{label}…</span>
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cx("animate-pulse rounded-2xl bg-white/10", className)} aria-hidden />;
}

export function ErrorBanner({
  message,
  onRetry,
  className,
  light,
}: {
  message: string;
  onRetry?: () => void;
  className?: string;
  light?: boolean;
}) {
  return (
    <div
      role="alert"
      className={cx(
        "flex flex-wrap items-center gap-3 rounded-2xl border px-4 py-3 text-sm",
        light ? "border-coral-400/50 bg-coral-400/10 text-[#7a2a18]" : "border-coral-400/40 bg-coral-400/15 text-cream-50",
        className,
      )}
    >
      <AlertTriangle className="h-4 w-4 shrink-0 text-coral-400" aria-hidden />
      <span className="flex-1">{message}</span>
      {onRetry ? (
        <button onClick={onRetry} className="rounded-full border border-current/30 px-3 py-1 text-xs hover:bg-white/10">
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function EmptyState({
  title,
  body,
  action,
  light,
}: {
  title: string;
  body?: string;
  action?: React.ReactNode;
  light?: boolean;
}) {
  return (
    <div className={cx("flex flex-col items-center justify-center gap-3 px-6 py-12 text-center", light ? "text-ink-800" : "")}>
      <div className="text-lg font-medium">{title}</div>
      {body ? <p className="max-w-md text-sm opacity-70">{body}</p> : null}
      {action}
    </div>
  );
}

/* ---------- Drawer ---------- */
export function Drawer({
  open,
  onClose,
  title,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label={title}>
      <button className="absolute inset-0 bg-black/50 backdrop-blur-sm" aria-label="Close panel" onClick={onClose} />
      <div className="card-ink fade-up relative m-2 flex h-[calc(100%-1rem)] w-full max-w-xl flex-col overflow-hidden sm:m-4 sm:h-[calc(100%-2rem)]">
        <div className="flex items-center justify-between gap-4 border-b border-white/10 px-6 py-5">
          <h2 className="text-lg font-medium">{title}</h2>
          <IconButton label="Close" tone="dark" onClick={onClose}>
            <X className="h-4 w-4" />
          </IconButton>
        </div>
        <div className="scroll-thin flex-1 overflow-y-auto px-6 py-5">{children}</div>
      </div>
    </div>
  );
}

/* ---------- Progress ring ---------- */
export function Ring({ pct, label, size = 120 }: { pct: number; label?: string; size?: number }) {
  const clamped = Math.max(0, Math.min(100, pct));
  const r = (size - 14) / 2;
  const c = 2 * Math.PI * r;
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={r} stroke="rgba(15,26,13,0.35)" strokeWidth={10} fill="none" strokeDasharray="4 6" />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          stroke="#0b0c0a"
          strokeWidth={12}
          fill="none"
          strokeLinecap="round"
          strokeDasharray={`${(clamped / 100) * c} ${c}`}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="num text-xl font-semibold">{Math.round(clamped)}%</span>
        {label ? <span className="text-[10px] uppercase tracking-wider opacity-70">{label}</span> : null}
      </div>
    </div>
  );
}
