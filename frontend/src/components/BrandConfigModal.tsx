"use client";

import React, { useEffect, useState } from "react";
import { CheckCircle2, Loader2, Save, SlidersHorizontal, X } from "lucide-react";
import { fetchBrandConfigs, updateBrandConfig } from "@/lib/api";
import { LANGUAGE_LABELS } from "@/lib/formatters";
import {
  ALL_LANGUAGES,
  ALL_TMS_ACTIONS,
  type BrandConfigItem,
  type LanguageCode,
  type TmsActionType,
} from "@/lib/types";

const TONE_OPTIONS: readonly string[] = [
  "polite_helpful",
  "friendly_youthful",
  "polite_crisp",
  "upbeat_helpful",
  "polite_reassuring",
  "warm_helpful",
  "friendly_direct",
  "calm_dependable",
  "friendly_casual",
  "warm_caring",
];

const ACTION_LABELS: Record<TmsActionType, string> = {
  reattempt: "Reattempt (Reschedule)",
  address: "Address Update",
  payment_mode: "Switch to Prepaid",
  rto: "Confirm Return (RTO)",
  opt_out: "Opt Out (STOP)",
};

interface BrandConfigModalProps {
  open: boolean;
  onClose: () => void;
}

export function BrandConfigModal({ open, onClose }: BrandConfigModalProps) {
  const [brands, setBrands] = useState<BrandConfigItem[]>([]);
  const [selectedName, setSelectedName] = useState<string>("");
  const [tone, setTone] = useState<string>("polite_helpful");
  const [allowedActions, setAllowedActions] = useState<TmsActionType[]>([...ALL_TMS_ACTIONS]);
  const [supportedLanguages, setSupportedLanguages] = useState<LanguageCode[]>([...ALL_LANGUAGES]);
  const [defaultLanguage, setDefaultLanguage] = useState<LanguageCode>("en");

  const [loading, setLoading] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  const applyBrandToForm = (item: BrandConfigItem) => {
    setSelectedName(item.brand_name);
    setTone(item.tone);
    setAllowedActions(item.allowed_actions);
    setSupportedLanguages(item.supported_languages);
    setDefaultLanguage(item.default_language);
    setSavedNotice(null);
    setError(null);
  };

  useEffect(() => {
    if (!open) {
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setSavedNotice(null);

    void (async () => {
      const res = await fetchBrandConfigs({ signal: controller.signal });
      setLoading(false);
      if (!res.ok) {
        if (!res.error.aborted) {
          setError(res.error.message);
        }
        return;
      }
      setBrands(res.data.items);
      if (res.data.items.length > 0) {
        applyBrandToForm(res.data.items[0]);
      }
    })();

    return () => controller.abort();
  }, [open]);

  if (!open) {
    return null;
  }

  const toggleAction = (action: TmsActionType) => {
    setSavedNotice(null);
    setAllowedActions((prev) => {
      if (prev.includes(action)) {
        if (prev.length <= 1) return prev;
        return prev.filter((a) => a !== action);
      }
      return [...prev, action];
    });
  };

  const toggleLanguage = (lang: LanguageCode) => {
    setSavedNotice(null);
    setSupportedLanguages((prev) => {
      if (prev.includes(lang)) {
        if (prev.length <= 1) return prev;
        const next = prev.filter((l) => l !== lang);
        if (defaultLanguage === lang && next.length > 0) {
          setDefaultLanguage(next[0]);
        }
        return next;
      }
      return [...prev, lang];
    });
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedName || saving) return;
    setSaving(true);
    setError(null);
    setSavedNotice(null);

    const effectiveDefault = supportedLanguages.includes(defaultLanguage)
      ? defaultLanguage
      : supportedLanguages[0];

    const res = await updateBrandConfig(selectedName, {
      tone,
      allowed_actions: allowedActions,
      supported_languages: supportedLanguages,
      default_language: effectiveDefault,
    });
    setSaving(false);

    if (!res.ok) {
      setError(res.error.message);
      return;
    }

    setBrands((prev) =>
      prev.map((b) => (b.brand_name === res.data.brand_name ? res.data : b))
    );
    applyBrandToForm(res.data);
    setSavedNotice(`Saved configuration for ${res.data.brand_name}.`);
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Per-Brand Policy Configuration"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
    >
      <div className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-4 w-4 text-slate-700" />
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                Per-Brand Policy Configuration (G2)
              </h2>
              <p className="text-[11px] text-slate-500">
                Configure brand tone, allowed TMS actions, and supported customer languages.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close brand config modal"
            className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="grid flex-1 grid-cols-1 overflow-y-auto md:grid-cols-12">
          <aside className="border-b border-slate-200 bg-slate-50 p-3 md:col-span-4 md:border-r md:border-b-0">
            <div className="mb-2 px-1 text-[11px] font-semibold tracking-wide text-slate-500 uppercase">
              Pilot Brands ({brands.length})
            </div>
            {loading ? (
              <div className="flex items-center gap-2 px-2 py-4 text-xs text-slate-500">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Loading brands...
              </div>
            ) : brands.length === 0 ? (
              <div className="px-2 py-4 text-xs text-slate-500">
                No brand configs found. Run <code>scripts.seed_brands</code>.
              </div>
            ) : (
              <ul className="space-y-1">
                {brands.map((b) => {
                  const active = b.brand_name === selectedName;
                  return (
                    <li key={b.brand_name}>
                      <button
                        type="button"
                        onClick={() => applyBrandToForm(b)}
                        className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-xs transition ${
                          active
                            ? "bg-slate-900 font-semibold text-white"
                            : "text-slate-700 hover:bg-slate-200/70"
                        }`}
                      >
                        <span className="truncate">{b.brand_name}</span>
                        <span
                          className={`ml-2 shrink-0 text-[10px] ${
                            active ? "text-slate-300" : "text-slate-400"
                          }`}
                        >
                          {b.allowed_actions.length}A · {b.supported_languages.length}L
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </aside>

          <form onSubmit={(e) => void handleSave(e)} className="space-y-4 p-5 md:col-span-8">
            {error && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {error}
              </div>
            )}
            {savedNotice && (
              <div className="flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
                <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                {savedNotice}
              </div>
            )}

            {selectedName ? (
              <>
                <div className="flex items-center justify-between border-b border-slate-100 pb-2">
                  <span className="text-sm font-semibold text-slate-900">{selectedName}</span>
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                    Active Policy
                  </span>
                </div>

                <div>
                  <label
                    htmlFor="brand-tone-select"
                    className="mb-1 block text-xs font-medium text-slate-700"
                  >
                    Brand Tone
                  </label>
                  <select
                    id="brand-tone-select"
                    value={tone}
                    onChange={(e) => {
                      setTone(e.target.value);
                      setSavedNotice(null);
                    }}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-800 focus:border-slate-400 focus:outline-none"
                  >
                    {Array.from(new Set([tone, ...TONE_OPTIONS])).map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <div className="mb-1.5 text-xs font-medium text-slate-700">
                    Allowed TMS Actions
                  </div>
                  <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                    {ALL_TMS_ACTIONS.map((act) => {
                      const checked = allowedActions.includes(act);
                      return (
                        <label
                          key={act}
                          className={`flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-2 text-xs ${
                            checked
                              ? "border-slate-300 bg-slate-50 text-slate-900"
                              : "border-slate-200 bg-white text-slate-500"
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleAction(act)}
                            className="h-3.5 w-3.5 rounded border-slate-300 text-slate-900"
                          />
                          <span>{ACTION_LABELS[act]}</span>
                        </label>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <div className="mb-1.5 text-xs font-medium text-slate-700">
                    Supported Languages
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    {ALL_LANGUAGES.map((lang) => {
                      const checked = supportedLanguages.includes(lang);
                      return (
                        <label
                          key={lang}
                          className={`flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-2 text-xs ${
                            checked
                              ? "border-slate-300 bg-slate-50 text-slate-900"
                              : "border-slate-200 bg-white text-slate-500"
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleLanguage(lang)}
                            className="h-3.5 w-3.5 rounded border-slate-300 text-slate-900"
                          />
                          <span>{LANGUAGE_LABELS[lang]}</span>
                        </label>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <label
                    htmlFor="brand-default-lang-select"
                    className="mb-1 block text-xs font-medium text-slate-700"
                  >
                    Default Opening Language (when customer preference is null or unsupported)
                  </label>
                  <select
                    id="brand-default-lang-select"
                    value={defaultLanguage}
                    onChange={(e) => {
                      setDefaultLanguage(e.target.value as LanguageCode);
                      setSavedNotice(null);
                    }}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-800 focus:border-slate-400 focus:outline-none"
                  >
                    {supportedLanguages.map((lang) => (
                      <option key={lang} value={lang}>
                        {LANGUAGE_LABELS[lang]}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
                  <button
                    type="button"
                    onClick={onClose}
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    Close
                  </button>
                  <button
                    type="submit"
                    disabled={saving}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
                  >
                    {saving ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Save className="h-3.5 w-3.5" />
                    )}
                    {saving ? "Saving..." : "Save Brand Config"}
                  </button>
                </div>
              </>
            ) : (
              <div className="py-8 text-center text-xs text-slate-500">
                Select a brand from the list to view or update its policy.
              </div>
            )}
          </form>
        </div>
      </div>
    </div>
  );
}
