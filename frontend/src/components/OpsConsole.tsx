"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, X } from "lucide-react";
import { BreakdownCards } from "@/components/BreakdownCards";
import { BrandConfigModal } from "@/components/BrandConfigModal";
import { KpiStrip } from "@/components/KpiStrip";
import { ShipmentDetailPanel } from "@/components/ShipmentDetailPanel";
import { ShipmentFilters } from "@/components/ShipmentFilters";
import { ShipmentTable } from "@/components/ShipmentTable";
import { usePolling } from "@/hooks/usePolling";
import {
  fetchOpsMetrics,
  fetchOpsShipmentDetail,
  fetchOpsShipments,
  releaseConversation,
  sendOpsMessage,
  syncOpsNdrs,
  takeoverConversation,
} from "@/lib/api";
import type {
  OpsMetricsResponse,
  OpsShipmentDetailResponse,
  OpsShipmentFilters,
  OpsShipmentListItem,
} from "@/lib/types";

const DEFAULT_FILTERS: OpsShipmentFilters = {
  page: 1,
  per_page: 25,
};

export function OpsConsole() {
  const [metrics, setMetrics] = useState<OpsMetricsResponse | null>(null);
  const [shipments, setShipments] = useState<OpsShipmentListItem[]>([]);
  const [totalShipments, setTotalShipments] = useState<number>(0);
  const [filters, setFilters] = useState<OpsShipmentFilters>(DEFAULT_FILTERS);
  const [awbInput, setAwbInput] = useState<string>("");

  const [selectedAwb, setSelectedAwb] = useState<string | null>(null);
  const [detail, setDetail] = useState<OpsShipmentDetailResponse | null>(null);
  const [includeRaw, setIncludeRaw] = useState<boolean>(false);

  const [loadingList, setLoadingList] = useState<boolean>(true);
  const [loadingDetail, setLoadingDetail] = useState<boolean>(false);
  const [syncing, setSyncing] = useState<boolean>(false);
  const [togglingMode, setTogglingMode] = useState<boolean>(false);
  const [sendingMessage, setSendingMessage] = useState<boolean>(false);
  const [autoRefresh, setAutoRefresh] = useState<boolean>(true);
  const [brandModalOpen, setBrandModalOpen] = useState<boolean>(false);

  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [toastMessage, setToastMessage] = useState<string | null>(null);

  const detailAbortRef = useRef<AbortController | null>(null);

  // Debounce AWB search input cleanly
  useEffect(() => {
    const handle = setTimeout(() => {
      setFilters((prev) => {
        const trimmed = awbInput.trim() || undefined;
        if (prev.awb === trimmed) {
          return prev;
        }
        return { ...prev, awb: trimmed, page: 1 };
      });
    }, 250);
    return () => clearTimeout(handle);
  }, [awbInput]);

  const loadDashboard = useCallback(
    async (signal?: AbortSignal) => {
      const [metricsRes, listRes] = await Promise.all([
        fetchOpsMetrics({ signal }),
        fetchOpsShipments(filters, { signal }),
      ]);

      if (metricsRes.ok) {
        setMetrics(metricsRes.data);
      } else if (!metricsRes.error.aborted) {
        setErrorBanner(metricsRes.error.message);
      }

      if (listRes.ok) {
        setShipments(listRes.data.items);
        setTotalShipments(listRes.data.total);
        if (metricsRes.ok) {
          setErrorBanner(null);
        }
      } else if (!listRes.error.aborted) {
        setErrorBanner(listRes.error.message);
      }

      setLoadingList(false);
    },
    [filters]
  );

  const loadDetail = useCallback(
    async (awb: string, rawFlag: boolean, signal?: AbortSignal) => {
      setLoadingDetail(true);
      const res = await fetchOpsShipmentDetail(awb, rawFlag, { signal });
      if (res.ok) {
        setDetail(res.data);
      } else if (!res.error.aborted) {
        setErrorBanner(res.error.message);
      }
      setLoadingDetail(false);
    },
    []
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadDashboard(controller.signal);
    return () => controller.abort();
  }, [loadDashboard]);

  useEffect(() => {
    if (!selectedAwb) {
      setDetail(null);
      return;
    }
    detailAbortRef.current?.abort();
    const controller = new AbortController();
    detailAbortRef.current = controller;
    void loadDetail(selectedAwb, includeRaw, controller.signal);
    return () => controller.abort();
  }, [selectedAwb, includeRaw, loadDetail]);

  const pollTick = useCallback(
    async (signal: AbortSignal) => {
      await loadDashboard(signal);
      if (selectedAwb) {
        const res = await fetchOpsShipmentDetail(selectedAwb, includeRaw, {
          signal,
        });
        if (res.ok) {
          setDetail(res.data);
        }
      }
    },
    [loadDashboard, selectedAwb, includeRaw]
  );

  usePolling({
    enabled: autoRefresh,
    intervalMs: 4000,
    onTick: pollTick,
  });

  const handleSync = async () => {
    if (syncing) return;
    setSyncing(true);
    setErrorBanner(null);
    const res = await syncOpsNdrs({ max_pages: 2, per_page: 50, start_page: 1 });
    setSyncing(false);
    if (!res.ok) {
      setErrorBanner(res.error.message);
      return;
    }
    setToastMessage(
      `Synced ${res.data.total_seen} NDRs (${res.data.newly_inserted} new, ${res.data.updated_existing} updated).`
    );
    await loadDashboard();
  };

  const handleTakeover = async () => {
    if (!detail?.conversation || togglingMode) return;
    setTogglingMode(true);
    setErrorBanner(null);
    const res = await takeoverConversation(detail.conversation.id);
    setTogglingMode(false);
    if (!res.ok) {
      setErrorBanner(res.error.message);
      return;
    }
    await Promise.all([
      loadDetail(detail.awb, includeRaw),
      loadDashboard(),
    ]);
  };

  const handleRelease = async () => {
    if (!detail?.conversation || togglingMode) return;
    setTogglingMode(true);
    setErrorBanner(null);
    const res = await releaseConversation(detail.conversation.id);
    setTogglingMode(false);
    if (!res.ok) {
      setErrorBanner(res.error.message);
      return;
    }
    await Promise.all([
      loadDetail(detail.awb, includeRaw),
      loadDashboard(),
    ]);
  };

  const handleSendOpsMessage = async (text: string): Promise<boolean> => {
    if (!detail?.conversation || sendingMessage) return false;
    setSendingMessage(true);
    setErrorBanner(null);
    const res = await sendOpsMessage(detail.conversation.id, text);
    setSendingMessage(false);
    if (!res.ok) {
      setErrorBanner(res.error.message);
      return false;
    }
    await loadDetail(detail.awb, includeRaw);
    return true;
  };

  const availableBrands = useMemo(
    () => Array.from(new Set(shipments.map((s) => s.brand_name))),
    [shipments]
  );

  return (
    <div className="space-y-4">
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

      {toastMessage && (
        <div
          role="status"
          className="flex items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-800"
        >
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
            <span>{toastMessage}</span>
          </div>
          <button
            type="button"
            onClick={() => setToastMessage(null)}
            aria-label="Dismiss notification"
            className="rounded p-1 hover:bg-emerald-100"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <KpiStrip metrics={metrics} loading={loadingList} />

      <BreakdownCards metrics={metrics} />

      <ShipmentFilters
        filters={filters}
        awbSearch={awbInput}
        availableBrands={availableBrands}
        autoRefresh={autoRefresh}
        syncing={syncing}
        onAwbSearchChange={setAwbInput}
        onFilterChange={(patch) => setFilters((prev) => ({ ...prev, ...patch }))}
        onClearFilters={() => {
          setAwbInput("");
          setFilters(DEFAULT_FILTERS);
        }}
        onToggleAutoRefresh={() => setAutoRefresh((v) => !v)}
        onOpenBrandConfigs={() => setBrandModalOpen(true)}
        onSync={() => void handleSync()}
      />

      <BrandConfigModal
        open={brandModalOpen}
        onClose={() => setBrandModalOpen(false)}
      />

      <div
        className={`grid grid-cols-1 gap-4 ${
          selectedAwb ? "xl:grid-cols-12" : ""
        }`}
      >
        <div className={selectedAwb ? "xl:col-span-7" : ""}>
          <ShipmentTable
            items={shipments}
            total={totalShipments}
            page={filters.page ?? 1}
            perPage={filters.per_page ?? 25}
            selectedAwb={selectedAwb}
            loading={loadingList}
            syncing={syncing}
            onSelectAwb={(awb) => setSelectedAwb(awb)}
            onPageChange={(page) => setFilters((prev) => ({ ...prev, page }))}
            onSync={() => void handleSync()}
          />
        </div>

        {selectedAwb && (
          <div className="xl:col-span-5">
            <ShipmentDetailPanel
              detail={detail}
              loading={loadingDetail}
              includeRaw={includeRaw}
              togglingMode={togglingMode}
              sendingMessage={sendingMessage}
              onClose={() => setSelectedAwb(null)}
              onToggleIncludeRaw={() => setIncludeRaw((v) => !v)}
              onTakeover={handleTakeover}
              onRelease={handleRelease}
              onSendMessage={handleSendOpsMessage}
            />
          </div>
        )}
      </div>
    </div>
  );
}
