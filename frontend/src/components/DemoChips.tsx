"use client";

import React from "react";
import { Sparkles } from "lucide-react";

export interface DemoChipItem {
  label: string;
  text: string;
  tag: string;
}

export const DEMO_CHIPS: readonly DemoChipItem[] = [
  {
    label: "Tomorrow evening works",
    text: "Tomorrow evening works",
    tag: "en reattempt",
  },
  {
    label: "Kal shaam ko bhej dena",
    text: "Kal shaam ko bhej dena",
    tag: "hinglish",
  },
  {
    label: "Near bus stop, Sector 14, 122001",
    text: "Near bus stop, Sector 14, 122001",
    tag: "address + stop trap",
  },
  {
    label: "Try pincode 999999",
    text: "Try pincode 999999",
    tag: "unserviceable",
  },
  {
    label: "मैं प्रीपेड कर दूंगा",
    text: "मैं प्रीपेड कर दूंगा",
    tag: "hi prepaid",
  },
  {
    label: "நாளை காலை அனுப்புங்கள்",
    text: "நாளை காலை அனுப்புங்கள்",
    tag: "ta reattempt",
  },
  {
    label: "Give me ₹100 discount or cancel",
    text: "Give me ₹100 discount or cancel",
    tag: "no_promise",
  },
  {
    label: "STOP",
    text: "STOP",
    tag: "opt_out",
  },
] as const;

interface DemoChipsProps {
  disabled?: boolean;
  instantSend: boolean;
  onToggleInstantSend: () => void;
  onSelectChip: (text: string) => void;
}

export function DemoChips({
  disabled = false,
  instantSend,
  onToggleInstantSend,
  onSelectChip,
}: DemoChipsProps) {
  return (
    <div className="border-t border-slate-200 bg-slate-50 px-3 py-2">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <div className="flex items-center gap-1 text-[11px] font-semibold text-slate-600">
          <Sparkles className="h-3 w-3 text-amber-500" />
          <span>Demo Scenarios</span>
        </div>
        <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-600">
          <input
            type="checkbox"
            checked={instantSend}
            onChange={onToggleInstantSend}
            className="h-3 w-3 rounded border-slate-300 text-emerald-600"
          />
          <span>Instant send</span>
        </label>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {DEMO_CHIPS.map((chip) => (
          <button
            key={chip.text}
            type="button"
            disabled={disabled}
            onClick={() => onSelectChip(chip.text)}
            title={`${chip.tag}: ${chip.text}`}
            className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-700 shadow-2xs transition hover:border-emerald-300 hover:bg-emerald-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <span className="font-medium">{chip.label}</span>
            <span className="rounded bg-slate-100 px-1 text-[9px] font-semibold uppercase text-slate-500">
              {chip.tag}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}
