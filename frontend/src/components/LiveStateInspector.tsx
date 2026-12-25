"use client";

import React from "react";
import { ChevronRight, Cpu, PanelRightClose, PanelRightOpen } from "lucide-react";
import { AuditTimeline } from "@/components/AuditTimeline";
import { formatInr, getFsmBadgeTone, getOutcomeBadgeTone } from "@/lib/formatters";
import type {
  FsmState,
  HandlerMode,
  LanguageCode,
  OpsConversationSummary,
  OpsEventOut,
  OpsShipmentDetailResponse,
  OutcomeClass,
} from "@/lib/types";

interface LiveStateInspectorProps {
  collapsed: boolean;
  onToggleCollapse: () => void;
  awb: string | null;
  fsmState: FsmState | null;
  outcomeClass: OutcomeClass | null;
  handlerMode: HandlerMode | null;
  activeLanguage: LanguageCode | null;
  activeScript: string | null;
  detail: OpsShipmentDetailResponse | null;
  events: OpsEventOut[];
}

export function LiveStateInspector({
  collapsed,
  onToggleCollapse,
  awb,
  fsmState,
  outcomeClass,
  handlerMode,
  activeLanguage,
  activeScript,
  detail,
  events,
}: LiveStateInspectorProps) {
  if (collapsed) {
    return (
      <div className="flex flex-col items-center rounded-xl border border-slate-200 bg-white p-2 shadow-2xs">
        <button
          type="button"
          onClick={onToggleCollapse}
          aria-label="Expand Live Engine Inspector"
          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100"
        >
          <PanelRightOpen className="h-4 w-4" />
          <span className="hidden sm:inline">Inspector</span>
        </button>
      </div>
    );
  }

  const conv: OpsConversationSummary | null = detail?.conversation ?? null;

  return (
    <aside
      aria-label="Live Engine Inspector"
      className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-2xs"
    >
      <div className="flex items-center justify-between border-b border-slate-100 pb-2.5">
        <div className="flex items-center gap-2">
          <Cpu className="h-4 w-4 text-indigo-600" />
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-700">
            Live Engine Inspector
          </h2>
        </div>
        <button
          type="button"
          onClick={onToggleCollapse}
          aria-label="Collapse Live Engine Inspector"
          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-100"
        >
          <PanelRightClose className="h-3.5 w-3.5" />
          Hide
        </button>
      </div>

      {!awb ? (
        <div className="py-10 text-center text-xs text-slate-500">
          Select or enter an AWB and start a conversation to inspect live FSM transitions, TMS mutations, and audit events.
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2 text-xs">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
              <div className="text-[10px] font-semibold uppercase text-slate-500">
                FSM State
              </div>
              <div className="mt-1">
                <span
                  className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-semibold ${getFsmBadgeTone(
                    fsmState
                  )}`}
                >
                  {fsmState ?? "—"}
                </span>
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
              <div className="text-[10px] font-semibold uppercase text-slate-500">
                Outcome Class
              </div>
              <div className="mt-1">
                <span
                  className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-semibold ${getOutcomeBadgeTone(
                    outcomeClass
                  )}`}
                >
                  {outcomeClass ?? "—"}
                </span>
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
              <div className="text-[10px] font-semibold uppercase text-slate-500">
                Handler Mode
              </div>
              <div className="mt-1 font-mono font-semibold text-slate-900">
                {handlerMode ?? "—"}
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
              <div className="text-[10px] font-semibold uppercase text-slate-500">
                Language / Script
              </div>
              <div className="mt-1 font-mono text-slate-900">
                {activeLanguage ?? "—"} / {activeScript ?? "—"}
              </div>
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 text-xs">
            <div className="mb-1.5 flex items-center justify-between text-[10px] font-semibold uppercase text-slate-500">
              <span>Token &amp; INR Cost</span>
              <span className="font-mono text-slate-800">
                {conv ? formatInr(conv.estimated_cost_inr, 4) : "—"}
              </span>
            </div>
            <div className="flex items-center justify-between font-mono text-[11px] text-slate-600">
              <span>Turns: {conv?.turn_count ?? "—"}</span>
              <span>
                Tokens: {conv?.total_input_tokens ?? 0} in /{" "}
                {conv?.total_output_tokens ?? 0} out
              </span>
            </div>
            {conv?.pending_action && (
              <div className="mt-2 border-t border-slate-200 pt-1.5">
                <div className="flex items-center gap-1 text-[10px] font-semibold uppercase text-slate-500">
                  <ChevronRight className="h-3 w-3" />
                  pending_action
                </div>
                <pre className="mt-1 overflow-x-auto rounded bg-slate-900 p-2 font-mono text-[10px] text-slate-100">
                  {JSON.stringify(conv.pending_action, null, 2)}
                </pre>
              </div>
            )}
          </div>

          {detail && (
            <div className="rounded-lg border border-sky-200 bg-sky-50/40 p-2.5 text-xs">
              <div className="mb-1.5 text-[10px] font-semibold uppercase text-sky-800">
                Live TMS State
              </div>
              <div className="grid grid-cols-2 gap-x-2 gap-y-1 text-[11px]">
                <span className="text-slate-500">Status:</span>
                <span className="font-mono font-semibold text-slate-900">
                  {detail.live_status}
                </span>
                <span className="text-slate-500">Payment:</span>
                <span className="font-mono font-semibold text-slate-900">
                  {detail.live_payment_mode}
                </span>
                <span className="text-slate-500">Schedule:</span>
                <span className="font-mono text-slate-900">
                  {detail.scheduled_date
                    ? `${detail.scheduled_date} (${detail.scheduled_slot ?? "—"})`
                    : "—"}
                </span>
                <span className="text-slate-500">Pincode:</span>
                <span className="font-mono text-slate-900">
                  {detail.live_pincode ?? detail.original_pincode}
                </span>
                <span className="text-slate-500">Opt-out:</span>
                <span className="font-mono text-slate-900">
                  {detail.is_opted_out ? "YES" : "NO"}
                </span>
              </div>
            </div>
          )}

          <div className="max-h-[340px] overflow-y-auto pr-1">
            <AuditTimeline events={events} compact />
          </div>
        </>
      )}
    </aside>
  );
}
