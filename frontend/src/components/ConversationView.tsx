"use client";

import React, { useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  Bot,
  ExternalLink,
  Eye,
  EyeOff,
  Lock,
  Send,
  Shield,
  UserCheck,
} from "lucide-react";
import { formatTimestamp } from "@/lib/formatters";
import type {
  OpsConversationSummary,
  OpsMessageOut,
} from "@/lib/types";

interface ConversationViewProps {
  awb: string;
  conversation: OpsConversationSummary | null;
  messages: OpsMessageOut[];
  includeRaw: boolean;
  togglingMode: boolean;
  sendingMessage: boolean;
  onToggleIncludeRaw: () => void;
  onTakeover: () => Promise<void>;
  onRelease: () => Promise<void>;
  onSendMessage: (text: string) => Promise<boolean>;
}

export function ConversationView({
  awb,
  conversation,
  messages,
  includeRaw,
  togglingMode,
  sendingMessage,
  onToggleIncludeRaw,
  onTakeover,
  onRelease,
  onSendMessage,
}: ConversationViewProps) {
  const [draft, setDraft] = useState("");

  const isHuman = conversation?.handler_mode === "HUMAN";
  const hasConversation = conversation !== null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text || !isHuman || sendingMessage) {
      return;
    }
    const ok = await onSendMessage(text);
    if (ok) {
      setDraft("");
    }
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
        <div className="flex items-center gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-700">
            Conversation Thread
          </h3>
          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
            <Shield className="h-3 w-3" />
            {includeRaw ? "Raw PII View" : "PII Masked"}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onToggleIncludeRaw}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-100"
            title="Opt-in raw PII reveal for authorized ops review"
          >
            {includeRaw ? (
              <>
                <EyeOff className="h-3 w-3" />
                Mask PII
              </>
            ) : (
              <>
                <Eye className="h-3 w-3" />
                Reveal Raw PII
              </>
            )}
          </button>

          <Link
            href={`/simulator?awb=${encodeURIComponent(awb)}`}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
          >
            Open in WhatsApp Simulator
            <ExternalLink className="h-3 w-3" />
          </Link>

          {hasConversation &&
            (isHuman ? (
              <button
                type="button"
                disabled={togglingMode}
                onClick={() => void onRelease()}
                className="inline-flex items-center gap-1 rounded-lg border border-teal-300 bg-teal-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-teal-700 disabled:cursor-not-allowed disabled:opacity-60"
              >
                <Bot className="h-3 w-3" />
                {togglingMode ? "Releasing..." : "Release to Bot"}
              </button>
            ) : (
              <button
                type="button"
                disabled={togglingMode}
                onClick={() => void onTakeover()}
                className="inline-flex items-center gap-1 rounded-lg border border-amber-400 bg-amber-500 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-600 disabled:cursor-not-allowed disabled:opacity-60"
              >
                <UserCheck className="h-3 w-3" />
                {togglingMode ? "Taking Over..." : "Take Over"}
              </button>
            ))}
        </div>
      </div>

      {isHuman && (
        <div className="mt-2.5 flex items-center gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-900">
          <AlertCircle className="h-4 w-4 shrink-0 text-amber-600" />
          <span>AI Paused — Human Ops in Control</span>
        </div>
      )}

      {!hasConversation ? (
        <div className="py-8 text-center text-xs text-slate-500">
          No conversation started yet. Open in WhatsApp Simulator to initiate outreach.
        </div>
      ) : (
        <>
          <div className="mt-3 max-h-[340px] space-y-2.5 overflow-y-auto pr-1">
            {messages.length === 0 ? (
              <div className="py-6 text-center text-xs text-slate-400">
                No messages recorded yet.
              </div>
            ) : (
              messages.map((m) => {
                const isCustomer = m.sender === "CUSTOMER";
                const isOps = m.sender === "OPS";
                const isSystem = m.sender === "SYSTEM";
                const displayText =
                  includeRaw && m.raw_text ? m.raw_text : m.masked_text;

                if (isSystem) {
                  return (
                    <div key={m.id} className="flex justify-center">
                      <div className="rounded-full bg-slate-100 px-3 py-1 text-[11px] text-slate-600">
                        SYSTEM: {displayText}
                      </div>
                    </div>
                  );
                }

                return (
                  <div
                    key={m.id}
                    className={`flex flex-col ${
                      isCustomer ? "items-start" : "items-end"
                    }`}
                  >
                    <div
                      className={`max-w-[85%] rounded-xl px-3 py-2 text-xs shadow-2xs ${
                        isCustomer
                          ? "border border-slate-200 bg-slate-50 text-slate-900"
                          : isOps
                            ? "border border-amber-200 bg-amber-50 text-amber-950"
                            : "bg-slate-900 text-white"
                      }`}
                    >
                      <div className="mb-1 flex items-center justify-between gap-3 text-[10px] opacity-75">
                        <span className="font-semibold">{m.sender}</span>
                        <span>
                          {m.detected_language ?? "—"}
                          {m.detected_script ? `/${m.detected_script}` : ""} ·{" "}
                          {formatTimestamp(m.created_at)}
                        </span>
                      </div>
                      <p className="whitespace-pre-wrap leading-relaxed">
                        {displayText}
                      </p>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          <form onSubmit={handleSubmit} className="mt-3 border-t border-slate-100 pt-2.5">
            {!isHuman && (
              <div className="mb-1.5 flex items-center gap-1.5 text-[11px] text-slate-500">
                <Lock className="h-3 w-3" />
                <span>Click Take Over to reply manually</span>
              </div>
            )}
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                disabled={!isHuman || sendingMessage}
                placeholder={
                  isHuman
                    ? "Type manual WhatsApp reply as Ops..."
                    : "Locked — BOT mode active"
                }
                aria-label="Ops reply message"
                className="flex-1 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-amber-400 focus:outline-none disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
              />
              <button
                type="submit"
                disabled={!isHuman || sendingMessage || !draft.trim()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-2 text-xs font-semibold text-white hover:bg-amber-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                {sendingMessage ? "Sending..." : "Send"}
              </button>
            </div>
          </form>
        </>
      )}
    </div>
  );
}
