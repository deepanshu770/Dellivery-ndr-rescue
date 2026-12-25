"use client";

import { useEffect, useRef } from "react";

export interface UsePollingOptions {
  enabled: boolean;
  intervalMs: number;
  onTick: (signal: AbortSignal) => Promise<void> | void;
  immediate?: boolean;
}

function isPageHidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

/**
 * Visibility-aware polling hook.
 * Automatically pauses when document.visibilityState === "hidden",
 * resumes immediately when visible again, and aborts any stale in-flight request.
 */
export function usePolling({
  enabled,
  intervalMs,
  onTick,
  immediate = false,
}: UsePollingOptions): void {
  const onTickRef = useRef(onTick);
  onTickRef.current = onTick;

  useEffect(() => {
    if (!enabled) {
      return;
    }

    let timerId: ReturnType<typeof setTimeout> | null = null;
    let activeController: AbortController | null = null;
    let disposed = false;

    const clearScheduled = () => {
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
    };

    const abortInFlight = () => {
      if (activeController) {
        activeController.abort();
        activeController = null;
      }
    };

    const runCycle = async () => {
      if (disposed || isPageHidden()) {
        return;
      }
      abortInFlight();
      const controller = new AbortController();
      activeController = controller;
      try {
        await onTickRef.current(controller.signal);
      } finally {
        if (activeController === controller) {
          activeController = null;
        }
        if (!disposed && !isPageHidden()) {
          clearScheduled();
          timerId = setTimeout(() => {
            void runCycle();
          }, intervalMs);
        }
      }
    };

    const handleVisibilityChange = () => {
      if (isPageHidden()) {
        clearScheduled();
        abortInFlight();
      } else if (!disposed) {
        clearScheduled();
        void runCycle();
      }
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);

    if (immediate) {
      void runCycle();
    } else if (!isPageHidden()) {
      timerId = setTimeout(() => {
        void runCycle();
      }, intervalMs);
    }

    return () => {
      disposed = true;
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      clearScheduled();
      abortInFlight();
    };
  }, [enabled, intervalMs, immediate]);
}
