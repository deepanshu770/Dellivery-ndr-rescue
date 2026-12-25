"use client";

import React from "react";
import { Bot, ChevronLeft, ChevronRight, Inbox, RefreshCw, User } from "lucide-react";
import {
  formatInr,
  getFsmBadgeTone,
  getOutcomeBadgeTone,
} from "@/lib/formatters";
import type { OpsShipmentListItem } from "@/lib/types";

interface ShipmentTableProps {
  items: OpsShipmentListItem[];
  total: number;
  page: number;
  perPage: number;
  selectedAwb: string | null;
  loading: boolean;
  syncing: boolean;
  onSelectAwb: (awb: string) => void;
  onPageChange: (page: number) => void;
  onSync: () => void;
}

export function ShipmentTable({
  items,
  total,
  page,
  perPage,
  selectedAwb,
  loading,
  syncing,
  onSelectAwb,
  onPageChange,
  onSync,
}: ShipmentTableProps) {
  const totalPages = Math.max(1, Math.ceil(total / perPage));

  if (!loading && items.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white px-6 py-14 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-full bg-slate-100 text-slate-500">
          <Inbox className="h-6 w-6" />
        </div>
        <h3 className="mt-3 text-sm font-semibold text-slate-900">
          No NDR Shipments Found
        </h3>
        <p className="mt-1 max-w-md text-xs text-slate-500">
          Either no shipments match the active filters, or the tenant sandbox has not been synced yet.
        </p>
        <button
          type="button"
          onClick={onSync}
          disabled={syncing}
          className="mt-4 inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-slate-800 disabled:opacity-60"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
          Sync Open NDRs from Sandbox
        </button>
      </div>
    );
  }

  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs">
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              <th className="px-3 py-2.5">AWB</th>
              <th className="px-3 py-2.5">Brand</th>
              <th className="px-3 py-2.5">Failure Reason</th>
              <th className="px-3 py-2.5 text-center">Att</th>
              <th className="px-3 py-2.5 text-right">COD</th>
              <th className="px-3 py-2.5">Lang</th>
              <th className="px-3 py-2.5">FSM State</th>
              <th className="px-3 py-2.5">Outcome</th>
              <th className="px-3 py-2.5">Mode</th>
              <th className="px-3 py-2.5 text-center">Turns</th>
              <th className="px-3 py-2.5 text-right">Cost</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {items.map((item) => {
              const isSelected = item.awb === selectedAwb;
              return (
                <tr
                  key={item.awb}
                  onClick={() => onSelectAwb(item.awb)}
                  className={`cursor-pointer transition ${
                    isSelected
                      ? "bg-sky-50/80 hover:bg-sky-50"
                      : "hover:bg-slate-50"
                  }`}
                >
                  <td className="px-3 py-2.5 font-mono font-semibold text-slate-900">
                    <div>{item.awb}</div>
                    <div className="font-sans text-[10px] font-normal text-slate-500">
                      {item.customer_masked_name} · {item.customer_masked_phone}
                    </div>
                  </td>
                  <td className="px-3 py-2.5 font-medium text-slate-800">
                    {item.brand_name}
                  </td>
                  <td className="px-3 py-2.5">
                    <span className="inline-flex rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[11px] font-medium text-slate-700">
                      {item.failure_reason}
                    </span>
                  </td>
                  <td className="px-3 py-2.5 text-center font-mono text-slate-700">
                    #{item.attempt_no}
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-slate-800">
                    {item.cod_amount > 0 ? `₹${item.cod_amount}` : "Prepaid"}
                  </td>
                  <td className="px-3 py-2.5">
                    {item.active_language ? (
                      <span className="inline-flex rounded-full bg-violet-50 px-2 py-0.5 text-[11px] font-medium text-violet-700">
                        {item.active_language}
                      </span>
                    ) : (
                      <span className="text-slate-400">—</span>
                    )}
                  </td>
                  <td className="px-3 py-2.5">
                    <span
                      className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium ${getFsmBadgeTone(
                        item.fsm_state
                      )}`}
                    >
                      {item.fsm_state ?? "UNCONTACTED"}
                    </span>
                  </td>
                  <td className="px-3 py-2.5">
                    <span
                      className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium ${getOutcomeBadgeTone(
                        item.outcome_class
                      )}`}
                    >
                      {item.outcome_class ?? "—"}
                    </span>
                  </td>
                  <td className="px-3 py-2.5">
                    {item.handler_mode === "HUMAN" ? (
                      <span className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                        <User className="h-3 w-3" />
                        HUMAN
                      </span>
                    ) : item.handler_mode === "BOT" ? (
                      <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                        <Bot className="h-3 w-3" />
                        BOT
                      </span>
                    ) : (
                      <span className="text-slate-400">—</span>
                    )}
                  </td>
                  <td className="px-3 py-2.5 text-center font-mono text-slate-700">
                    {item.turn_count}
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-slate-700">
                    {formatInr(item.estimated_cost_inr, 2)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="flex items-center justify-between border-t border-slate-200 bg-slate-50/70 px-3 py-2 text-xs text-slate-600">
        <div>
          Showing <strong>{items.length}</strong> of <strong>{total}</strong> shipments
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => onPageChange(page - 1)}
            className="inline-flex items-center rounded border border-slate-200 bg-white px-2 py-1 hover:bg-slate-50 disabled:opacity-40"
            aria-label="Previous page"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <span className="px-2 font-mono text-[11px]">
            Page {page} / {totalPages}
          </span>
          <button
            type="button"
            disabled={page >= totalPages}
            onClick={() => onPageChange(page + 1)}
            className="inline-flex items-center rounded border border-slate-200 bg-white px-2 py-1 hover:bg-slate-50 disabled:opacity-40"
            aria-label="Next page"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
}
