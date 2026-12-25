import React, { Suspense } from "react";
import { WhatsAppSimulator } from "@/components/WhatsAppSimulator";

export default function SimulatorPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-xs text-slate-500">
          Loading WhatsApp Simulator...
        </div>
      }
    >
      <WhatsAppSimulator />
    </Suspense>
  );
}
