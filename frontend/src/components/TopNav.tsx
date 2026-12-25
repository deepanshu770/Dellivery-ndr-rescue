"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  Database,
  FlaskConical,
  LayoutDashboard,
  MessageSquare,
  PackageCheck,
} from "lucide-react";
import { fetchHealth } from "@/lib/api";
import type { HealthResponse } from "@/lib/types";
import { usePolling } from "@/hooks/usePolling";

export function TopNav() {
  const pathname = usePathname();
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [offline, setOffline] = useState<boolean>(false);

  const checkHealth = useCallback(async (signal?: AbortSignal) => {
    const res = await fetchHealth({ signal });
    if (res.ok) {
      setHealth(res.data);
      setOffline(false);
    } else if (!res.error.aborted) {
      setOffline(true);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void checkHealth(controller.signal);
    return () => controller.abort();
  }, [checkHealth]);

  usePolling({
    enabled: true,
    intervalMs: 15000,
    onTick: checkHealth,
  });

  const isOps = pathname?.startsWith("/ops");
  const isSim = pathname?.startsWith("/simulator");

  return (
    <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-4 py-2.5 sm:px-6">
        <div className="flex items-center gap-6">
          <Link href="/ops" className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-white shadow-sm">
              <PackageCheck className="h-4 w-4" />
            </div>
            <div>
              <div className="text-sm font-semibold tracking-tight text-slate-900">
                Dellivery NDR Rescue
              </div>
              <div className="text-[11px] font-medium text-slate-500">
                Multilingual WhatsApp Agent &amp; Ops Console
              </div>
            </div>
          </Link>

          <nav className="flex items-center gap-1 rounded-lg bg-slate-100 p-1">
            <Link
              href="/ops"
              className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                isOps
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <LayoutDashboard className="h-3.5 w-3.5" />
              Ops Console
            </Link>
            <Link
              href="/simulator"
              className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                isSim
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <MessageSquare className="h-3.5 w-3.5" />
              WhatsApp Simulator
            </Link>
          </nav>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          {health && !offline ? (
            <>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 font-medium text-emerald-700">
                <Activity className="h-3 w-3" />
                Backend Online
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 font-medium text-slate-700">
                <Database className="h-3 w-3 text-slate-500" />
                DB: {health.db}
              </span>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-medium ${
                  health.eval_hooks_enabled
                    ? "border-indigo-200 bg-indigo-50 text-indigo-700"
                    : "border-slate-200 bg-slate-50 text-slate-500"
                }`}
              >
                <FlaskConical className="h-3 w-3" />
                Eval Hooks: {health.eval_hooks_enabled ? "ON" : "OFF"}
              </span>
            </>
          ) : offline ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-200 bg-rose-50 px-2.5 py-1 font-medium text-rose-700">
              <Activity className="h-3 w-3" />
              Backend Offline
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 font-medium text-slate-500">
              <Activity className="h-3 w-3 animate-pulse" />
              Checking Backend...
            </span>
          )}
        </div>
      </div>
    </header>
  );
}
