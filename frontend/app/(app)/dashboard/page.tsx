"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { ArrowDownRight, ArrowUpRight, Landmark, MessageSquareText, RefreshCw, Upload } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { useAuth } from "@/lib/auth";
import { formatDate, formatMoney, humanize, timeAgo, toNumber } from "@/lib/format";
import type {
  FinancialSummary,
  IntegrationStatus,
  PeriodPreset,
  ProposalListItem,
  SyncResult,
  TransactionPage,
} from "@/lib/types";
import {
  BigNumber,
  Button,
  DecisionToggle,
  EmptyState,
  ErrorBanner,
  Pill,
  RiskTag,
  Ring,
  Skeleton,
  Stat,
  StatusTag,
} from "@/components/ui";
import { CashFlowChart, CategoryBars, type FlowPoint } from "@/components/charts";
import { refreshApprovalsBadge } from "@/components/AppShell";

const PERIODS: { id: PeriodPreset; label: string }[] = [
  { id: "last_30_days", label: "Last 30 days" },
  { id: "this_month", label: "This month" },
  { id: "last_month", label: "Last month" },
  { id: "this_quarter", label: "Quarter" },
  { id: "ytd", label: "Year to date" },
  { id: "this_fy", label: "This FY" },
];

export default function DashboardPage() {
  const { canDecide } = useAuth();
  const [period, setPeriod] = useState<PeriodPreset>("last_30_days");

  const summary = useApi(
    () => api<FinancialSummary>("/financial-summary", { query: { period, compare_previous: true } }),
    [period],
  );
  const s = summary.data;
  const currency = s?.business.currency || "INR";
  const noData = s?.meta.warnings?.includes("no_data");
  const outsideCoverage = s?.meta.warnings?.includes("period_outside_data_coverage");

  // Transactions in the period, only to draw the daily trend line.
  const txns = useApi(
    () =>
      api<TransactionPage>("/transactions", {
        query: {
          date_from: s!.period.date_from,
          date_to: s!.period.date_to,
          limit: 200,
          sort_by: "transaction_date",
          sort_order: "asc",
        },
      }),
    [s?.period.date_from, s?.period.date_to],
    !!s && !noData,
  );

  const flow: FlowPoint[] = useMemo(() => {
    if (!txns.data) return [];
    const byDay = new Map<string, FlowPoint>();
    for (const t of txns.data.items) {
      const d = t.transaction_date.slice(0, 10);
      const p = byDay.get(d) || { date: d, label: formatDate(d, { year: undefined }), inflow: 0, outflow: 0 };
      if (t.transaction_type === "inflow") p.inflow += toNumber(t.amount);
      else p.outflow += toNumber(t.amount);
      byDay.set(d, p);
    }
    return [...byDay.values()].sort((a, b) => a.date.localeCompare(b.date));
  }, [txns.data]);

  const inflow = toNumber(s?.kpis?.total_inflow);
  const outflow = toNumber(s?.kpis?.total_outflow);
  const spendRatio = inflow > 0 ? (outflow / inflow) * 100 : 0;
  const changePct = s?.comparison?.net_cash_flow_change_pct;

  return (
    <div className="flex flex-col gap-8">
      {/* ---------- Hero row ---------- */}
      <section className="flex flex-col gap-8 xl:flex-row xl:items-center">
        <div className="flex items-center gap-6">
          <div>
            <p className="text-sm opacity-75">{s?.business.name || "Your business"}</p>
            <h1 className="text-5xl font-semibold leading-[1.02] sm:text-6xl">
              Cash
              <br />
              Overview
            </h1>
          </div>
          {s && !noData ? <Ring pct={spendRatio} label="spend" /> : null}
        </div>

        <div className="grid flex-1 grid-cols-1 gap-6 sm:grid-cols-3 xl:pl-6">
          {summary.loading && !s ? (
            [0, 1, 2].map((i) => <Skeleton key={i} className="h-24" />)
          ) : (
            <>
              <Stat label="Cash balance" hint={`${s?.cash?.accounts?.length ?? 0} accounts`}>
                <BigNumber value={s?.cash?.total_cash_balance} currency={currency} />
              </Stat>
              <Stat
                label="Net cash flow"
                hint={
                  changePct != null ? (
                    <span className="inline-flex items-center gap-1">
                      {toNumber(changePct) >= 0 ? <ArrowUpRight className="h-3 w-3" /> : <ArrowDownRight className="h-3 w-3" />}
                      {changePct}% vs previous period
                    </span>
                  ) : (
                    s?.period.label && humanize(s.period.label)
                  )
                }
              >
                <BigNumber value={s?.kpis?.net_cash_flow} currency={currency} />
              </Stat>
              <Stat label="Total outflow" hint={`${s?.kpis?.transaction_count ?? 0} transactions`}>
                <BigNumber value={s?.kpis?.total_outflow} currency={currency} />
              </Stat>
            </>
          )}
        </div>
      </section>

      {/* ---------- Period pills + actions ---------- */}
      <section className="flex flex-wrap items-center gap-2">
        <div className="scroll-thin -mx-1 flex gap-2 overflow-x-auto px-1 pb-1" role="group" aria-label="Period">
          {PERIODS.map((p) => (
            <Pill key={p.id} size="lg" active={period === p.id} onClick={() => setPeriod(p.id)}>
              {p.label}
            </Pill>
          ))}
        </div>
        <div className="ml-auto flex gap-2">
          <Link href="/imports" aria-label="Upload CSV" title="Upload CSV" className="flex h-11 w-11 items-center justify-center rounded-full bg-white/10 hover:bg-white/20">
            <Upload className="h-4 w-4" />
          </Link>
          <Link href="/chat" aria-label="Ask AgentFi" title="Ask AgentFi" className="flex h-11 w-11 items-center justify-center rounded-full bg-white/10 hover:bg-white/20">
            <MessageSquareText className="h-4 w-4" />
          </Link>
        </div>
      </section>

      {summary.error ? <ErrorBanner message={summary.error.message} onRetry={summary.reload} /> : null}
      {outsideCoverage ? (
        <div className="rounded-2xl bg-forest-900/30 px-4 py-3 text-sm">
          No records fall in this period. Try a different period — your data covers other dates.
        </div>
      ) : null}

      {noData ? (
        <div className="card-ink">
          <EmptyState
            title="No financial data yet"
            body="Upload a bank statement, invoice export or expense register to see your KPIs, or sync the demo bank feed."
            action={
              <div className="flex flex-wrap justify-center gap-2">
                <Link href="/imports">
                  <Button tone="lime">
                    <Upload className="h-4 w-4" /> Upload CSV
                  </Button>
                </Link>
                {canDecide ? <SyncBankButton onDone={summary.reload} /> : null}
              </div>
            }
          />
        </div>
      ) : (
        <section className="grid gap-5 xl:grid-cols-[1fr_360px]">
          {/* ---------- Main ink card ---------- */}
          <div className="card-ink flex flex-col gap-6 p-5 sm:p-7">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-lg font-medium">Cash flow</h2>
                <p className="text-sm opacity-60">
                  {s ? `${formatDate(s.period.date_from)} – ${formatDate(s.period.date_to)}` : "—"}
                </p>
              </div>
              <div className="flex items-center gap-4 text-xs opacity-80">
                <span className="inline-flex items-center gap-2">
                  <span className="h-2 w-4 rounded-full bg-lime-400" /> Inflow
                </span>
                <span className="inline-flex items-center gap-2">
                  <span className="h-0.5 w-4 border-t-2 border-dashed border-cream-100" /> Outflow
                </span>
              </div>
            </div>

            {txns.loading && !txns.data ? (
              <Skeleton className="h-56" />
            ) : flow.length ? (
              <CashFlowChart data={flow} currency={currency} />
            ) : (
              <div className="flex h-56 items-center justify-center text-sm opacity-60">No transactions in this period</div>
            )}

            {/* three inner panels */}
            <div className="grid gap-4 md:grid-cols-3">
              <div className="card-ink-inner p-5">
                <div className="mb-4 text-sm font-medium">Receivables</div>
                <div className="text-xs opacity-60">Outstanding</div>
                <BigNumber value={s?.receivables?.total_outstanding} currency={currency} size="md" />
                <div className="mt-4 flex flex-wrap gap-2">
                  <span className="rounded-full border border-white/20 px-3 py-1 text-xs">
                    {s?.receivables?.open_invoice_count ?? 0} open
                  </span>
                  <span className="rounded-full bg-coral-400/20 px-3 py-1 text-xs text-coral-400">
                    {s?.receivables?.overdue_count ?? 0} overdue · {formatMoney(s?.receivables?.overdue_amount, currency, 0)}
                  </span>
                </div>
                <Link href="/records?tab=invoices&overdue=1" className="mt-4 inline-block text-xs text-lime-400 hover:underline">
                  View overdue invoices →
                </Link>
              </div>

              <div className="rounded-3xl bg-sage-600 p-5">
                <div className="mb-1 text-sm font-medium">Top expense categories</div>
                {s?.expenses?.top_categories?.length ? (
                  <>
                    <CategoryBars
                      currency={currency}
                      data={s.expenses.top_categories.slice(0, 3).map((c) => ({ category: c.category, amount: toNumber(c.amount) }))}
                    />
                    <div className="mt-2 grid grid-cols-3 gap-1">
                      {s.expenses.top_categories.slice(0, 3).map((c, i) => (
                        <span
                          key={c.category}
                          className={`truncate rounded-full border px-2 py-1 text-center text-[11px] ${i === 1 ? "border-ink-950 bg-ink-950" : "border-white/30"}`}
                          title={`${c.category} · ${c.share_pct}%`}
                        >
                          {c.category}
                        </span>
                      ))}
                    </div>
                  </>
                ) : (
                  <p className="mt-6 text-sm opacity-70">No expenses in this period.</p>
                )}
              </div>

              <div className="card-ink-inner p-5">
                <div className="mb-4 text-sm font-medium">Accounts</div>
                <ul className="grid gap-3">
                  {(s?.cash?.accounts || []).slice(0, 4).map((a) => (
                    <li key={a.id} className="flex items-center justify-between gap-3">
                      <span className="flex min-w-0 items-center gap-2">
                        <Landmark className="h-4 w-4 shrink-0 opacity-60" />
                        <span className="truncate text-sm">{a.name}</span>
                      </span>
                      <span className="num text-sm">{formatMoney(a.current_balance, currency, 0)}</span>
                    </li>
                  ))}
                  {!s?.cash?.accounts?.length ? <li className="text-sm opacity-60">No accounts yet.</li> : null}
                </ul>
              </div>
            </div>

            {/* bottom stat strip */}
            <div className="grid grid-cols-2 gap-6 border-t border-white/10 pt-6 lg:grid-cols-4">
              <Stat label="Total inflow">
                <BigNumber value={s?.kpis?.total_inflow} currency={currency} size="md" />
              </Stat>
              <Stat label="Expenses booked">
                <BigNumber value={s?.kpis?.total_expenses} currency={currency} size="md" />
              </Stat>
              <Stat label="Transactions">
                <BigNumber value={s?.kpis?.transaction_count} currency={null} size="md" />
              </Stat>
              <Stat label="Overdue invoices">
                <BigNumber value={s?.receivables?.overdue_count} currency={null} size="md" />
              </Stat>
            </div>
          </div>

          {/* ---------- Right column ---------- */}
          <div className="flex flex-col gap-5">
            <PendingApprovals />
            <BankFeedCard onSynced={summary.reload} />
          </div>
        </section>
      )}
    </div>
  );
}

/* ================= Pending approvals mini-queue ================= */
function PendingApprovals() {
  const { canDecide } = useAuth();
  const list = useApi(() =>
    api<{ items: ProposalListItem[]; total: number }>("/action-proposals", { query: { status: ["pending"], limit: 2 } }),
  );
  const [busy, setBusy] = useState<{ id: string; kind: "approve" | "reject" } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function decide(id: string, kind: "approve" | "reject") {
    setBusy({ id, kind });
    setErr(null);
    try {
      await api(`/action-proposals/${id}/${kind}`, { method: "POST", body: {} });
      list.reload();
      refreshApprovalsBadge();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Action failed");
      list.reload();
    } finally {
      setBusy(null);
    }
  }

  const items = list.data?.items || [];
  return (
    <>
      {items.map((p) => (
        <article key={p.id} className="card-cream fade-up flex flex-col gap-4 p-6">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <RiskTag risk={p.risk_level} light />
              <h3 className="mt-3 line-clamp-2 font-semibold leading-snug">{p.title}</h3>
            </div>
            <Link href={`/approvals?id=${p.id}`} className="shrink-0 rounded-full border border-ink-900/25 px-3 py-1.5 text-xs hover:bg-ink-900/5">
              Details
            </Link>
          </div>
          <p className="line-clamp-2 text-sm text-ink-800/80">{p.rationale}</p>
          <div className="flex items-center justify-between gap-3">
            <div className="text-xs text-ink-800/70">
              {humanize(p.created_by_agent)} · {timeAgo(p.created_at)}
            </div>
            {canDecide ? (
              <DecisionToggle
                onApprove={() => decide(p.id, "approve")}
                onReject={() => decide(p.id, "reject")}
                busy={busy?.id === p.id ? busy.kind : null}
              />
            ) : (
              <StatusTag status={p.status} light />
            )}
          </div>
        </article>
      ))}
      {!list.loading && items.length === 0 ? (
        <div className="card-cream p-6">
          <div className="text-sm text-ink-800/70">Approval queue</div>
          <div className="mt-2 text-2xl font-semibold">All clear</div>
          <p className="mt-2 text-sm text-ink-800/70">
            No pending actions. Ask the assistant about overdue invoices and it will draft reminders for review.
          </p>
        </div>
      ) : null}
      {err ? <ErrorBanner message={err} light /> : null}
    </>
  );
}

/* ================= Mock bank feed (Day 11) ================= */
function BankFeedCard({ onSynced }: { onSynced: () => void }) {
  const { canDecide } = useAuth();
  const status = useApi(() => api<IntegrationStatus[] | { items: IntegrationStatus[] }>("/integrations/status"));
  const list = Array.isArray(status.data) ? status.data : status.data?.items || [];
  const bank = list.find((i) => i.provider.includes("bank")) || list[0];

  return (
    <article className="card-cream flex flex-col gap-4 p-6">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-white">
            <Landmark className="h-5 w-5" />
          </div>
          <div className="leading-tight">
            <div className="font-semibold">Bank feed</div>
            <div className="text-xs text-ink-800/70">{bank ? humanize(bank.provider) : "Mock bank"}</div>
          </div>
        </div>
        {bank ? <StatusTag status={bank.status} light /> : null}
      </div>
      <div className="text-sm text-ink-800/80">
        {bank?.last_synced_at ? `Last synced ${timeAgo(bank.last_synced_at)}` : "Not synced yet"}
        {bank?.account_count ? ` · ${bank.account_count} accounts` : ""}
        {bank?.last_error_code ? <span className="block text-[#8a2f1c]">Last error: {bank.last_error_code}</span> : null}
      </div>
      {canDecide ? (
        <SyncBankButton
          light
          onDone={() => {
            status.reload();
            onSynced();
          }}
        />
      ) : (
        <p className="text-xs text-ink-800/60">Only owners and admins can sync.</p>
      )}
    </article>
  );
}

function SyncBankButton({ onDone, light }: { onDone: () => void; light?: boolean }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SyncResult | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function sync() {
    setBusy(true);
    setErr(null);
    setResult(null);
    try {
      const r = await api<SyncResult>("/integrations/mock-bank/sync", { body: { days_back: 30 } });
      setResult(r);
      onDone();
    } catch (e) {
      const ae = e as ApiError;
      setErr(ae.code === "SYNC_IN_PROGRESS" ? "A sync is already running — try again in a moment." : ae.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-3">
      <Button tone={light ? "dark" : "light"} onClick={sync} loading={busy}>
        {!busy ? <RefreshCw className="h-4 w-4" /> : null} Sync bank
      </Button>
      {result ? (
        <div className={`grid grid-cols-4 gap-2 text-center text-xs ${light ? "text-ink-900" : ""}`} aria-live="polite">
          {(["fetched", "inserted", "duplicates", "errors"] as const).map((k) => (
            <div key={k} className={`rounded-2xl py-2 ${light ? "bg-cream-200" : "bg-white/10"}`}>
              <div className="num text-lg font-semibold">{result.totals[k]}</div>
              <div className="opacity-70">{humanize(k)}</div>
            </div>
          ))}
        </div>
      ) : null}
      {err ? <ErrorBanner message={err} light={light} /> : null}
    </div>
  );
}

