"use client";

import React, { useEffect, useRef } from "react";
import { Bot, CheckCheck, Lock, Send, ShieldAlert, UserCheck } from "lucide-react";
import { DemoChips } from "@/components/DemoChips";
import { formatShortTime } from "@/lib/formatters";
import {
  TERMINAL_FSM_STATES,
  type ChatMessageItem,
  type FsmState,
  type HandlerMode,
} from "@/lib/types";

interface WhatsAppFrameProps {
  awb: string | null;
  brandName: string | null;
  fsmState: FsmState | null;
  handlerMode: HandlerMode | null;
  messages: ChatMessageItem[];
  draft: string;
  sending: boolean;
  starting: boolean;
  instantSend: boolean;
  onDraftChange: (val: string) => void;
  onToggleInstantSend: () => void;
  onSelectChip: (text: string) => void;
  onSend: (text?: string) => Promise<void>;
}

export function WhatsAppFrame({
  awb,
  brandName,
  fsmState,
  handlerMode,
  messages,
  draft,
  sending,
  starting,
  instantSend,
  onDraftChange,
  onToggleInstantSend,
  onSelectChip,
  onSend,
}: WhatsAppFrameProps) {
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (messages.length === 0 && !sending) {
      return;
    }
    const el = scrollContainerRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [messages.length, sending]);

  const isTerminal = fsmState !== null && TERMINAL_FSM_STATES.has(fsmState);
  const isHuman = handlerMode === "HUMAN";
  const hasActiveSession = Boolean(awb && fsmState);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!hasActiveSession || sending || !draft.trim()) {
      return;
    }
    await onSend();
  };

  const handleChipClick = (text: string) => {
    if (instantSend && hasActiveSession && !sending) {
      void onSend(text);
    } else {
      onSelectChip(text);
      inputRef.current?.focus();
    }
  };

  return (
    <div className="flex h-[680px] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      {/* WhatsApp Header */}
      <div className="flex items-center justify-between gap-3 bg-[#075E54] px-4 py-3 text-white">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-full bg-emerald-500/25 font-bold text-white">
            {(brandName ?? "D")[0]?.toUpperCase()}
          </div>
          <div>
            <div className="text-sm font-semibold">
              {brandName ? `${brandName} · Dellivery Support` : "Dellivery NDR Support"}
            </div>
            <div className="font-mono text-[11px] text-emerald-100">
              {awb ? `AWB: ${awb}` : "Select or enter an AWB to begin"}
            </div>
          </div>
        </div>

        <div>
          {!hasActiveSession ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-white/15 px-2.5 py-1 text-[11px] font-medium text-white">
              Idle
            </span>
          ) : isTerminal ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-slate-900/40 px-2.5 py-1 text-[11px] font-medium text-slate-100">
              <Lock className="h-3 w-3" />
              Conversation Closed
            </span>
          ) : isHuman ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-amber-400 px-2.5 py-1 text-[11px] font-semibold text-amber-950">
              <UserCheck className="h-3 w-3" />
              Human Agent Connected
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-400 px-2.5 py-1 text-[11px] font-semibold text-emerald-950">
              <Bot className="h-3 w-3" />
              AI Active
            </span>
          )}
        </div>
      </div>

      {/* Chat Body */}
      <div
        ref={scrollContainerRef}
        className="whatsapp-wallpaper flex-1 space-y-2.5 overflow-y-auto p-4"
      >
        {!hasActiveSession && !starting && (
          <div className="mx-auto mt-16 max-w-sm rounded-xl border border-slate-200 bg-white/95 p-5 text-center shadow-2xs">
            <p className="text-xs font-semibold text-slate-800">
              WhatsApp Customer Channel Simulator
            </p>
            <p className="mt-1 text-xs text-slate-500">
              Choose an AWB above and click <strong>Start / Resume Chat</strong> to trigger the brand&apos;s opening WhatsApp NDR outreach.
            </p>
          </div>
        )}

        {starting && (
          <div className="mx-auto mt-12 w-fit rounded-full bg-white/90 px-4 py-1.5 text-xs font-medium text-slate-600 shadow-2xs">
            Starting conversation...
          </div>
        )}

        {messages.map((m) => {
          const isCustomer = m.sender === "CUSTOMER";
          const isOps = m.sender === "OPS";
          const isSystem = m.sender === "SYSTEM";

          if (isSystem) {
            return (
              <div key={m.id} className="flex justify-center">
                <div className="rounded-lg bg-[#fff8d6] px-3 py-1 text-[11px] font-medium text-slate-700 shadow-2xs">
                  {m.text || m.masked_text}
                </div>
              </div>
            );
          }

          return (
            <div
              key={m.id}
              className={`flex ${isCustomer ? "justify-end" : "justify-start"}`}
            >
              <div
                className={`max-w-[82%] rounded-xl px-3 py-2 text-[13px] shadow-2xs ${
                  isCustomer
                    ? "rounded-tr-none bg-[#d9fdd3] text-slate-900"
                    : isOps
                      ? "rounded-tl-none border border-amber-300 bg-amber-50 text-amber-950"
                      : "rounded-tl-none bg-white text-slate-900"
                }`}
              >
                {!isCustomer && (
                  <div className="mb-0.5 text-[10px] font-semibold uppercase tracking-wide text-emerald-700">
                    {isOps ? "Human Ops Agent" : "Dellivery Bot"}
                  </div>
                )}
                <p className="whitespace-pre-wrap leading-relaxed">
                  {m.text || m.masked_text}
                </p>
                <div className="mt-1 flex items-center justify-end gap-1 text-[10px] text-slate-500">
                  <span>{formatShortTime(m.created_at)}</span>
                  {isCustomer && <CheckCheck className="h-3 w-3 text-sky-600" />}
                </div>
              </div>
            </div>
          );
        })}

        {sending && (
          <div className="flex justify-start">
            <div className="rounded-xl rounded-tl-none bg-white px-3.5 py-2 text-xs text-slate-500 shadow-2xs">
              <span className="inline-flex items-center gap-1">
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-400" />
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-400 [animation-delay:120ms]" />
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-400 [animation-delay:240ms]" />
                <span className="ml-1">Typing...</span>
              </span>
            </div>
          </div>
        )}

        {isTerminal && (
          <div className="flex justify-center pt-1">
            <div className="inline-flex items-center gap-1.5 rounded-full border border-slate-300 bg-white/95 px-3 py-1 text-[11px] font-medium text-slate-700 shadow-2xs">
              <ShieldAlert className="h-3.5 w-3.5 text-slate-500" />
              <span>Status: {fsmState} — Conversation Closed</span>
            </div>
          </div>
        )}
      </div>

      {/* Demo Chips */}
      <DemoChips
        disabled={!hasActiveSession || sending}
        instantSend={instantSend}
        onToggleInstantSend={onToggleInstantSend}
        onSelectChip={handleChipClick}
      />

      {/* Composer */}
      <form
        onSubmit={handleSubmit}
        className="flex items-center gap-2 border-t border-slate-200 bg-[#f0f2f5] px-3 py-2.5"
      >
        <input
          ref={inputRef}
          type="text"
          value={draft}
          onChange={(e) => onDraftChange(e.target.value)}
          disabled={!hasActiveSession || sending}
          placeholder={
            !hasActiveSession
              ? "Start a conversation first..."
              : isHuman
                ? "Message human ops agent..."
                : "Type a WhatsApp customer reply..."
          }
          aria-label="Customer message input"
          className="flex-1 rounded-full border border-slate-200 bg-white px-4 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none disabled:cursor-not-allowed disabled:bg-slate-100"
        />
        <button
          type="submit"
          disabled={!hasActiveSession || sending || !draft.trim()}
          aria-label="Send message"
          className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-[#00a884] text-white shadow-2xs transition hover:bg-[#008f72] disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Send className="h-4 w-4" />
        </button>
      </form>
    </div>
  );
}
