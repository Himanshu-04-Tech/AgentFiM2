"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { Bell, LogOut, Menu, X } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { api } from "@/lib/api";
import { humanize, initials } from "@/lib/format";
import type { ProposalSummary } from "@/lib/types";
import { Logo } from "./Logo";
import { cx } from "./ui";

const NAV = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/records", label: "Records" },
  { href: "/imports", label: "Imports" },
  { href: "/chat", label: "AI Assistant" },
  { href: "/approvals", label: "Approvals" },
];

/** Pending-approval count shared via a window event so pages can trigger a refresh */
export const REFRESH_APPROVALS_EVENT = "agentfi:refresh-approvals";
export function refreshApprovalsBadge() {
  window.dispatchEvent(new Event(REFRESH_APPROVALS_EVENT));
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { user, logout } = useAuth();
  const [pending, setPending] = useState<number>(0);
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () =>
      api<ProposalSummary>("/action-proposals/summary")
        .then((s) => alive && setPending(s.by_status?.pending ?? 0))
        .catch(() => {});
    load();
    const t = setInterval(load, 60_000);
    window.addEventListener(REFRESH_APPROVALS_EVENT, load);
    return () => {
      alive = false;
      clearInterval(t);
      window.removeEventListener(REFRESH_APPROVALS_EVENT, load);
    };
  }, []);

  useEffect(() => setMobileOpen(false), [pathname]);

  return (
    <div className="mx-auto flex min-h-screen max-w-[1440px] flex-col px-3 py-3 sm:px-6 sm:py-6">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-full focus:bg-ink-950 focus:px-4 focus:py-2">
        Skip to content
      </a>
      <div className="shell flex flex-1 flex-col rounded-[var(--radius-shell)] p-4 sm:p-7">
        {/* ---------- Top bar ---------- */}
        <header className="flex items-center gap-3">
          <Link href="/dashboard" aria-label="AgentFi home" className="shrink-0">
            <Logo />
          </Link>

          <nav aria-label="Main" className="mx-auto hidden rounded-full bg-forest-900/25 p-1.5 lg:flex">
            {NAV.map((n) => {
              const active = pathname.startsWith(n.href);
              return (
                <Link
                  key={n.href}
                  href={n.href}
                  aria-current={active ? "page" : undefined}
                  className={cx(
                    "relative rounded-full px-5 py-2.5 text-sm transition-colors",
                    active ? "bg-ink-950 text-cream-50" : "text-cream-50/90 hover:bg-white/10",
                  )}
                >
                  {n.label}
                  {n.href === "/approvals" && pending > 0 ? (
                    <span className="ml-2 rounded-full bg-lime-500 px-1.5 text-xs font-semibold text-ink-950">{pending}</span>
                  ) : null}
                </Link>
              );
            })}
          </nav>

          <div className="ml-auto flex items-center gap-2 lg:ml-0">
            <Link
              href="/approvals"
              aria-label={`Approval queue, ${pending} pending`}
              className="relative flex h-11 w-11 items-center justify-center rounded-full bg-white/10 hover:bg-white/20"
            >
              <Bell className="h-4 w-4" />
              {pending > 0 ? (
                <span className="absolute right-2 top-2 h-2.5 w-2.5 rounded-full bg-coral-400 ring-2 ring-sage-600" />
              ) : null}
            </Link>
            <div className="hidden items-center gap-3 rounded-full bg-white/10 py-1.5 pl-1.5 pr-2 sm:flex">
              <div className="flex h-9 w-9 items-center justify-center rounded-full bg-cream-50 text-sm font-semibold text-ink-950">
                {initials(user?.full_name, user?.email)}
              </div>
              <div className="leading-tight">
                <div className="max-w-[140px] truncate text-sm font-medium">{user?.full_name || user?.email}</div>
                <div className="text-xs opacity-70">{humanize(user?.role)}</div>
              </div>
              <button
                onClick={logout}
                aria-label="Log out"
                title="Log out"
                className="ml-1 flex h-9 w-9 items-center justify-center rounded-full hover:bg-white/15"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
            <button
              className="flex h-11 w-11 items-center justify-center rounded-full bg-white/10 lg:hidden"
              aria-label={mobileOpen ? "Close menu" : "Open menu"}
              aria-expanded={mobileOpen}
              onClick={() => setMobileOpen((v) => !v)}
            >
              {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
            </button>
          </div>
        </header>

        {/* ---------- Mobile nav ---------- */}
        {mobileOpen ? (
          <nav aria-label="Main mobile" className="fade-up mt-4 grid gap-1 rounded-3xl bg-forest-900/40 p-2 lg:hidden">
            {NAV.map((n) => (
              <Link
                key={n.href}
                href={n.href}
                aria-current={pathname.startsWith(n.href) ? "page" : undefined}
                className={cx(
                  "rounded-full px-5 py-3 text-sm",
                  pathname.startsWith(n.href) ? "bg-ink-950" : "hover:bg-white/10",
                )}
              >
                {n.label}
                {n.href === "/approvals" && pending > 0 ? ` (${pending})` : ""}
              </Link>
            ))}
            <button onClick={logout} className="rounded-full px-5 py-3 text-left text-sm hover:bg-white/10 sm:hidden">
              Log out
            </button>
          </nav>
        ) : null}

        <main id="main" className="mt-6 flex flex-1 flex-col sm:mt-8">
          {children}
        </main>
      </div>
      <footer className="px-4 pt-4 text-xs text-cream-50/50">AgentFi · AI finance operations for SMEs</footer>
    </div>
  );
}
