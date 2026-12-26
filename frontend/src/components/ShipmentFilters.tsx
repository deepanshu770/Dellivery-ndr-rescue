"use client";

import React from "react";
import { RefreshCw, Search, SlidersHorizontal, X } from "lucide-react";
import {
  ALL_FAILURE_REASONS,
  ALL_FSM_STATES,
  ALL_LANGUAGES,
  ALL_OUTCOME_CLASSES,
  type FailureReason,
  type FsmState,
  type HandlerMode,
  type LanguageCode,
  type OpsShipmentFilters,
  type OutcomeClass,
} from "@/lib/types";
import {
  FAILURE_REASON_LABELS,
  LANGUAGE_LABELS,
  OUTCOME_CLASS_LABELS,
} from "@/lib/formatters";

const KNOWN_BRANDS = [
  "The Souled Store",
  "Bombay Shaving Co",
  "boAt",
  "Lenskart Lite",
  "Sugar Cosmetics",
  "Snitch",
  "Wakefit",
  "Bewakoof",
  "Plum",
  "Mamaearth",
];

interface ShipmentFiltersProps {
  filters: OpsShipmentFilters;
  awbSearch: string;
  availableBrands: string[];
  autoRefresh: boolean;
  syncing: boolean;
  onAwbSearchChange: (val: string) => void;
  onFilterChange: (patch: Partial<OpsShipmentFilters>) => void;
  onClearFilters: () => void;
  onToggleAutoRefresh: () => void;
  onOpenBrandConfigs?: () => void;
  onSync: () => void;
}

export function ShipmentFilters({
  filters,
  awbSearch,
  availableBrands,
  autoRefresh,
  syncing,
  onAwbSearchChange,
  onFilterChange,
  onClearFilters,
  onToggleAutoRefresh,
  onOpenBrandConfigs,
  onSync,
}: ShipmentFiltersProps) {
  const brandOptions = Array.from(new Set([...KNOWN_BRANDS, ...availableBrands])).sort();

  const hasActiveFilters = Boolean(
    awbSearch ||
      filters.failure_reason ||
      filters.fsm_state ||
      filters.outcome_class ||
      filters.handler_mode ||
      filters.brand_name ||
      filters.language
  );

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs">
      <div className="flex flex-col gap-2.5 lg:flex-row lg:items-start lg:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[200px] flex-1 sm:max-w-[240px]">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={awbSearch}
              onChange={(e) => onAwbSearchChange(e.target.value)}
              placeholder="Search AWB..."
              aria-label="Search AWB"
              className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pr-3 pl-8 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-400 focus:bg-white focus:outline-none"
            />
          </div>

          <select
            aria-label="Filter by Failure Reason"
            value={filters.failure_reason ?? ""}
            onChange={(e) =>
              onFilterChange({
                failure_reason: (e.target.value as FailureReason | "") || undefined,
                page: 1,
              })
            }
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 focus:border-slate-400 focus:outline-none"
          >
            <option value="">All Reasons</option>
            {ALL_FAILURE_REASONS.map((r) => (
              <option key={r} value={r}>
                {FAILURE_REASON_LABELS[r]}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by FSM State"
            value={filters.fsm_state ?? ""}
            onChange={(e) =>
              onFilterChange({
                fsm_state: (e.target.value as FsmState | "") || undefined,
                page: 1,
              })
            }
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 focus:border-slate-400 focus:outline-none"
          >
            <option value="">All FSM States</option>
            {ALL_FSM_STATES.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by Outcome Class"
            value={filters.outcome_class ?? ""}
            onChange={(e) =>
              onFilterChange({
                outcome_class: (e.target.value as OutcomeClass | "") || undefined,
                page: 1,
              })
            }
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 focus:border-slate-400 focus:outline-none"
          >
            <option value="">All Outcomes</option>
            {ALL_OUTCOME_CLASSES.map((oc) => (
              <option key={oc} value={oc}>
                {OUTCOME_CLASS_LABELS[oc]}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by Handler Mode"
            value={filters.handler_mode ?? ""}
            onChange={(e) =>
              onFilterChange({
                handler_mode: (e.target.value as HandlerMode | "") || undefined,
                page: 1,
              })
            }
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 focus:border-slate-400 focus:outline-none"
          >
            <option value="">BOT + HUMAN</option>
            <option value="BOT">BOT</option>
            <option value="HUMAN">HUMAN</option>
          </select>

          <select
            aria-label="Filter by Brand"
            value={filters.brand_name ?? ""}
            onChange={(e) =>
              onFilterChange({
                brand_name: e.target.value || undefined,
                page: 1,
              })
            }
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 focus:border-slate-400 focus:outline-none"
          >
            <option value="">All Brands</option>
            {brandOptions.map((b) => (
              <option key={b} value={b}>
                {b}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by Language"
            value={filters.language ?? ""}
            onChange={(e) =>
              onFilterChange({
                language: (e.target.value as LanguageCode | "") || undefined,
                page: 1,
              })
            }
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 focus:border-slate-400 focus:outline-none"
          >
            <option value="">All Languages</option>
            {ALL_LANGUAGES.map((l) => (
              <option key={l} value={l}>
                {LANGUAGE_LABELS[l]}
              </option>
            ))}
          </select>

          {hasActiveFilters && (
            <button
              type="button"
              onClick={onClearFilters}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              <X className="h-3 w-3" />
              Clear Filters
            </button>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {onOpenBrandConfigs && (
            <button
              type="button"
              onClick={onOpenBrandConfigs}
              className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
            >
              <SlidersHorizontal className="h-3.5 w-3.5 shrink-0" />
              Brand Configs
            </button>
          )}

          <button
            type="button"
            onClick={onToggleAutoRefresh}
            aria-pressed={autoRefresh}
            className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
              autoRefresh
                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
            }`}
          >
            <span
              className={`h-2 w-2 shrink-0 rounded-full ${
                autoRefresh ? "animate-pulse bg-emerald-500" : "bg-slate-300"
              }`}
            />
            Auto-Refresh (4s)
          </button>

          <button
            type="button"
            onClick={onSync}
            disabled={syncing}
            className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 shrink-0 ${syncing ? "animate-spin" : ""}`} />
            {syncing ? "Syncing NDRs..." : "Sync Open NDRs"}
          </button>
        </div>
      </div>
    </div>
  );
}
