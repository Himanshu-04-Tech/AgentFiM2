"use client";

import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { compactINR, formatMoney } from "@/lib/format";

export interface FlowPoint {
  date: string;
  label: string;
  inflow: number;
  outflow: number;
}

const tooltipStyle = {
  background: "#141612",
  border: "1px solid rgba(255,255,255,0.12)",
  borderRadius: 16,
  color: "#f4f5ee",
  fontSize: 12,
};

export function CashFlowChart({ data, currency }: { data: FlowPoint[]; currency: string }) {
  return (
    <div className="h-56 w-full" role="img" aria-label="Daily inflow and outflow chart for the selected period">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 10, right: 6, left: -12, bottom: 0 }}>
          <defs>
            <linearGradient id="gIn" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#9fd772" stopOpacity={0.55} />
              <stop offset="100%" stopColor="#9fd772" stopOpacity={0} />
            </linearGradient>
            <linearGradient id="gOut" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#e9ecdf" stopOpacity={0.35} />
              <stop offset="100%" stopColor="#e9ecdf" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke="rgba(255,255,255,0.06)" vertical={false} />
          <XAxis dataKey="label" tick={{ fill: "rgba(244,245,238,0.55)", fontSize: 11 }} axisLine={false} tickLine={false} minTickGap={24} />
          <YAxis tickFormatter={compactINR} tick={{ fill: "rgba(244,245,238,0.55)", fontSize: 11 }} axisLine={false} tickLine={false} width={52} />
          <Tooltip
            contentStyle={tooltipStyle}
            formatter={(v, n) => [formatMoney(Number(v), currency, 0), n === "inflow" ? "Inflow" : "Outflow"]}
            labelStyle={{ color: "rgba(244,245,238,0.7)" }}
          />
          <Area type="monotone" dataKey="inflow" stroke="#9fd772" strokeWidth={2} fill="url(#gIn)" />
          <Area type="monotone" dataKey="outflow" stroke="#e9ecdf" strokeWidth={1.5} strokeDasharray="4 4" fill="url(#gOut)" />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Rounded vertical bars like the "Pay from" panel */
export function CategoryBars({
  data,
  currency,
}: {
  data: { category: string; amount: number }[];
  currency: string;
}) {
  const colors = ["#cbd7bd", "#0b0c0a", "#9fd772", "#637d52", "#e9ecdf"];
  return (
    <div className="h-40 w-full" role="img" aria-label="Top expense categories bar chart">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 18, right: 0, left: 0, bottom: 0 }}>
          <XAxis dataKey="category" hide />
          <Tooltip
            cursor={{ fill: "rgba(255,255,255,0.06)" }}
            contentStyle={tooltipStyle}
            formatter={(v) => [formatMoney(Number(v), currency, 0), "Spent"]}
          />
          <Bar dataKey="amount" radius={[14, 14, 14, 14]} label={{ position: "top", fill: "#f4f5ee", fontSize: 10, formatter: (v: unknown) => compactINR(Number(v)) }}>
            {data.map((_, i) => (
              <Cell key={i} fill={colors[i % colors.length]} stroke={i % colors.length === 1 ? "rgba(255,255,255,0.15)" : "none"} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
