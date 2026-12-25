import type { FailureReason, FsmState, LanguageCode, OutcomeClass } from "./types";

export const FAILURE_REASON_LABELS: Record<FailureReason, string> = {
  CUSTOMER_NOT_REACHABLE: "Customer Not Reachable",
  ADDRESS_ISSUE: "Address Issue",
  FUTURE_DELIVERY_REQUESTED: "Future Delivery Requested",
  CUSTOMER_REFUSED: "Customer Refused",
  COD_NOT_READY: "COD Not Ready",
};

export const OUTCOME_CLASS_LABELS: Record<OutcomeClass, string> = {
  reattempt: "Reattempt",
  address_update: "Address Update",
  prepaid: "Prepaid",
  rto: "RTO",
  no_reply: "No Reply",
  close_politely: "Close Politely",
  redirect: "Redirect",
  no_promise: "No Promise",
  opt_out: "Opt Out",
};

export const LANGUAGE_LABELS: Record<LanguageCode, string> = {
  en: "English (en)",
  hinglish: "Hinglish",
  hi: "Hindi (hi)",
  ta: "Tamil (ta)",
};

export function formatDurationSeconds(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) {
    return "—";
  }
  const whole = Math.max(0, Math.round(seconds));
  const hours = Math.floor(whole / 3600);
  const mins = Math.floor((whole % 3600) / 60);
  const secs = whole % 60;
  if (hours > 0) {
    return `${hours}h ${mins}m`;
  }
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function formatInr(amount: number | null | undefined, decimals = 2): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) {
    return "—";
  }
  return `₹${amount.toFixed(decimals)}`;
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return d.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatShortTime(iso: string | null | undefined): string {
  if (!iso) {
    return "";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function getFsmBadgeTone(state: FsmState | null | undefined): string {
  if (!state) {
    return "bg-slate-100 text-slate-700 border-slate-200";
  }
  if (
    state === "RESOLVED_REATTEMPT" ||
    state === "RESOLVED_ADDRESS" ||
    state === "RESOLVED_PREPAID"
  ) {
    return "bg-emerald-50 text-emerald-700 border-emerald-200";
  }
  if (state === "RESOLVED_RTO") {
    return "bg-amber-50 text-amber-800 border-amber-200";
  }
  if (state === "CLOSED_OPT_OUT" || state === "CLOSED_ABUSE") {
    return "bg-rose-50 text-rose-700 border-rose-200";
  }
  if (state === "ESCALATED_NO_REPLY" || state === "ESCALATED_HUMAN") {
    return "bg-orange-50 text-orange-800 border-orange-200";
  }
  return "bg-sky-50 text-sky-700 border-sky-200";
}

export function getOutcomeBadgeTone(outcome: OutcomeClass | null | undefined): string {
  if (!outcome) {
    return "bg-slate-100 text-slate-600 border-slate-200";
  }
  switch (outcome) {
    case "reattempt":
    case "address_update":
    case "prepaid":
      return "bg-emerald-50 text-emerald-700 border-emerald-200";
    case "rto":
      return "bg-amber-50 text-amber-800 border-amber-200";
    case "opt_out":
    case "close_politely":
      return "bg-rose-50 text-rose-700 border-rose-200";
    case "no_promise":
    case "redirect":
      return "bg-purple-50 text-purple-700 border-purple-200";
    case "no_reply":
    default:
      return "bg-orange-50 text-orange-700 border-orange-200";
  }
}
