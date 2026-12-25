"use client";

import React from "react";
import { AlertTriangle, ArrowRightLeft, Info, Loader2, X } from "lucide-react";
import { AuditTimeline } from "@/components/AuditTimeline";
import { ConversationView } from "@/components/ConversationView";
import { formatInr, getFsmBadgeTone, getOutcomeBadgeTone } from "@/lib/formatters";
import type { OpsShipmentDetailResponse } from "@/lib/types";

interface ShipmentDetailPanelProps {
  detail: OpsShipmentDetailResponse | null;
  loading: boolean;
  includeRaw: boolean;
  togglingMode: boolean;
  sendingMessage: boolean;
  onClose: () => void;
  onToggleIncludeRaw: () => void;
  onTakeover: () => Promise<void>;
  onRelease: () => Promise<void>;
  onSendMessage: (text: string) => Promise<boolean>;
}

export function ShipmentDetailPanel({
  detail,
  loading,
  includeRaw,
  togglingMode,
  sendingMessage,
  onClose,
  onToggleIncludeRaw,
  onTakeover,
  onRelease,
  onSendMessage,
}: ShipmentDetailPanelProps) {
  if (loading && !detail) {
    return (
      <div className="flex h-64 items-center justify-center rounded-xl border border-slate-200 bg-white">
        <div className="flex items-center gap-2 text-xs text-slate-500">
          <Loader2 className="h-4 w-4 animate-spin" />
          Loading shipment workspace...
        </div>
      </div>
    );
  }

  if (!detail) {
    return null;
  }

  const isLocalResolvedWhileNdrOpen =
    detail.live_status === "NDR" &&
    (detail.live_payment_mode === "PREPAID_PENDING" || detail.is_opted_out);

  return (
    <aside
      aria-label={`Shipment Detail ${detail.awb}`}
      className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4"
    >
      <div className="flex items-start justify-between gap-3 border-b border-slate-200 pb-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="font-mono text-base font-bold text-slate-900">
              {detail.awb}
            </h2>
            <span className="rounded bg-slate-200 px-2 py-0.5 text-[11px] font-semibold text-slate-800">
              {detail.brand_name}
            </span>
            {detail.conversation && (
              <span
                className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${getFsmBadgeTone(
                  detail.conversation.fsm_state
                )}`}
              >
                {detail.conversation.fsm_state}
              </span>
            )}
            {detail.conversation?.outcome_class && (
              <span
                className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${getOutcomeBadgeTone(
                  detail.conversation.outcome_class
                )}`}
              >
                {detail.conversation.outcome_class}
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-slate-500">
            NDR ID: <span className="font-mono">{detail.ndr_id ?? "—"}</span> · Customer:{" "}
            {detail.customer_masked_name} ({detail.customer_masked_phone})
          </p>
        </div>

        <button
          type="button"
          onClick={onClose}
          aria-label="Close detail panel"
          className="rounded-lg border border-slate-200 bg-white p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Snapshot vs Live TMS Card */}
      <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs">
        <div className="mb-2.5 flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-700">
            <ArrowRightLeft className="h-3.5 w-3.5 text-sky-600" />
            <span>NDR Snapshot vs. Live TMS State</span>
          </div>
          {detail.conversation && (
            <span className="font-mono text-[11px] text-slate-500">
              Cost: {formatInr(detail.conversation.estimated_cost_inr, 4)} (
              {detail.conversation.total_input_tokens} in /{" "}
              {detail.conversation.total_output_tokens} out)
            </span>
          )}
        </div>

        {isLocalResolvedWhileNdrOpen && (
          <div className="mb-3 flex items-start gap-2 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs text-indigo-900">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
            <div>
              <strong>Resolved Locally While NDR Open:</strong>{" "}
              {detail.is_opted_out
                ? "Customer is opted out (OPTED_OUT) in TMS; NDR remains open in queue without further bot outreach."
                : "Payment mode transitioned to PREPAID_PENDING; TMS keeps live_status=NDR until payment settles."}
            </div>
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
            <div className="mb-2 font-semibold text-slate-700">
              Immutable NDR Snapshot
            </div>
            <dl className="space-y-1.5">
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Original Reason</dt>
                <dd className="font-mono font-medium text-slate-900">
                  {detail.failure_reason}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Attempt #</dt>
                <dd className="font-mono text-slate-900">#{detail.attempt_no}</dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">COD Amount</dt>
                <dd className="font-mono text-slate-900">
                  {detail.cod_amount > 0 ? `₹${detail.cod_amount}` : "₹0 (Prepaid)"}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Orig Pincode / City</dt>
                <dd className="font-mono text-slate-900">
                  {detail.original_pincode}
                  {detail.city ? ` (${detail.city})` : ""}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Orig Address</dt>
                <dd className="text-right font-mono text-slate-700">
                  {detail.original_address_masked}
                </dd>
              </div>
            </dl>
          </div>

          <div className="rounded-lg border border-sky-200 bg-sky-50/40 p-3 text-xs">
            <div className="mb-2 font-semibold text-slate-800">
              Live TMS State
            </div>
            <dl className="space-y-1.5">
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Live Status</dt>
                <dd className="font-mono font-semibold text-slate-900">
                  {detail.live_status}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Live Payment Mode</dt>
                <dd
                  className={`font-mono font-semibold ${
                    detail.live_payment_mode === "PREPAID_PENDING"
                      ? "text-indigo-700"
                      : "text-slate-900"
                  }`}
                >
                  {detail.live_payment_mode}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Scheduled Slot</dt>
                <dd className="font-mono text-slate-900">
                  {detail.scheduled_date
                    ? `${detail.scheduled_date} (${detail.scheduled_slot ?? "—"})`
                    : "—"}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Live Pincode</dt>
                <dd className="font-mono text-slate-900">
                  {detail.live_pincode ?? detail.original_pincode}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Opted Out</dt>
                <dd>
                  {detail.is_opted_out ? (
                    <span className="inline-flex items-center gap-1 rounded bg-rose-100 px-1.5 py-0.5 font-semibold text-rose-700">
                      <AlertTriangle className="h-3 w-3" />
                      OPTED_OUT
                    </span>
                  ) : (
                    <span className="text-slate-600">No</span>
                  )}
                </dd>
              </div>
            </dl>
          </div>
        </div>
      </div>

      {/* Conversation Thread + Human Takeover */}
      <ConversationView
        awb={detail.awb}
        conversation={detail.conversation}
        messages={detail.messages}
        includeRaw={includeRaw}
        togglingMode={togglingMode}
        sendingMessage={sendingMessage}
        onToggleIncludeRaw={onToggleIncludeRaw}
        onTakeover={onTakeover}
        onRelease={onRelease}
        onSendMessage={onSendMessage}
      />

      {/* TMS Mutations Ledger */}
      {detail.mutations.length > 0 && (
        <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-700">
            TMS Mutations ({detail.mutations.length})
          </h3>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[11px]">
              <thead>
                <tr className="border-b border-slate-100 text-slate-500">
                  <th className="py-1.5 pr-2">Action</th>
                  <th className="py-1.5 pr-2">Status</th>
                  <th className="py-1.5 pr-2">HTTP</th>
                  <th className="py-1.5 pr-2">Attempts</th>
                  <th className="py-1.5">Replay</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-mono">
                {detail.mutations.map((m) => (
                  <tr key={m.id}>
                    <td className="py-1.5 pr-2 font-semibold text-slate-800">
                      {m.action_type}
                    </td>
                    <td className="py-1.5 pr-2">{m.status}</td>
                    <td className="py-1.5 pr-2">{m.http_status ?? "—"}</td>
                    <td className="py-1.5 pr-2">{m.attempts}</td>
                    <td className="py-1.5">
                      {m.idempotent_replay ? "Yes" : "No"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Immutable Audit Timeline (M4) */}
      <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs">
        <AuditTimeline events={detail.events} />
      </div>
    </aside>
  );
}
