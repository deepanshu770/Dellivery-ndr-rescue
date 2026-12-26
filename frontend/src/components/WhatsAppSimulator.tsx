"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { AlertCircle, ArrowLeft, Play, X } from "lucide-react";
import { LiveStateInspector } from "@/components/LiveStateInspector";
import { WhatsAppFrame } from "@/components/WhatsAppFrame";
import { usePolling } from "@/hooks/usePolling";
import {
  fetchOpsShipmentDetail,
  fetchOpsShipments,
  sendChatMessage,
  startChatConversation,
} from "@/lib/api";
import {
  TERMINAL_FSM_STATES,
  type ChatMessageItem,
  type FsmState,
  type HandlerMode,
  type LanguageCode,
  type OpsEventOut,
  type OpsShipmentDetailResponse,
  type OpsShipmentListItem,
  type OutcomeClass,
} from "@/lib/types";

export function WhatsAppSimulator() {
  const searchParams = useSearchParams();
  const queryAwb = searchParams?.get("awb")?.trim() ?? "";

  const [shipments, setShipments] = useState<OpsShipmentListItem[]>([]);
  const [awbInput, setAwbInput] = useState<string>(queryAwb);

  const [conversationId, setConversationId] = useState<string | null>(null);
  const [activeAwb, setActiveAwb] = useState<string | null>(null);
  const [fsmState, setFsmState] = useState<FsmState | null>(null);
  const [outcomeClass, setOutcomeClass] = useState<OutcomeClass | null>(null);
  const [handlerMode, setHandlerMode] = useState<HandlerMode | null>(null);
  const [activeLanguage, setActiveLanguage] = useState<LanguageCode | null>(null);
  const [activeScript, setActiveScript] = useState<string | null>(null);

  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [events, setEvents] = useState<OpsEventOut[]>([]);
  const [detail, setDetail] = useState<OpsShipmentDetailResponse | null>(null);

  const [draft, setDraft] = useState<string>("");
  const [instantSend, setInstantSend] = useState<boolean>(false);
  const [inspectorCollapsed, setInspectorCollapsed] = useState<boolean>(false);

  const [starting, setStarting] = useState<boolean>(false);
  const [sending, setSending] = useState<boolean>(false);
  const sendingRef = useRef<boolean>(false);
  const autoStartedAwbRef = useRef<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      const res = await fetchOpsShipments(
        { page: 1, per_page: 100 },
        { signal: controller.signal }
      );
      if (res.ok) {
        setShipments(res.data.items);
      }
    })();
    return () => controller.abort();
  }, []);

  const refreshDetail = useCallback(
    async (awb: string, signal?: AbortSignal) => {
      const res = await fetchOpsShipmentDetail(awb, true, { signal });
      if (!res.ok) {
        return;
      }
      const d = res.data;
      setDetail(d);
      setEvents(d.events);
      if (d.conversation) {
        setFsmState(d.conversation.fsm_state);
        setOutcomeClass(d.conversation.outcome_class);
        setHandlerMode(d.conversation.handler_mode);
        setActiveLanguage(d.conversation.active_language);
        setActiveScript(d.conversation.active_script);
      }
      if (d.messages.length > 0) {
        setMessages((prev) => {
          const byId = new Map(prev.map((item) => [item.id, item]));
          return d.messages.map((m) => {
            const existing = byId.get(m.id);
            return {
              id: m.id,
              direction: m.direction,
              sender: m.sender,
              text: existing?.text ?? m.raw_text ?? m.masked_text,
              masked_text: m.masked_text,
              created_at: m.created_at,
            };
          });
        });
      }
    },
    []
  );

  const handleStartConversation = useCallback(
    async (targetAwb: string) => {
      const trimmed = targetAwb.trim();
      if (!trimmed || starting) {
        return;
      }
      setStarting(true);
      setErrorBanner(null);

      const res = await startChatConversation(trimmed);
      setStarting(false);

      if (!res.ok) {
        setErrorBanner(res.error.message);
        return;
      }

      setConversationId(res.data.conversation_id);
      setActiveAwb(res.data.awb);
      setAwbInput(res.data.awb);
      setFsmState(res.data.fsm_state);
      setOutcomeClass(res.data.outcome_class);
      setHandlerMode(res.data.handler_mode);
      setActiveLanguage(res.data.active_language);
      setActiveScript(res.data.active_script);
      setMessages(res.data.messages ?? []);
      setEvents(res.data.events ?? []);
      await refreshDetail(res.data.awb);
    },
    [refreshDetail, starting]
  );

  // Auto-load existing conversation (or start one if none exists) when ?awb=... is present
  useEffect(() => {
    if (!queryAwb || autoStartedAwbRef.current === queryAwb) {
      return;
    }
    autoStartedAwbRef.current = queryAwb;
    setAwbInput(queryAwb);
    void (async () => {
      setStarting(true);
      const existing = await fetchOpsShipmentDetail(queryAwb, true);
      if (existing.ok && existing.data.conversation) {
        const d = existing.data;
        const conv = d.conversation!;
        setConversationId(conv.id);
        setActiveAwb(d.awb);
        setFsmState(conv.fsm_state);
        setOutcomeClass(conv.outcome_class);
        setHandlerMode(conv.handler_mode);
        setActiveLanguage(conv.active_language);
        setActiveScript(conv.active_script);
        setDetail(d);
        setEvents(d.events);
        setMessages(
          d.messages.map((m) => ({
            id: m.id,
            direction: m.direction,
            sender: m.sender,
            text: m.raw_text ?? m.masked_text,
            masked_text: m.masked_text,
            created_at: m.created_at,
          }))
        );
        setStarting(false);
        return;
      }
      setStarting(false);
      await handleStartConversation(queryAwb);
    })();
  }, [queryAwb, handleStartConversation]);

  const isTerminal = fsmState !== null && TERMINAL_FSM_STATES.has(fsmState);

  const pollTick = useCallback(
    async (signal: AbortSignal) => {
      if (!activeAwb) return;
      await refreshDetail(activeAwb, signal);
    },
    [activeAwb, refreshDetail]
  );

  usePolling({
    enabled: Boolean(activeAwb && conversationId && !isTerminal),
    intervalMs: 2500,
    onTick: pollTick,
  });

  const handleSend = async (overrideText?: string) => {
    const textToSend = (overrideText ?? draft).trim();
    if (!conversationId || !textToSend || sendingRef.current) {
      return;
    }

    sendingRef.current = true;
    setSending(true);
    setErrorBanner(null);
    if (overrideText === undefined) {
      setDraft("");
    }

    const res = await sendChatMessage(conversationId, textToSend);
    sendingRef.current = false;
    setSending(false);

    if (!res.ok) {
      setErrorBanner(res.error.message);
      return;
    }

    setFsmState(res.data.fsm_state);
    setOutcomeClass(res.data.outcome_class);
    setHandlerMode(res.data.handler_mode);
    setActiveLanguage(res.data.active_language);
    setActiveScript(res.data.active_script);

    // Handle silent no-reply responses (e.g. HUMAN takeover or terminal state returning empty messages)
    if (Array.isArray(res.data.messages) && res.data.messages.length > 0) {
      setMessages(res.data.messages);
    }
    if (Array.isArray(res.data.events)) {
      setEvents(res.data.events);
    }
    if (activeAwb) {
      await refreshDetail(activeAwb);
    }
  };

  const selectedBrand =
    detail?.brand_name ??
    shipments.find((s) => s.awb === (activeAwb ?? awbInput.trim()))?.brand_name ??
    null;

  return (
    <div className="space-y-4">
      {/* Top Picker Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs">
        <div className="flex flex-1 flex-wrap items-center gap-2.5">
          <Link
            href="/ops"
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Ops Console
          </Link>

          <select
            aria-label="Select synced shipment"
            value={
              shipments.some((s) => s.awb === awbInput) ? awbInput : ""
            }
            onChange={(e) => setAwbInput(e.target.value)}
            className="min-w-[260px] rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-800 focus:border-emerald-500 focus:outline-none"
          >
            <option value="">Choose synced shipment ({shipments.length})...</option>
            {shipments.map((s) => (
              <option key={s.awb} value={s.awb}>
                {s.awb} · {s.brand_name} · {s.failure_reason}
              </option>
            ))}
          </select>

          <input
            type="text"
            value={awbInput}
            onChange={(e) => setAwbInput(e.target.value)}
            placeholder="Or enter AWB manually (e.g. DLVR0001)..."
            aria-label="Manual AWB input"
            className="min-w-[220px] flex-1 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:bg-white focus:outline-none sm:max-w-[260px]"
          />

          <button
            type="button"
            disabled={!awbInput.trim() || starting}
            onClick={() => void handleStartConversation(awbInput)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#075E54] px-3.5 py-1.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-[#064e46] disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {starting ? "Starting..." : "Start / Resume Chat"}
          </button>
        </div>
      </div>

      {errorBanner && (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs font-medium text-rose-800"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
            <span>{errorBanner}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorBanner(null)}
            aria-label="Dismiss error"
            className="rounded p-1 hover:bg-rose-100"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Main Split Workspace */}
      <div
        className={`grid grid-cols-1 gap-4 ${
          inspectorCollapsed ? "lg:grid-cols-[1fr_auto]" : "lg:grid-cols-12"
        }`}
      >
        <div className={inspectorCollapsed ? "" : "lg:col-span-7"}>
          <WhatsAppFrame
            awb={activeAwb}
            brandName={selectedBrand}
            fsmState={fsmState}
            handlerMode={handlerMode}
            messages={messages}
            draft={draft}
            sending={sending}
            starting={starting}
            instantSend={instantSend}
            onDraftChange={setDraft}
            onToggleInstantSend={() => setInstantSend((v) => !v)}
            onSelectChip={(text) => setDraft(text)}
            onSend={handleSend}
          />
        </div>

        <div className={inspectorCollapsed ? "" : "lg:col-span-5"}>
          <LiveStateInspector
            collapsed={inspectorCollapsed}
            onToggleCollapse={() => setInspectorCollapsed((v) => !v)}
            awb={activeAwb}
            fsmState={fsmState}
            outcomeClass={outcomeClass}
            handlerMode={handlerMode}
            activeLanguage={activeLanguage}
            activeScript={activeScript}
            detail={detail}
            events={events}
          />
        </div>
      </div>
    </div>
  );
}
