"use client";

import React from "react";
import {
  FAILURE_REASON_LABELS,
  LANGUAGE_LABELS,
  OUTCOME_CLASS_LABELS,
} from "@/lib/formatters";
import {
  ALL_FAILURE_REASONS,
  ALL_LANGUAGES,
  ALL_OUTCOME_CLASSES,
  type OpsMetricsResponse,
} from "@/lib/types";

interface BreakdownCardsProps {
  metrics: OpsMetricsResponse | null;
}

interface BarRowProps {
  label: string;
  count: number;
  max: number;
  barClass: string;
}

function BarRow({ label, count, max, barClass }: BarRowProps) {
  const widthPct = max > 0 ? Math.min(100, Math.round((count / max) * 100)) : 0;
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs">
        <span className="truncate font-medium text-slate-700">{label}</span>
        <span className="ml-2 font-mono text-[11px] font-semibold text-slate-900">
          {count}
        </span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
        <div
          className={`h-full rounded-full transition-all duration-300 ${barClass}`}
          style={{ width: `${widthPct}%` }}
        />
      </div>
    </div>
  );
}

export function BreakdownCards({ metrics }: BreakdownCardsProps) {
  const outcomeCounts = ALL_OUTCOME_CLASSES.map((key) => ({
    key,
    label: OUTCOME_CLASS_LABELS[key],
    count: metrics?.by_outcome_class?.[key] ?? 0,
  }));
  const maxOutcome = Math.max(1, ...outcomeCounts.map((o) => o.count));

  const reasonCounts = ALL_FAILURE_REASONS.map((key) => ({
    key,
    label: FAILURE_REASON_LABELS[key],
    count: metrics?.by_failure_reason?.[key] ?? 0,
  }));
  const maxReason = Math.max(1, ...reasonCounts.map((r) => r.count));

  const languageCounts = ALL_LANGUAGES.map((key) => ({
    key,
    label: LANGUAGE_LABELS[key],
    count: metrics?.by_active_language?.[key] ?? 0,
  }));
  const maxLang = Math.max(1, ...languageCounts.map((l) => l.count));

  return (
    <section
      aria-label="Metric Breakdowns"
      className="grid grid-cols-1 gap-3 lg:grid-cols-3"
    >
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
            Outcome Classes (9)
          </h2>
          <span className="text-[11px] text-slate-400">Latest conv</span>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {outcomeCounts.map((item) => (
            <BarRow
              key={item.key}
              label={item.label}
              count={item.count}
              max={maxOutcome}
              barClass={
                item.key === "reattempt" ||
                item.key === "address_update" ||
                item.key === "prepaid"
                  ? "bg-emerald-500"
                  : item.key === "rto"
                    ? "bg-amber-500"
                    : item.key === "opt_out" || item.key === "close_politely"
                      ? "bg-rose-500"
                      : "bg-indigo-500"
              }
            />
          ))}
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
            Failure Reasons (5)
          </h2>
          <span className="text-[11px] text-slate-400">Synced NDRs</span>
        </div>
        <div className="space-y-2.5">
          {reasonCounts.map((item) => (
            <BarRow
              key={item.key}
              label={item.label}
              count={item.count}
              max={maxReason}
              barClass="bg-sky-500"
            />
          ))}
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
            Active Languages (4)
          </h2>
          <span className="text-[11px] text-slate-400">Detected / Active</span>
        </div>
        <div className="space-y-2.5">
          {languageCounts.map((item) => (
            <BarRow
              key={item.key}
              label={item.label}
              count={item.count}
              max={maxLang}
              barClass="bg-violet-500"
            />
          ))}
        </div>
      </div>
    </section>
  );
}
