"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Bot, CheckCircle2, CircleDashed, Clock, Play, ShieldCheck, XCircle } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { useAuth } from "@/lib/auth";
import { formatDateTime, humanize, timeAgo } from "@/lib/format";
import type { ProposalDetail, ProposalListItem, ProposalStatus, ProposalSummary, Page } from "@/lib/types";
import {
  BigNumber,
  Button,
  DecisionToggle,
  Drawer,
  EmptyState,
  ErrorBanner,
  Pill,
  RiskTag,
  Skeleton,
  Stat,
  StatusTag,
  cx,
} from "@/components/ui";
import { refreshApprovalsBadge } from "@/components/AppShell";

const FILTERS: { id: "all" | ProposalStatus; label: string }[] = [
  { id: "pending", label: "Pending" },
  { id: "approved", label: "Approved" },
  { id: "executed", label: "Executed" },
  { id: "rejected", label: "Rejected" },
  { id: "all", label: "All" },
];

function ApprovalsInner() {
  const { canDecide, user } = useAuth();
  const params = useSearchParams();
  const router = useRouter();
  const [filter, setFilter] = useState<"all" | ProposalStatus>("pending");
  const [risk, setRisk] = useState<string>("");
  const selectedId = params.get("id");

  const summary = useApi(() => api<ProposalSummary>("/action-proposals/summary"));
  const list = useApi(
    () =>
      api<Page<ProposalListItem>>("/action-proposals", {
        query: {
          status: filter === "all" ? undefined : [filter],
          risk_level: risk ? [risk] : undefined,
          limit: 50,
        },
      }),
    [filter, risk],
  );

  const [busy, setBusy] = useState<{ id: string; kind: "approve" | "reject" } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const refreshAll = () => {
    list.reload();
    summary.reload();
    refreshApprovalsBadge();
  };

  async function decide(id: string, kind: "approve" | "reject") {
    setBusy({ id, kind });
    setErr(null);
    try {
      await api(`/action-proposals/${id}/${kind}`, { method: "POST", body: {} });
    } catch (e) {
      setErr((e as ApiError).message);
    } finally {
      setBusy(null);
      refreshAll();
    }
  }

  const open = (id: string | null) => router.replace(id ? `/approvals?id=${id}` : "/approvals");
  const by = summary.data?.by_status || {};
  const pr = summary.data?.pending_by_risk || {};

  return (
    <div className="flex flex-col gap-8">
      {/* ---------- Hero ---------- */}
      <section className="flex flex-col gap-8 xl:flex-row xl:items-end">
        <div>
          <p className="text-sm opacity-75">Human-in-the-loop</p>
          <h1 className="text-5xl font-semibold leading-[1.02] sm:text-6xl">
            Approval
            <br />
            Queue
          </h1>
        </div>
        <div className="grid flex-1 grid-cols-2 gap-6 sm:grid-cols-4 xl:pl-10">
          {summary.loading && !summary.data ? (
            [0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-20" />)
          ) : (
            <>
              <Stat
                label="Pending review"
                hint={
                  <span className="flex gap-2">
                    <span className="text-coral-400">{pr.high ?? 0} high</span>
                    <span className="text-amber-400">{pr.medium ?? 0} med</span>
                    <span>{pr.low ?? 0} low</span>
                  </span>
                }
              >
                <BigNumber value={by.pending ?? 0} currency={null} />
              </Stat>
              <Stat label="Approved">
                <BigNumber value={by.approved ?? 0} currency={null} />
              </Stat>
              <Stat label="Executed">
                <BigNumber value={by.executed ?? 0} currency={null} />
              </Stat>
              <Stat label="Rejected">
                <BigNumber value={by.rejected ?? 0} currency={null} />
              </Stat>
            </>
          )}
        </div>
      </section>

      {/* ---------- Filters ---------- */}
      <section className="flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap gap-2" role="group" aria-label="Status filter">
          {FILTERS.map((f) => (
            <Pill key={f.id} size="lg" active={filter === f.id} onClick={() => setFilter(f.id)}>
              {f.label}
            </Pill>
          ))}
        </div>
        <div className="ml-auto flex gap-2" role="group" aria-label="Risk filter">
          {["", "high", "medium", "low"].map((r) => (
            <Pill key={r || "any"} size="sm" active={risk === r} onClick={() => setRisk(r)}>
              {r ? humanize(r) : "Any risk"}
            </Pill>
          ))}
        </div>
      </section>

      {!canDecide ? (
        <div className="rounded-2xl bg-forest-900/30 px-4 py-3 text-sm">
          You have viewer access — you can review proposals, and cancel ones you requested. Owners and admins approve and execute.
        </div>
      ) : null}
      {err ? <ErrorBanner message={err} /> : null}
      {list.error ? <ErrorBanner message={list.error.message} onRetry={list.reload} /> : null}

      {/* ---------- Cards ---------- */}
      <section className="grid gap-5 md:grid-cols-2 2xl:grid-cols-3">
        {list.loading && !list.data
          ? [0, 1, 2].map((i) => <Skeleton key={i} className="h-60 rounded-[2rem]" />)
          : (list.data?.items || []).map((p) => (
              <article key={p.id} className="card-cream fade-up flex flex-col gap-4 p-6">
                <div className="flex flex-wrap items-center gap-2">
                  <RiskTag risk={p.risk_level} light />
                  <StatusTag status={p.status} light />
                  <span className="ml-auto text-xs text-ink-800/60">{timeAgo(p.created_at)}</span>
                </div>
                <div>
                  <div className="text-xs uppercase tracking-wide text-ink-800/60">{humanize(p.action_type)}</div>
                  <h2 className="mt-1 text-lg font-semibold leading-snug">{p.title}</h2>
                </div>
                <p className="line-clamp-3 text-sm text-ink-800/80">{p.rationale}</p>
                <div className="mt-auto flex items-center justify-between gap-3 pt-2">
                  <div className="flex flex-col gap-1 text-xs text-ink-800/70">
                    <span className="inline-flex items-center gap-1">
                      <Bot className="h-3.5 w-3.5" /> {humanize(p.created_by_agent)}
                    </span>
                    {p.status === "pending" ? (
                      <span className="inline-flex items-center gap-1">
                        <Clock className="h-3.5 w-3.5" /> Expires {formatDateTime(p.expires_at)}
                      </span>
                    ) : null}
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => open(p.id)}
                      className="rounded-full border border-ink-900/25 px-4 py-2 text-xs font-medium hover:bg-ink-900/5"
                    >
                      Review
                    </button>
                    {canDecide && p.status === "pending" ? (
                      <DecisionToggle
                        onApprove={() => decide(p.id, "approve")}
                        onReject={() => decide(p.id, "reject")}
                        busy={busy?.id === p.id ? busy.kind : null}
                      />
                    ) : null}
                  </div>
                </div>
              </article>
            ))}
      </section>
      {!list.loading && list.data && list.data.items.length === 0 ? (
        <div className="card-sage">
          <EmptyState
            title={filter === "pending" ? "Nothing waiting for review" : "No proposals here"}
            body="When an agent recommends an action — like a payment reminder for an overdue invoice — it lands here for a human decision."
          />
        </div>
      ) : null}

      <Drawer open={!!selectedId} onClose={() => open(null)} title="Proposal review">
        {selectedId ? (
          <ProposalDrawer
            id={selectedId}
            canDecide={canDecide}
            currentUserId={user?.id}
            onChanged={refreshAll}
          />
        ) : null}
      </Drawer>
    </div>
  );
}

export default function ApprovalsPage() {
  return (
    <Suspense>
      <ApprovalsInner />
    </Suspense>
  );
}

/* ====================== Detail drawer ====================== */
function ProposalDrawer({
  id,
  canDecide,
  currentUserId,
  onChanged,
}: {
  id: string;
  canDecide: boolean;
  currentUserId?: string;
  onChanged: () => void;
}) {
  const res = useApi(() => api<ProposalDetail>(`/action-proposals/${id}`), [id]);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => setNote(""), [id]);

  async function act(kind: "approve" | "reject" | "cancel" | "execute") {
    setBusy(kind);
    setErr(null);
    try {
      const updated = await api<ProposalDetail>(`/action-proposals/${id}/${kind}`, {
        method: "POST",
        body: kind === "execute" ? undefined : { note: note || null },
      });
      res.setData((prev) => (prev ? { ...prev, ...updated } : updated));
      res.reload();
      onChanged();
    } catch (e) {
      const ae = e as ApiError;
      if (["INVALID_TRANSITION", "PROPOSAL_EXPIRED", "PAYLOAD_TAMPERED"].includes(ae.code)) res.reload();
      if (ae.code === "PROPOSAL_NOT_FOUND") onChanged();
      setErr(ae.message);
    } finally {
      setBusy(null);
    }
  }

  if (res.loading && !res.data) return <Skeleton className="h-64" />;
  if (res.error) return <ErrorBanner message={res.error.message} onRetry={res.reload} />;
  const p = res.data!;
  const pending = p.status === "pending";
  const canCancel = pending && (canDecide || p.requested_by === currentUserId);
  const ver = p.verification;

  return (
    <div className="grid gap-6">
      <div className="flex flex-wrap items-center gap-2">
        <RiskTag risk={p.risk_level} />
        <StatusTag status={p.status} />
        <span className="text-xs opacity-60">{humanize(p.action_type)}</span>
      </div>
      <div>
        <h3 className="text-2xl font-semibold leading-snug">{p.title}</h3>
        <p className="mt-3 text-sm leading-relaxed opacity-80">{p.rationale}</p>
      </div>

      {/* verification */}
      {ver ? (
        <section className={cx("rounded-3xl p-4", ver.status === "verified" ? "bg-lime-400/10" : "bg-amber-400/10")}>
          <h4 className="mb-3 flex items-center gap-2 text-sm font-medium">
            <ShieldCheck className={cx("h-4 w-4", ver.status === "verified" ? "text-lime-400" : "text-amber-400")} />
            {ver.status === "verified" ? "Figures verified against the finance engine" : "Some figures are unverified"}
          </h4>
          <ul className="grid gap-2 text-sm">
            {(ver.checks || []).map((c) => (
              <li key={c.name} className="flex gap-2">
                {c.passed ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-lime-400" /> : <CircleDashed className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />}
                <span>
                  <span className="font-medium">{humanize(c.name)}</span>
                  <span className="opacity-70"> — {c.detail}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {/* execution result */}
      {p.execution_result ? (
        <section className="rounded-3xl bg-ink-800 p-4 text-sm">
          <h4 className="mb-2 font-medium">
            {p.execution_result.mode === "dry_run"
              ? "Dry-run preview — no email sent"
              : p.execution_result.mode === "email_recorded_not_sent"
                ? "Email recorded in outbox (not sent)"
                : p.execution_result.mode === "email_sent_smtp"
                  ? "Email sent"
                  : "Executed"}
          </h4>
          {p.execution_result.would_do ? <p className="opacity-80">{p.execution_result.would_do}</p> : null}
          {p.execution_result.sent_at ? <p className="mt-1 text-xs opacity-60">Sent {formatDateTime(p.execution_result.sent_at)}</p> : null}
        </section>
      ) : null}
      {p.error_message ? <ErrorBanner message={p.error_message} /> : null}

      {/* payload */}
      <section>
        <h4 className="mb-2 text-sm font-medium">Payload</h4>
        <dl className="grid gap-2 rounded-3xl bg-ink-800 p-4 text-sm">
          {Object.entries(p.payload || {}).map(([k, v]) => (
            <div key={k} className="grid grid-cols-[140px_1fr] gap-3">
              <dt className="opacity-60">{humanize(k)}</dt>
              <dd className="break-words">{typeof v === "object" ? <pre className="whitespace-pre-wrap text-xs">{JSON.stringify(v, null, 2)}</pre> : String(v)}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-2 truncate text-[11px] opacity-40" title={p.payload_sha256}>
          sha256 {p.payload_sha256}
        </p>
      </section>

      {/* timeline */}
      {p.timeline?.length ? (
        <section>
          <h4 className="mb-3 text-sm font-medium">Audit timeline</h4>
          <ol className="relative grid gap-4 border-l border-white/15 pl-5">
            {p.timeline.map((t) => (
              <li key={t.id} className="relative text-sm">
                <span className="absolute -left-[25px] top-1.5 h-2.5 w-2.5 rounded-full bg-lime-400" aria-hidden />
                <div className="font-medium">{humanize(t.event_type.replace(/^proposal\./, ""))}</div>
                <div className="text-xs opacity-60">
                  {humanize(t.actor_type)} · {formatDateTime(t.created_at)}
                </div>
              </li>
            ))}
          </ol>
        </section>
      ) : null}

      {p.decision_note ? (
        <p className="rounded-2xl bg-white/5 p-3 text-sm">
          <span className="opacity-60">Decision note: </span>
          {p.decision_note}
        </p>
      ) : null}

      {err ? <ErrorBanner message={err} /> : null}

      {/* actions */}
      {pending && (canDecide || canCancel) ? (
        <section className="grid gap-3 border-t border-white/10 pt-5">
          <label htmlFor="note" className="text-sm opacity-80">
            Note (optional)
          </label>
          <textarea
            id="note"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            rows={2}
            maxLength={500}
            className="rounded-2xl border border-white/15 bg-ink-800 px-4 py-3 text-sm focus:border-lime-400 focus:outline-none"
            placeholder="Why are you approving or rejecting this?"
          />
          <div className="flex flex-wrap gap-2">
            {canDecide ? (
              <>
                <Button tone="lime" loading={busy === "approve"} onClick={() => act("approve")}>
                  <CheckCircle2 className="h-4 w-4" /> Approve
                </Button>
                <Button tone="danger" loading={busy === "reject"} onClick={() => act("reject")}>
                  <XCircle className="h-4 w-4" /> Reject
                </Button>
              </>
            ) : null}
            {canCancel ? (
              <Button tone="ghost" loading={busy === "cancel"} onClick={() => act("cancel")}>
                Cancel proposal
              </Button>
            ) : null}
          </div>
        </section>
      ) : null}

      {canDecide && p.status === "approved" ? (
        <section className="grid gap-2 border-t border-white/10 pt-5">
          <Button tone="lime" loading={busy === "execute"} onClick={() => act("execute")}>
            <Play className="h-4 w-4" /> Execute action
          </Button>
          <p className="text-xs opacity-60">Runs in dry-run mode unless the server has live execution enabled.</p>
        </section>
      ) : null}
    </div>
  );
}
