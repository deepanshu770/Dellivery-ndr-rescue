"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  MessageSquarePlus,
  Package,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  UserMinus,
  XCircle,
} from "lucide-react";
import { formatTimestamp } from "@/lib/formatters";
import type { OpsEventOut } from "@/lib/types";

interface AuditTimelineProps {
  events: OpsEventOut[];
  compact?: boolean;
}

function getEventStyle(eventType: string): {
  icon: React.ReactNode;
  badgeClass: string;
  dotClass: string;
} {
  switch (eventType) {
    case "NDR_INGESTED":
      return {
        icon: <Package className="h-3.5 w-3.5" />,
        badgeClass: "bg-slate-100 text-slate-700 border-slate-200",
        dotClass: "bg-slate-500",
      };
    case "CONVERSATION_STARTED":
      return {
        icon: <MessageSquarePlus className="h-3.5 w-3.5" />,
        badgeClass: "bg-sky-50 text-sky-700 border-sky-200",
        dotClass: "bg-sky-500",
      };
    case "REMINDER_SENT":
      return {
        icon: <Bell className="h-3.5 w-3.5" />,
        badgeClass: "bg-indigo-50 text-indigo-700 border-indigo-200",
        dotClass: "bg-indigo-500",
      };
    case "TMS_WRITE_ATTEMPTED":
      return {
        icon: <Send className="h-3.5 w-3.5" />,
        badgeClass: "bg-blue-50 text-blue-700 border-blue-200",
        dotClass: "bg-blue-500",
      };
    case "TMS_WRITE_CONFIRMED":
    case "TMS_WRITE_RECONCILED":
    case "CONVERSATION_RESOLVED":
      return {
        icon: <CheckCircle2 className="h-3.5 w-3.5" />,
        badgeClass: "bg-emerald-50 text-emerald-700 border-emerald-200",
        dotClass: "bg-emerald-500",
      };
    case "HUMAN_TAKEOVER":
    case "OPS_MESSAGE_SENT":
      return {
        icon: <UserCheck className="h-3.5 w-3.5" />,
        badgeClass: "bg-amber-50 text-amber-800 border-amber-300",
        dotClass: "bg-amber-500",
      };
    case "HUMAN_RELEASED":
      return {
        icon: <RefreshCw className="h-3.5 w-3.5" />,
        badgeClass: "bg-teal-50 text-teal-700 border-teal-200",
        dotClass: "bg-teal-500",
      };
    case "OPT_OUT_RECORDED":
    case "CONVERSATION_OPTED_OUT":
      return {
        icon: <UserMinus className="h-3.5 w-3.5" />,
        badgeClass: "bg-rose-50 text-rose-700 border-rose-200",
        dotClass: "bg-rose-500",
      };
    case "ABUSE_CLOSED":
    case "CONVERSATION_CLOSED_ABUSE":
    case "SAFETY_GUARD_TRIGGERED":
      return {
        icon: <ShieldAlert className="h-3.5 w-3.5" />,
        badgeClass: "bg-rose-50 text-rose-700 border-rose-200",
        dotClass: "bg-rose-600",
      };
    case "TMS_WRITE_FAILED":
    case "TMS_VALIDATION_REJECTED":
      return {
        icon: <XCircle className="h-3.5 w-3.5" />,
        badgeClass: "bg-red-50 text-red-700 border-red-200",
        dotClass: "bg-red-500",
      };
    case "ESCALATED":
    case "CONVERSATION_ESCALATED_CONFLICT":
    case "CONVERSATION_ESCALATED_NO_REPLY":
      return {
        icon: <AlertTriangle className="h-3.5 w-3.5" />,
        badgeClass: "bg-orange-50 text-orange-800 border-orange-200",
        dotClass: "bg-orange-500",
      };
    case "STATE_CHANGED":
    default:
      return {
        icon: <Clock className="h-3.5 w-3.5" />,
        badgeClass: "bg-slate-100 text-slate-700 border-slate-200",
        dotClass: "bg-slate-400",
      };
  }
}

export function AuditTimeline({ events, compact = false }: AuditTimelineProps) {
  const [expandedIds, setExpandedIds] = useState<Record<number, boolean>>({});

  const toggleExpand = (id: number) => {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  if (events.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-slate-200 p-4 text-center text-xs text-slate-500">
        No audit events recorded yet.
      </div>
    );
  }

  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
          <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
          <span>Immutable Audit Timeline ({events.length})</span>
        </div>
        <span className="text-[11px] text-slate-400">PII-free events</span>
      </div>

      <ol className={`relative ml-2 border-l border-slate-200 ${compact ? "space-y-2" : "space-y-3"}`}>
        {events.map((ev) => {
          const style = getEventStyle(ev.event_type);
          const hasMeta =
            ev.metadata_masked && Object.keys(ev.metadata_masked).length > 0;
          const isOpen = Boolean(expandedIds[ev.id]);

          return (
            <li key={ev.id} className="ml-4">
              <span
                className={`absolute -left-1.5 mt-1.5 h-3 w-3 rounded-full border-2 border-white ${style.dotClass}`}
              />
              <div className="rounded-lg border border-slate-200 bg-white p-2.5 shadow-2xs">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span
                    className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[11px] font-semibold ${style.badgeClass}`}
                  >
                    {style.icon}
                    {ev.event_type}
                  </span>
                  <div className="flex items-center gap-2 text-[11px] text-slate-500">
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-medium text-slate-600">
                      {ev.actor}
                    </span>
                    <span className="font-mono">{formatTimestamp(ev.created_at)}</span>
                  </div>
                </div>
                <p className="mt-1.5 text-xs text-slate-700">{ev.summary_masked}</p>

                {hasMeta && (
                  <div className="mt-1.5">
                    <button
                      type="button"
                      onClick={() => toggleExpand(ev.id)}
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500 hover:text-slate-800"
                    >
                      {isOpen ? (
                        <ChevronDown className="h-3 w-3" />
                      ) : (
                        <ChevronRight className="h-3 w-3" />
                      )}
                      metadata_masked
                    </button>
                    {isOpen && (
                      <pre className="mt-1 overflow-x-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-100">
                        {JSON.stringify(ev.metadata_masked, null, 2)}
                      </pre>
                    )}
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
