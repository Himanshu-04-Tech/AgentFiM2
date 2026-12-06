"use client";

import { useState } from "react";
import Link from "next/link";
import { AlertTriangle, ChevronDown, Lightbulb, ListChecks, RotateCcw, Sparkles } from "lucide-react";
import type { ChatResponse } from "@/lib/types";
import { humanize } from "@/lib/format";
import { cx } from "./ui";

/** Tiny safe markdown: **bold**, `code`, bullet lines, paragraphs. No HTML injection. */
export function Markdown({ text }: { text: string }) {
  const blocks = text.split(/\n{2,}/);
  const inline = (s: string, k: string) =>
    s.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
      if (part.startsWith("**") && part.endsWith("**")) return <strong key={`${k}-${i}`}>{part.slice(2, -2)}</strong>;
      if (part.startsWith("`") && part.endsWith("`"))
        return (
          <code key={`${k}-${i}`} className="rounded bg-white/10 px-1">
            {part.slice(1, -1)}
          </code>
        );
      return <span key={`${k}-${i}`}>{part}</span>;
    });
  return (
    <div className="grid gap-3 leading-relaxed">
      {blocks.map((b, bi) => {
        const lines = b.split("\n");
        if (lines.every((l) => /^\s*([-*•]|\d+\.)\s+/.test(l))) {
          return (
            <ul key={bi} className="grid list-disc gap-1 pl-5">
              {lines.map((l, li) => (
                <li key={li}>{inline(l.replace(/^\s*([-*•]|\d+\.)\s+/, ""), `${bi}-${li}`)}</li>
              ))}
            </ul>
          );
        }
        return (
          <p key={bi}>
            {lines.map((l, li) => (
              <span key={li}>
                {inline(l, `${bi}-${li}`)}
                {li < lines.length - 1 ? <br /> : null}
              </span>
            ))}
          </p>
        );
      })}
    </div>
  );
}

function EvidenceTable({ evidence }: { evidence: unknown[] }) {
  const objects = evidence.filter((e): e is Record<string, unknown> => !!e && typeof e === "object" && !Array.isArray(e));
  const primitives = evidence.filter((e) => typeof e !== "object" || e === null);

  const keys = Array.from(new Set(objects.flatMap((o) => Object.keys(o)))).slice(0, 6);
  const fmt = (v: unknown) =>
    v === null || v === undefined ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v);

  return (
    <div className="grid gap-3">
      {objects.length ? (
        <div className="scroll-thin overflow-x-auto">
          <table className="w-full text-xs">
            <caption className="sr-only">Supporting numbers</caption>
            <thead>
              <tr className="text-left uppercase tracking-wide opacity-60">
                {keys.map((k) => (
                  <th key={k} scope="col" className="py-1.5 pr-4 font-medium">
                    {humanize(k)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {objects.map((o, i) => (
                <tr key={i} className="border-t border-white/10">
                  {keys.map((k) => (
                    <td key={k} className="num max-w-[220px] truncate py-1.5 pr-4" title={fmt(o[k])}>
                      {fmt(o[k])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {primitives.length ? (
        <ul className="grid list-disc gap-1 pl-5 text-xs">
          {primitives.map((p, i) => (
            <li key={i}>{String(p)}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function isFallback(r?: ChatResponse | null) {
  return !!r?.caveats?.some((c) => c.startsWith("fallback:"));
}

export function AgentAnswer({
  data,
  onRetry,
  proposalCount,
}: {
  data: ChatResponse;
  onRetry?: () => void;
  proposalCount?: number;
}) {
  const [open, setOpen] = useState(false);
  const fallback = isFallback(data);
  const caveats = (data.caveats || []).filter((c) => !c.startsWith("fallback:"));
  const evidence = data.evidence || [];

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="inline-flex items-center gap-1 rounded-full bg-lime-500 px-2.5 py-0.5 font-semibold text-ink-950">
          <Sparkles className="h-3 w-3" /> AgentFi
        </span>
        {data.report_type ? (
          <span className="rounded-full border border-white/20 px-2.5 py-0.5">{humanize(data.report_type)} report</span>
        ) : null}
        {data.currency ? <span className="rounded-full border border-white/20 px-2.5 py-0.5">{data.currency}</span> : null}
      </div>

      {fallback ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-2xl border border-amber-400/40 bg-amber-400/10 px-4 py-3 text-sm">
          <AlertTriangle className="h-4 w-4 text-amber-400" />
          <span className="flex-1">The assistant couldn&apos;t complete a full answer this time.</span>
          {onRetry ? (
            <button onClick={onRetry} className="inline-flex items-center gap-1 rounded-full bg-amber-400 px-3 py-1 text-xs font-semibold text-ink-950">
              <RotateCcw className="h-3 w-3" /> Retry
            </button>
          ) : null}
        </div>
      ) : null}

      <Markdown text={data.summary || ""} />

      {data.recommendations?.length ? (
        <section className="rounded-2xl bg-sage-600/60 p-4">
          <h4 className="mb-2 flex items-center gap-2 text-sm font-medium">
            <Lightbulb className="h-4 w-4" /> Recommendations
          </h4>
          <ul className="grid gap-1.5 text-sm">
            {data.recommendations.map((r, i) => (
              <li key={i} className="flex gap-2">
                <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-lime-400" aria-hidden />
                <span>{r}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {proposalCount ? (
        <Link
          href="/approvals"
          className="flex items-center gap-3 rounded-2xl border border-lime-400/40 bg-lime-400/10 px-4 py-3 text-sm hover:bg-lime-400/20"
        >
          <ListChecks className="h-4 w-4 text-lime-400" />
          <span className="flex-1">
            {proposalCount} action{proposalCount > 1 ? "s" : ""} sent to the approval queue for human review
          </span>
          <span className="text-lime-400">Review →</span>
        </Link>
      ) : null}

      {evidence.length ? (
        <section className="rounded-2xl border border-white/10">
          <button
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="flex w-full items-center justify-between px-4 py-3 text-sm font-medium"
          >
            Supporting numbers ({evidence.length})
            <ChevronDown className={cx("h-4 w-4 transition-transform", open && "rotate-180")} />
          </button>
          {open ? (
            <div className="border-t border-white/10 px-4 py-3">
              <EvidenceTable evidence={evidence} />
            </div>
          ) : null}
        </section>
      ) : null}

      {caveats.length || data.missing_parts?.length ? (
        <section className="grid gap-1 text-xs opacity-75">
          {caveats.map((c, i) => (
            <p key={`c${i}`}>⚠ {c}</p>
          ))}
          {data.missing_parts?.map((m, i) => (
            <p key={`m${i}`}>◌ Not answered: {m}</p>
          ))}
        </section>
      ) : null}
    </div>
  );
}
