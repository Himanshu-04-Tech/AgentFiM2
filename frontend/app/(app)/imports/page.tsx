"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { Download, FileSpreadsheet, UploadCloud, X } from "lucide-react";
import { api, ApiError, downloadFile } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { formatDateTime, humanize } from "@/lib/format";
import type { ImportResult, ImportTemplate, ImportType, RowError } from "@/lib/types";
import { BigNumber, Button, Drawer, ErrorBanner, Pill, Stat, StatusTag, cx } from "@/components/ui";

const TYPES: { id: ImportType; label: string; hint: string }[] = [
  { id: "transactions", label: "Bank transactions", hint: "Bank statement export" },
  { id: "invoices", label: "Invoices", hint: "Zoho / Tally invoice export" },
  { id: "expenses", label: "Expenses", hint: "Expense register" },
];

const MAX_MB = 10;

export default function ImportsPage() {
  const [type, setType] = useState<ImportType>("transactions");
  const [file, setFile] = useState<File | null>(null);
  const [onError, setOnError] = useState<"skip" | "abort">("skip");
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [errorsFor, setErrorsFor] = useState<ImportResult | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const template = useApi(() => api<ImportTemplate>(`/imports/templates/${type}`), [type]);
  const history = useApi(() => api<{ items: ImportResult[]; total: number }>("/imports", { query: { limit: 10 } }));

  function pick(f: File | undefined | null) {
    setErr(null);
    setResult(null);
    if (!f) return;
    if (!f.name.toLowerCase().endsWith(".csv")) return setErr("Please choose a .csv file.");
    if (f.size > MAX_MB * 1024 * 1024) return setErr(`File is larger than ${MAX_MB} MB.`);
    setFile(f);
  }

  async function upload() {
    if (!file) return;
    setBusy(true);
    setErr(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("import_type", type);
      fd.append("on_error", onError);
      const r = await api<ImportResult>("/imports", { form: fd, timeoutMs: 120_000 });
      setResult(r);
      setFile(null);
      history.reload();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Upload failed");
    } finally {
      setBusy(false);
    }
  }

  const required = template.data?.columns?.filter((c) => c.required) || [];
  const optional = template.data?.columns?.filter((c) => !c.required) || [];

  return (
    <div className="flex flex-col gap-8">
      <section>
        <p className="text-sm opacity-75">Step 1 of the demo</p>
        <h1 className="text-5xl font-semibold leading-[1.02] sm:text-6xl">Import data</h1>
      </section>

      <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Import type">
        {TYPES.map((t) => (
          <Pill key={t.id} size="lg" active={type === t.id} onClick={() => setType(t.id)} role="radio" aria-checked={type === t.id}>
            {t.label}
          </Pill>
        ))}
      </div>

      <section className="grid gap-5 xl:grid-cols-[1fr_380px]">
        {/* ---------- Upload card ---------- */}
        <div className="card-ink flex flex-col gap-6 p-5 sm:p-7">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              pick(e.dataTransfer.files?.[0]);
            }}
            className={cx(
              "flex flex-col items-center justify-center gap-4 rounded-3xl border-2 border-dashed px-6 py-14 text-center transition-colors",
              dragging ? "border-lime-400 bg-lime-400/10" : "border-white/20 bg-ink-800",
            )}
          >
            <div className="flex h-16 w-16 items-center justify-center rounded-full bg-lime-500 text-ink-950">
              <UploadCloud className="h-7 w-7" />
            </div>
            <div>
              <div className="text-lg font-medium">Drop your {TYPES.find((t) => t.id === type)?.hint} here</div>
              <div className="text-sm opacity-60">CSV only · up to {MAX_MB} MB · comma or semicolon delimited</div>
            </div>
            <input
              ref={inputRef}
              type="file"
              accept=".csv,text/csv"
              className="sr-only"
              id="csv"
              onChange={(e) => pick(e.target.files?.[0])}
            />
            <Button tone="light" onClick={() => inputRef.current?.click()}>
              Browse files
            </Button>
          </div>

          {file ? (
            <div className="fade-up flex flex-wrap items-center gap-4 rounded-3xl bg-ink-800 p-4">
              <FileSpreadsheet className="h-8 w-8 text-lime-400" />
              <div className="min-w-0 flex-1">
                <div className="truncate font-medium">{file.name}</div>
                <div className="text-xs opacity-60">{(file.size / 1024).toFixed(1)} KB</div>
              </div>
              <fieldset className="flex items-center gap-1 rounded-full bg-ink-950 p-1 text-xs">
                <legend className="sr-only">On row errors</legend>
                {(["skip", "abort"] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    aria-pressed={onError === m}
                    onClick={() => setOnError(m)}
                    className={cx("rounded-full px-3 py-1.5", onError === m ? "bg-cream-50 text-ink-950" : "opacity-70")}
                  >
                    {m === "skip" ? "Skip bad rows" : "Abort on error"}
                  </button>
                ))}
              </fieldset>
              <button onClick={() => setFile(null)} aria-label="Remove file" className="rounded-full p-2 hover:bg-white/10">
                <X className="h-4 w-4" />
              </button>
              <Button tone="lime" onClick={upload} loading={busy}>
                Upload & validate
              </Button>
            </div>
          ) : null}

          {err ? <ErrorBanner message={err} /> : null}

          {result ? (
            <div className="fade-up rounded-3xl bg-ink-800 p-5" aria-live="polite">
              <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="text-sm opacity-60">{result.original_filename}</div>
                  <div className="text-lg font-medium">Import {humanize(result.status).toLowerCase()}</div>
                </div>
                <StatusTag status={result.status} />
              </div>
              <div className="grid grid-cols-2 gap-6 sm:grid-cols-4">
                <Stat label="Rows read">
                  <BigNumber value={result.total_rows} currency={null} size="md" />
                </Stat>
                <Stat label="Inserted">
                  <BigNumber value={result.inserted_rows} currency={null} size="md" className="text-lime-400" />
                </Stat>
                <Stat label="Duplicates">
                  <BigNumber value={result.duplicate_rows} currency={null} size="md" />
                </Stat>
                <Stat label="Errors">
                  <BigNumber value={result.error_rows} currency={null} size="md" className={result.error_rows ? "text-coral-400" : ""} />
                </Stat>
              </div>
              {result.errors?.length ? <RowErrorsTable errors={result.errors.slice(0, 20)} /> : null}
              {result.warnings?.length ? (
                <ul className="mt-4 list-disc pl-5 text-sm text-amber-400">
                  {result.warnings.map((w) => (
                    <li key={w}>{w}</li>
                  ))}
                </ul>
              ) : null}
              <div className="mt-5 flex flex-wrap gap-2">
                <Link href={`/records?tab=${result.import_type}`}>
                  <Button tone="light">View records</Button>
                </Link>
                <Link href="/dashboard">
                  <Button tone="ghost">Go to dashboard</Button>
                </Link>
              </div>
            </div>
          ) : null}
        </div>

        {/* ---------- Template card ---------- */}
        <aside className="card-cream flex flex-col gap-4 p-6" aria-label="CSV template">
          <div className="flex items-center justify-between gap-3">
            <div>
              <div className="text-sm text-ink-800/70">Expected columns</div>
              <div className="text-xl font-semibold">{humanize(type)} template</div>
            </div>
            <button
              onClick={() => downloadFile(`/imports/templates/${type}`, { format: "csv" }, `${type}_template.csv`)}
              aria-label="Download blank CSV template"
              title="Download blank CSV template"
              className="flex h-11 w-11 items-center justify-center rounded-full border border-ink-900/25 hover:bg-ink-900/5"
            >
              <Download className="h-4 w-4" />
            </button>
          </div>
          {template.loading ? <div className="h-32 animate-pulse rounded-2xl bg-ink-900/5" /> : null}
          {template.error ? <ErrorBanner light message={template.error.message} /> : null}
          {required.length ? (
            <div>
              <div className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-800/60">Required</div>
              <ul className="flex flex-wrap gap-2">
                {required.map((c) => (
                  <li key={c.name} title={c.description} className="rounded-full bg-ink-950 px-3 py-1 text-xs text-cream-50">
                    {c.name}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {optional.length ? (
            <div>
              <div className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-800/60">Optional</div>
              <ul className="grid gap-2">
                {optional.map((c) => (
                  <li key={c.name} className="text-sm">
                    <span className="font-medium">{c.name}</span>
                    <span className="text-ink-800/60"> — {c.description}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </aside>
      </section>

      {/* ---------- History ---------- */}
      <section className="card-sage p-5 sm:p-7">
        <h2 className="mb-4 text-lg font-medium">Recent imports</h2>
        {history.error ? <ErrorBanner message={history.error.message} onRetry={history.reload} /> : null}
        <ul className="grid gap-2">
          {(history.data?.items || []).map((b) => (
            <li key={b.batch_id} className="flex flex-wrap items-center gap-3 rounded-2xl bg-forest-900/30 px-4 py-3 text-sm">
              <FileSpreadsheet className="h-4 w-4 opacity-70" />
              <span className="min-w-0 flex-1 truncate">{b.original_filename || b.batch_id}</span>
              <span className="opacity-70">{humanize(b.import_type)}</span>
              <span className="num opacity-70">
                {b.inserted_rows ?? 0}/{b.total_rows ?? 0} rows
              </span>
              <span className="opacity-60">{formatDateTime(b.completed_at || b.started_at)}</span>
              <StatusTag status={b.status} />
              {b.error_rows ? (
                <button onClick={() => setErrorsFor(b)} className="rounded-full border border-white/30 px-3 py-1 text-xs hover:bg-white/10">
                  {b.error_rows} errors
                </button>
              ) : null}
            </li>
          ))}
          {!history.loading && !history.data?.items.length ? <li className="text-sm opacity-70">No imports yet.</li> : null}
        </ul>
      </section>

      <Drawer open={!!errorsFor} onClose={() => setErrorsFor(null)} title={`Row errors · ${errorsFor?.original_filename || ""}`}>
        {errorsFor ? <BatchErrors batchId={errorsFor.batch_id} /> : null}
      </Drawer>
    </div>
  );
}

function BatchErrors({ batchId }: { batchId: string }) {
  const res = useApi(() => api<RowError[]>(`/imports/${batchId}/errors`, { query: { limit: 200 } }), [batchId]);
  if (res.loading) return <div className="text-sm opacity-70">Loading errors…</div>;
  if (res.error) return <ErrorBanner message={res.error.message} />;
  return <RowErrorsTable errors={res.data || []} />;
}

function RowErrorsTable({ errors }: { errors: RowError[] }) {
  return (
    <div className="scroll-thin mt-5 overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="sr-only">Row-level import errors</caption>
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide opacity-60">
            <th scope="col" className="py-2 pr-4">Row</th>
            <th scope="col" className="py-2 pr-4">Field</th>
            <th scope="col" className="py-2">Problem</th>
          </tr>
        </thead>
        <tbody>
          {errors.map((e, i) => (
            <tr key={`${e.row_number}-${i}`} className="border-t border-white/10">
              <td className="num py-2 pr-4 text-coral-400">#{e.row_number}</td>
              <td className="py-2 pr-4">{e.field || "—"}</td>
              <td className="py-2">{e.message}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
