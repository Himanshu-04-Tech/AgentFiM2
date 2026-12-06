"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { cx } from "./ui";

export interface Column<T> {
  key: string;
  header: string;
  render: (row: T) => React.ReactNode;
  align?: "left" | "right";
  className?: string;
  hideBelow?: "sm" | "md" | "lg";
}

const hide = { sm: "hidden sm:table-cell", md: "hidden md:table-cell", lg: "hidden lg:table-cell" };

export function DataTable<T extends { id: string }>({
  columns,
  rows,
  loading,
  empty,
  caption,
}: {
  columns: Column<T>[];
  rows: T[];
  loading?: boolean;
  empty?: React.ReactNode;
  caption: string;
}) {
  return (
    <div className="scroll-thin overflow-x-auto">
      <table className="w-full min-w-[560px] border-separate border-spacing-0 text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((c) => (
              <th
                key={c.key}
                scope="col"
                className={cx(
                  "border-b border-ink-900/10 px-4 py-3 text-xs font-medium uppercase tracking-wide text-ink-800/60",
                  c.align === "right" ? "text-right" : "text-left",
                  c.hideBelow && hide[c.hideBelow],
                )}
              >
                {c.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {loading && rows.length === 0
            ? Array.from({ length: 6 }).map((_, i) => (
                <tr key={i}>
                  <td colSpan={columns.length} className="px-4 py-3">
                    <div className="h-5 animate-pulse rounded-full bg-ink-900/5" />
                  </td>
                </tr>
              ))
            : rows.map((r) => (
                <tr key={r.id} className={cx("transition-colors hover:bg-ink-900/[0.03]", loading && "opacity-60")}>
                  {columns.map((c) => (
                    <td
                      key={c.key}
                      className={cx(
                        "border-b border-ink-900/5 px-4 py-3 align-middle",
                        c.align === "right" ? "num text-right" : "",
                        c.hideBelow && hide[c.hideBelow],
                        c.className,
                      )}
                    >
                      {c.render(r)}
                    </td>
                  ))}
                </tr>
              ))}
        </tbody>
      </table>
      {!loading && rows.length === 0 ? empty : null}
    </div>
  );
}

export function Pagination({
  total,
  limit,
  offset,
  onChange,
}: {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
}) {
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));
  return (
    <nav className="flex items-center justify-between gap-3 px-2 pt-4 text-sm text-ink-800" aria-label="Pagination">
      <span className="opacity-70">
        {total === 0 ? "0 results" : `${offset + 1}–${Math.min(offset + limit, total)} of ${total}`}
      </span>
      <div className="flex items-center gap-2">
        <button
          className="flex h-9 w-9 items-center justify-center rounded-full border border-ink-900/20 hover:bg-ink-900/5 disabled:opacity-30"
          onClick={() => onChange(Math.max(0, offset - limit))}
          disabled={page <= 1}
          aria-label="Previous page"
        >
          <ChevronLeft className="h-4 w-4" />
        </button>
        <span className="num min-w-16 text-center">
          {page} / {pages}
        </span>
        <button
          className="flex h-9 w-9 items-center justify-center rounded-full border border-ink-900/20 hover:bg-ink-900/5 disabled:opacity-30"
          onClick={() => onChange(offset + limit)}
          disabled={page >= pages}
          aria-label="Next page"
        >
          <ChevronRight className="h-4 w-4" />
        </button>
      </div>
    </nav>
  );
}
