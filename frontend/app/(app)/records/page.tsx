"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Search, Upload } from "lucide-react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { formatDate, formatMoney, humanize } from "@/lib/format";
import type { Expense, ExpensePage, Invoice, Page, TransactionPage, Transaction } from "@/lib/types";
import { BigNumber, EmptyState, ErrorBanner, Pill, Stat, StatusTag, cx } from "@/components/ui";
import { DataTable, Pagination, type Column } from "@/components/DataTable";

type Tab = "transactions" | "invoices" | "expenses";
const LIMIT = 25;

function useDebounced<T>(v: T, ms = 350) {
  const [d, setD] = useState(v);
  useEffect(() => {
    const t = setTimeout(() => setD(v), ms);
    return () => clearTimeout(t);
  }, [v, ms]);
  return d;
}

function RecordsInner() {
  const params = useSearchParams();
  const router = useRouter();
  const tab = (params.get("tab") as Tab) || "transactions";

  const setTab = (t: Tab) => router.replace(`/records?tab=${t}`);

  return (
    <div className="flex flex-col gap-8">
      <section className="flex flex-wrap items-end justify-between gap-6">
        <div>
          <p className="text-sm opacity-75">Normalized financial records</p>
          <h1 className="text-5xl font-semibold leading-[1.02] sm:text-6xl">Records</h1>
        </div>
        <Link href="/imports" className="inline-flex items-center gap-2 rounded-full bg-ink-950 px-5 py-3 text-sm hover:bg-ink-800">
          <Upload className="h-4 w-4" /> Import CSV
        </Link>
      </section>

      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Record type">
        {(["transactions", "invoices", "expenses"] as Tab[]).map((t) => (
          <Pill key={t} size="lg" active={tab === t} onClick={() => setTab(t)} role="tab" aria-selected={tab === t}>
            {humanize(t)}
          </Pill>
        ))}
      </div>

      {tab === "transactions" ? <TransactionsTable /> : null}
      {tab === "invoices" ? <InvoicesTable initialOverdue={params.get("overdue") === "1"} /> : null}
      {tab === "expenses" ? <ExpensesTable /> : null}
    </div>
  );
}

export default function RecordsPage() {
  return (
    <Suspense>
      <RecordsInner />
    </Suspense>
  );
}

/* ---------------- shared bits ---------------- */
function SearchBox({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <label className="relative flex min-w-[220px] flex-1 items-center">
      <span className="sr-only">{placeholder}</span>
      <Search className="pointer-events-none absolute left-4 h-4 w-4 text-ink-800/50" aria-hidden />
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="w-full rounded-full border border-ink-900/15 bg-white py-2.5 pl-11 pr-4 text-sm text-ink-900 placeholder:text-ink-800/50 focus:border-ink-900/40 focus:outline-none"
      />
    </label>
  );
}

function TableCard({ children, toolbar }: { children: React.ReactNode; toolbar: React.ReactNode }) {
  return (
    <div className="card-cream p-4 sm:p-6">
      <div className="mb-4 flex flex-wrap items-center gap-2">{toolbar}</div>
      {children}
    </div>
  );
}

const Mono = ({ children }: { children: React.ReactNode }) => <span className="whitespace-nowrap">{children}</span>;

/* ---------------- Transactions ---------------- */
function TransactionsTable() {
  const [q, setQ] = useState("");
  const [type, setType] = useState<"" | "inflow" | "outflow">("");
  const [offset, setOffset] = useState(0);
  const dq = useDebounced(q);
  useEffect(() => setOffset(0), [dq, type]);

  const res = useApi(
    () =>
      api<TransactionPage>("/transactions", {
        query: { q: dq, transaction_type: type, limit: LIMIT, offset, include_totals: true },
      }),
    [dq, type, offset],
  );
  const d = res.data;
  const cur = d?.items[0]?.currency || "INR";

  const cols: Column<Transaction>[] = [
    { key: "date", header: "Date", render: (r) => <Mono>{formatDate(r.transaction_date)}</Mono> },
    {
      key: "desc",
      header: "Description",
      render: (r) => (
        <div className="min-w-0">
          <div className="max-w-[320px] truncate font-medium">{r.description || r.counterparty || "—"}</div>
          {r.reference ? <div className="text-xs text-ink-800/60">{r.reference}</div> : null}
        </div>
      ),
    },
    { key: "cat", header: "Category", render: (r) => r.category || <span className="opacity-40">—</span>, hideBelow: "md" },
    { key: "cp", header: "Counterparty", render: (r) => r.counterparty || "—", hideBelow: "lg" },
    { key: "type", header: "Type", render: (r) => <StatusTag status={r.transaction_type} light /> },
    {
      key: "amt",
      header: "Amount",
      align: "right",
      render: (r) => (
        <span className={r.transaction_type === "inflow" ? "text-[#2f5a17]" : ""}>
          {r.transaction_type === "inflow" ? "+" : "−"}
          {formatMoney(r.amount, r.currency)}
        </span>
      ),
    },
  ];

  return (
    <>
      {d?.totals ? (
        <div className="grid grid-cols-1 gap-6 sm:grid-cols-3">
          <Stat label="Inflow (filtered)">
            <BigNumber value={d.totals.inflow_total} currency={cur} size="lg" />
          </Stat>
          <Stat label="Outflow (filtered)">
            <BigNumber value={d.totals.outflow_total} currency={cur} size="lg" />
          </Stat>
          <Stat label="Net">
            <BigNumber value={d.totals.net} currency={cur} size="lg" />
          </Stat>
        </div>
      ) : null}
      <TableCard
        toolbar={
          <>
            <SearchBox value={q} onChange={setQ} placeholder="Search description, counterparty, reference" />
            {(["", "inflow", "outflow"] as const).map((t) => (
              <Pill key={t || "all"} tone="light" active={type === t} onClick={() => setType(t)}>
                {t ? humanize(t) : "All"}
              </Pill>
            ))}
          </>
        }
      >
        {res.error ? <ErrorBanner light message={res.error.message} onRetry={res.reload} /> : null}
        <DataTable
          caption="Transactions"
          columns={cols}
          rows={d?.items || []}
          loading={res.loading}
          empty={<EmptyState light title="No transactions found" body="Try a different search, or import a bank statement CSV." />}
        />
        {d ? <Pagination total={d.total} limit={LIMIT} offset={offset} onChange={setOffset} /> : null}
      </TableCard>
    </>
  );
}

/* ---------------- Invoices ---------------- */
const INVOICE_FILTERS = [
  { id: "all", label: "All" },
  { id: "overdue", label: "Overdue" },
  { id: "unpaid", label: "Unpaid" },
  { id: "paid", label: "Paid" },
] as const;

function InvoicesTable({ initialOverdue }: { initialOverdue: boolean }) {
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<(typeof INVOICE_FILTERS)[number]["id"]>(initialOverdue ? "overdue" : "all");
  const [offset, setOffset] = useState(0);
  const dq = useDebounced(q);
  useEffect(() => setOffset(0), [dq, filter]);

  const res = useApi(
    () =>
      api<Page<Invoice>>("/invoices", {
        query: {
          q: dq,
          limit: LIMIT,
          offset,
          overdue: filter === "overdue" ? true : undefined,
          unpaid: filter === "unpaid" ? true : undefined,
          status: filter === "paid" ? ["paid"] : undefined,
          sort_by: "due_date",
          sort_order: "asc",
        },
      }),
    [dq, filter, offset],
  );
  const d = res.data;
  const today = new Date().toISOString().slice(0, 10);

  const cols: Column<Invoice>[] = [
    { key: "no", header: "Invoice", render: (r) => <span className="font-medium">{r.invoice_number}</span> },
    { key: "cust", header: "Customer", render: (r) => r.customer_name || "—" },
    { key: "date", header: "Issued", render: (r) => <Mono>{formatDate(r.invoice_date)}</Mono>, hideBelow: "lg" },
    {
      key: "due",
      header: "Due",
      render: (r) => (
        <Mono>
          <span className={cx(r.status !== "paid" && r.due_date < today && "font-medium text-[#8a2f1c]")}>{formatDate(r.due_date)}</span>
        </Mono>
      ),
    },
    { key: "status", header: "Status", render: (r) => <StatusTag status={r.status} light /> },
    { key: "total", header: "Total", align: "right", render: (r) => formatMoney(r.amount_total, r.currency), hideBelow: "md" },
    {
      key: "out",
      header: "Outstanding",
      align: "right",
      render: (r) => <span className="font-medium">{formatMoney(r.outstanding_amount ?? "0", r.currency)}</span>,
    },
  ];

  return (
    <TableCard
      toolbar={
        <>
          <SearchBox value={q} onChange={setQ} placeholder="Search invoice number or customer" />
          {INVOICE_FILTERS.map((f) => (
            <Pill key={f.id} tone="light" active={filter === f.id} onClick={() => setFilter(f.id)}>
              {f.label}
            </Pill>
          ))}
        </>
      }
    >
      {res.error ? <ErrorBanner light message={res.error.message} onRetry={res.reload} /> : null}
      <DataTable
        caption="Invoices"
        columns={cols}
        rows={d?.items || []}
        loading={res.loading}
        empty={<EmptyState light title="No invoices found" body="Import an invoice export to track receivables." />}
      />
      {d ? <Pagination total={d.total} limit={LIMIT} offset={offset} onChange={setOffset} /> : null}
    </TableCard>
  );
}

/* ---------------- Expenses ---------------- */
function ExpensesTable() {
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [recurring, setRecurring] = useState(false);
  const [offset, setOffset] = useState(0);
  const dq = useDebounced(q);
  useEffect(() => setOffset(0), [dq, category, recurring]);

  const cats = useApi(() => api<string[]>("/categories", { query: { kind: "expense" } }).catch(() => [] as string[]));
  const catList: string[] = cats.data || [];

  const res = useApi(
    () =>
      api<ExpensePage>("/expenses", {
        query: {
          q: dq,
          category: category ? [category] : undefined,
          is_recurring: recurring ? true : undefined,
          limit: LIMIT,
          offset,
          include_totals: true,
        },
      }),
    [dq, category, recurring, offset],
  );
  const d = res.data;

  const cols: Column<Expense>[] = [
    { key: "date", header: "Date", render: (r) => <Mono>{formatDate(r.expense_date)}</Mono> },
    { key: "vendor", header: "Vendor", render: (r) => <span className="font-medium">{r.vendor_name || "—"}</span> },
    { key: "cat", header: "Category", render: (r) => r.category },
    { key: "desc", header: "Description", render: (r) => <span className="block max-w-[260px] truncate">{r.description || "—"}</span>, hideBelow: "lg" },
    { key: "method", header: "Method", render: (r) => humanize(r.payment_method) || "—", hideBelow: "md" },
    {
      key: "rec",
      header: "Recurring",
      render: (r) => (r.is_recurring ? <span className="rounded-full bg-ink-900/10 px-2 py-0.5 text-xs">Recurring</span> : null),
      hideBelow: "md",
    },
    { key: "amt", header: "Amount", align: "right", render: (r) => formatMoney(r.amount, r.currency) },
  ];

  return (
    <>
      {d?.totals ? (
        <div className="grid grid-cols-2 gap-6 sm:grid-cols-3">
          <Stat label="Total spend (filtered)">
            <BigNumber value={d.totals.total_amount} currency={d.items[0]?.currency || "INR"} size="lg" />
          </Stat>
          <Stat label="Expense entries">
            <BigNumber value={d.totals.count} currency={null} size="lg" />
          </Stat>
        </div>
      ) : null}
      <TableCard
        toolbar={
          <>
            <SearchBox value={q} onChange={setQ} placeholder="Search vendor or description" />
            <label className="sr-only" htmlFor="cat">
              Category
            </label>
            <select
              id="cat"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="rounded-full border border-ink-900/15 bg-white px-4 py-2.5 text-sm text-ink-900"
            >
              <option value="">All categories</option>
              {catList.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            <Pill tone="light" active={recurring} onClick={() => setRecurring((v) => !v)}>
              Recurring only
            </Pill>
          </>
        }
      >
        {res.error ? <ErrorBanner light message={res.error.message} onRetry={res.reload} /> : null}
        <DataTable
          caption="Expenses"
          columns={cols}
          rows={d?.items || []}
          loading={res.loading}
          empty={<EmptyState light title="No expenses found" body="Import an expense register to see spending here." />}
        />
        {d ? <Pagination total={d.total} limit={LIMIT} offset={offset} onChange={setOffset} /> : null}
      </TableCard>
    </>
  );
}
