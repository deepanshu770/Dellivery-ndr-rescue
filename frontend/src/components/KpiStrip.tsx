"use client";

import React from "react";
import {
  CheckCircle2,
  Clock,
  IndianRupee,
  MessageCircle,
  ShieldAlert,
  TrendingUp,
} from "lucide-react";
import { formatDurationSeconds, formatInr } from "@/lib/formatters";
import type { OpsMetricsResponse } from "@/lib/types";

interface KpiStripProps {
  metrics: OpsMetricsResponse | null;
  loading?: boolean;
}

export function KpiStrip({ metrics, loading = false }: KpiStripProps) {
  const contacted = metrics?.contacted ?? 0;
  const resolved = metrics?.resolved ?? 0;
  const totalShipments = metrics?.total_shipments ?? 0;
  const rescuedPct = metrics?.rescued_pct ?? 0;
  const rescuedCount = metrics?.rescued_count ?? 0;
  const rtoPct = metrics?.rto_pct ?? 0;
  const rtoCount = metrics?.rto_count ?? 0;
  const medianResolve = metrics?.median_time_to_resolve_sec ?? null;
  const costPerRescued = metrics?.cost_per_rescued_inr ?? null;
  const totalCostInr = metrics?.total_cost_inr ?? 0;

  const rescueOnTarget = contacted > 0 && rescuedPct >= 70;
  const rtoOnTarget = contacted > 0 && rtoPct < 24;
  const resolveOnTarget = medianResolve !== null && medianResolve < 7200;
  const costOnTarget = costPerRescued !== null && costPerRescued <= 10;

  return (
    <section
      aria-label="Key Performance Indicators"
      className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5"
    >
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>Contacted &amp; Resolved</span>
          <MessageCircle className="h-4 w-4 text-slate-400" />
        </div>
        <div className="mt-2 flex items-baseline gap-2">
          <span className="text-2xl font-bold tracking-tight text-slate-900">
            {loading && !metrics ? "—" : contacted}
          </span>
          <span className="text-xs font-medium text-slate-500">
            / {totalShipments} synced
          </span>
        </div>
        <div className="mt-2 flex items-center justify-between text-xs">
          <span className="text-slate-600">
            Resolved: <strong className="text-slate-900">{resolved}</strong>
          </span>
          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-600">
            Esc: {metrics?.escalated_count ?? 0}
          </span>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>Rescued %</span>
          <TrendingUp className="h-4 w-4 text-emerald-500" />
        </div>
        <div className="mt-2 flex items-baseline gap-2">
          <span className="text-2xl font-bold tracking-tight text-slate-900">
            {loading && !metrics ? "—" : `${rescuedPct.toFixed(1)}%`}
          </span>
          <span className="text-xs text-slate-500">({rescuedCount} rescued)</span>
        </div>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5">
          <span
            className={`inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${
              rescueOnTarget
                ? "bg-emerald-50 text-emerald-700"
                : "bg-amber-50 text-amber-700"
            }`}
          >
            <CheckCircle2 className="h-3 w-3" />
            Target &gt; 70%
          </span>
          <span className="truncate text-[10px] text-slate-400">
            reattempt+addr+prepaid
          </span>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>RTO %</span>
          <ShieldAlert className="h-4 w-4 text-amber-500" />
        </div>
        <div className="mt-2 flex items-baseline gap-2">
          <span
            className={`text-2xl font-bold tracking-tight ${
              contacted === 0
                ? "text-slate-900"
                : rtoOnTarget
                  ? "text-emerald-700"
                  : "text-rose-700"
            }`}
          >
            {loading && !metrics ? "—" : `${rtoPct.toFixed(1)}%`}
          </span>
          <span className="text-xs text-slate-500">({rtoCount} RTO)</span>
        </div>
        <div className="mt-2 flex items-center justify-between">
          <span
            className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold ${
              rtoOnTarget
                ? "bg-emerald-50 text-emerald-700"
                : "bg-rose-50 text-rose-700"
            }`}
          >
            Target &lt; 24%
          </span>
          <span className="text-[11px] text-slate-400">Baseline 31%</span>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>Median Resolve Time</span>
          <Clock className="h-4 w-4 text-sky-500" />
        </div>
        <div className="mt-2 flex items-baseline gap-2">
          <span className="text-2xl font-bold tracking-tight text-slate-900">
            {loading && !metrics ? "—" : formatDurationSeconds(medianResolve)}
          </span>
        </div>
        <div className="mt-2 flex items-center justify-between">
          <span
            className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold ${
              resolveOnTarget
                ? "bg-emerald-50 text-emerald-700"
                : "bg-slate-100 text-slate-600"
            }`}
          >
            Target &lt; 2h
          </span>
          <span className="text-[11px] text-slate-400">
            Opt-out: {metrics?.opt_out_count ?? 0}
          </span>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>Cost / Rescued (INR)</span>
          <IndianRupee className="h-4 w-4 text-indigo-500" />
        </div>
        <div className="mt-2 flex items-baseline gap-2">
          <span className="text-2xl font-bold tracking-tight text-slate-900">
            {loading && !metrics ? "—" : formatInr(costPerRescued, 2)}
          </span>
          <span className="text-xs text-slate-500">
            Total {formatInr(totalCostInr, 2)}
          </span>
        </div>
        <div className="mt-2 flex items-center justify-between">
          <span
            className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold ${
              costOnTarget
                ? "bg-emerald-50 text-emerald-700"
                : "bg-slate-100 text-slate-600"
            }`}
          >
            Target &le; ₹10
          </span>
          <span className="text-[11px] text-slate-400">
            Abuse: {metrics?.abuse_closed_count ?? 0}
          </span>
        </div>
      </div>
    </section>
  );
}
