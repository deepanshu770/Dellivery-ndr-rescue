# Session 06 — Next.js WhatsApp Simulator & Live Ops Console (M5 + M4)

## Goal & Status
- **Goal:** Build Step 6 (Day 5): Next.js 15 / React 19 / TypeScript / Tailwind CSS frontend in `frontend/` wired to the Step 5 FastAPI backend (`/health`, `/api/ops/*`, `/api/chat/*`), covering the Ops Console (`M5`), Audit Timeline (`M4`), and WhatsApp Web Customer Simulator (`/simulator`), plus Vitest + React Testing Library verification.
- **Status:** Complete (`backend/` untouched; `frontend/` `tsc --noEmit` 0 errors, `npm test` 3/3 files / 6/6 tests passed, `npm run build` clean static/App Router production build).

## Key Decisions & Quirks Handled
- **Verbatim Backend Schema Alignment:** `frontend/src/lib/types.ts` mirrors all Pydantic models and enums from `backend/app/api/ops_routes.py`, `chat_routes.py`, and `domain/enums.py` (5 failure reasons, 9 outcome classes, 12 FSM states, `BOT`/`HUMAN`, 4 languages, `OpsShipmentDetailResponse`, `ChatStartResponse`, `ChatSendMessageResponse`).
- **Non-Throwing Typed Fetch Client:** `api.ts` returns `ApiResult<T>` (`ok: true/false`), parses FastAPI string and Pydantic-422 array `detail` payloads, and handles `AbortError` cleanly without unhandled promise rejections.
- **Visibility-Aware Polling (`usePolling`):** Pauses automatically when `document.visibilityState === "hidden"`, aborts stale in-flight requests on hidden/unmount, and resumes cleanly when visible (4s on `/ops`, 2.5s on active `/simulator` sessions).
- **PII Hygiene (`M6`) & Takeover Gating:** `/ops` defaults to `masked_text` and masked customer fields (`include_raw=false`), with an explicit opt-in `Reveal Raw PII` toggle; manual Ops composer stays locked in `BOT` mode until `Take Over` flips `handler_mode` to `HUMAN`.
- **Silent Terminal / Takeover Handling in Simulator:** `/simulator` handles `new_messages: []` or `messages: []` without raising an error banner, locks Send while a turn is in-flight, and wraps `useSearchParams()` in `<Suspense>` for clean Next.js production builds.

## Files Created / Modified
- `.gitignore`, `.graphifyignore` — Excluded `frontend/.next/`, `frontend/out/`, `frontend/node_modules/`, and `frontend/coverage/`.
- `frontend/package.json`, `tsconfig.json`, `next.config.ts`, `postcss.config.mjs`, `vitest.config.ts`, `vitest.setup.ts`, `frontend/.env.example` — Lean Next.js 15 + Tailwind v4 + `lucide-react` + Vitest/RTL configuration.
- `frontend/src/lib/types.ts`, `api.ts`, `formatters.ts`, `frontend/src/hooks/usePolling.ts` — Verbatim API types, non-throwing fetch client, duration/INR/badge formatters, and visibility-aware polling hook.
- `frontend/src/app/layout.tsx`, `globals.css`, `page.tsx`, `ops/page.tsx`, `simulator/page.tsx` — Root layout with `TopNav`, `/` -> `/ops` redirect, and App Router pages.
- `frontend/src/components/TopNav.tsx`, `KpiStrip.tsx`, `BreakdownCards.tsx`, `ShipmentFilters.tsx`, `ShipmentTable.tsx`, `ShipmentDetailPanel.tsx`, `ConversationView.tsx`, `AuditTimeline.tsx`, `OpsConsole.tsx` — Ops Console (`M5`) and Audit Timeline (`M4`) UI.
- `frontend/src/components/DemoChips.tsx`, `LiveStateInspector.tsx`, `WhatsAppFrame.tsx`, `WhatsAppSimulator.tsx` — WhatsApp Web Simulator (`/simulator`) with 8 multilingual/edge-case chips and collapsible live state inspector.
- `frontend/src/lib/__tests__/api.test.ts`, `frontend/src/components/__tests__/OpsConsole.test.tsx`, `WhatsAppSimulator.test.tsx` — Vitest unit and component tests.

## Schemas, Exports & Commands
- **API Endpoints Consumed:** `GET /health`, `GET /api/ops/metrics`, `GET /api/ops/shipments`, `GET /api/ops/shipments/{awb}`, `POST /api/ops/sync`, `POST /api/ops/conversations/{id}/takeover`, `POST /api/ops/conversations/{id}/release`, `POST /api/ops/conversations/{id}/messages`, `POST /api/chat/conversations`, `POST /api/chat/conversations/{id}/messages`.
- **Commands:**
  - `cd frontend && npm test`
  - `cd frontend && npx tsc --noEmit`
  - `cd frontend && npm run build`
  - `cd frontend && npm run dev`

## Verification Results
- **Vitest (`npm test`):** `3` test files passed, `6` tests passed (`api.test.ts` 4, `OpsConsole.test.tsx` 1, `WhatsAppSimulator.test.tsx` 1).
- **TypeScript (`npx tsc --noEmit`):** `0` errors.
- **Production Build (`npm run build`):** Succeeded (`/` 123 B, `/ops` 10.3 kB, `/simulator` 7.59 kB; 6/6 static pages generated).
- **PII / Secrets Grep:** `0` hardcoded API keys, `0` `console.log`, and `0` raw PII occurrences in `frontend/src/` or `docs/sessions/`.

## Next Session Handoff
- **Live E2E Smoke Check:** Boot Postgres (`docker compose up -d postgres`), FastAPI (`.venv/bin/uvicorn app.main:app --app-dir backend --reload --port 8000`), and Next.js (`cd frontend && npm run dev`), then click **Sync Open NDRs** on `/ops` and test live BOT -> HUMAN takeover handoff across `/ops` and `/simulator`.
- **Open Risks:** Live Gemini evaluation (`eval_harness.py --mode live`) remains pending until `GEMINI_API_KEY` is provided in `.env.local`.
