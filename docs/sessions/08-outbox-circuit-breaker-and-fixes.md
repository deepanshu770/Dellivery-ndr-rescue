# Session 08 — Deep-Link Simulator Fix, 2-Turn RTO 100% Eval, Async Outbox & Circuit Breaker

## Goal & Status
- **Goal:** Verify production readiness, fix `/simulator?awb=...` masked-name display, eliminate the redundant Turn-1 `CUSTOMER_REFUSED` loop for 100% 300-sample eval accuracy, and implement non-blocking TMS 5xx outbox queueing with a circuit breaker, exponential backoff, max-retry dead-lettering, and Ops requeue.
- **Status:** Complete (`63 passed, 1 skipped` pytest; `8/8` Vitest; `0` TS errors; `300/300` `100.0%` mock G1 eval; `5/6` live Gemini eval before 2-turn RTO fix at `₹0.0428`/rescued; docs synced).

## Key Decisions & Quirks Handled
- **Shell Env Shadowing Fix:** Unset stale shell `GEMINI_API_KEY` when running backend processes so `.env.local` takes effect; added `503 UNAVAILABLE` retry backoff in `GeminiLLMProvider._parse_rate_limit_delay()`.
- **Deep-Link Simulator PII Display:** `WhatsAppSimulator.tsx` now passes `includeRaw=true` on `?awb=` pre-load and `refreshDetail()` so customer-facing WhatsApp bubbles show `raw_text` instead of `[NAME_1]` while `/ops` stays masked by default.
- **2-Turn `CUSTOMER_REFUSED` RTO Flow:** Since `_OPENING_BODY[CUSTOMER_REFUSED]` already asks whether a family member placed the COD order, `_process_action_collection()` proceeds directly to `AWAITING_CONFIRMATION` (whose `rto` confirmation prompt reiterates the family check), bringing 300-sample eval accuracy from `91.33%` to `100.0%` (`300/300`, `1.0000` macro F1).
- **Circuit Breaker + Non-Blocking Outbox + Max Retry Limit:** `TMSCircuitBreaker` trips `OPEN` after `5` consecutive `5xx`/transport errors (`30s`–`300s` exponential cooldown + `HALF_OPEN` single-request probe). On exhausted inline retries or open circuit, `orchestrator._queue_outbox_on_tms_error()` upserts `tms_mutations` (`PENDING`, `attempts=1`) and replies immediately with `render_tms_outbox_queued()`. `outbox_worker.py` drains `PENDING` rows at `LOW` priority (`SKIP LOCKED`, `15s`–`300s` backoff), resolves conversations on success, parks rows at `outbox_max_attempts=8` as `FAILED_TERMINAL` (`OUTBOX_MAX_RETRIES_EXCEEDED:`), and supports one-click recovery via `POST /api/ops/outbox/requeue`.

## Files Created / Modified
- `backend/app/integrations/tms/{circuit_breaker.py,errors.py,client.py,__init__.py}` — `TMSCircuitBreaker`, `TMSCircuitOpenError`, and `replay_single_mutation()`.
- `backend/app/workers/outbox_worker.py`, `backend/app/core/config.py`, `backend/app/main.py` — `run_outbox_sweep()`, `outbox_loop()`, circuit/outbox settings, and lifespan wiring.
- `backend/app/agent/{orchestrator.py,templates.py,llm_provider.py}`, `backend/app/api/ops_routes.py` — Outbox queueing, 2-turn RTO, `503` retry, CORS 500 headers, and `POST /api/ops/outbox/requeue`.
- `frontend/src/components/{WhatsAppSimulator.tsx,__tests__/WhatsAppSimulator.test.tsx}` — Deep-link unmasked message loading and test.
- `backend/tests/{test_outbox_and_circuit_breaker.py,test_agent_orchestrator.py}` — Circuit breaker, outbox drain/DLQ/requeue, and 2-turn RTO tests.
- `ARCHITECTURE.md`, `README.md`, `.env.example`, `docs/eval_report.{json,md}`, `docs/sessions/{INDEX.md,08-outbox-circuit-breaker-and-fixes.md}` — Synced docs and reports.

## Schemas, Exports & Commands
- **Tables Touched:** `tms_mutations`, `conversations`, `messages`, `shipment_events` (no DDL changes).
- **Key Exports / Endpoints:** `TMSCircuitBreaker`, `CircuitState`, `TMSCircuitOpenError`, `run_outbox_sweep`, `outbox_loop`, `POST /api/ops/outbox/requeue`.
- **Commands:**
  - `env -u GEMINI_API_KEY .venv/bin/pytest -v`
  - `cd frontend && npm test -- --run && npx tsc --noEmit && npm run build`
  - `env -u GEMINI_API_KEY PYTHONPATH=backend .venv/bin/python -m scripts.eval_harness --mode mock --limit 300 --inject-faults`

## Verification Results
- **Backend Pytest:** `63 passed, 1 skipped` (`9.75s` against `dellivery-postgres` `5433`).
- **Frontend Vitest & Build:** `3` files, `8/8` passed; `0` TS errors; `6/6` Next.js production routes built.
- **G1 300-Sample Eval (`--mode mock --inject-faults`):** `300/300` (`100.0%`) accuracy, `1.0000` macro F1, `100%` PII-free/no-promise/mutation-match, `0` errors.

## Next Session Handoff
- **Submission Remaining:** Commit and push to a public GitHub repository; deploy with `ENABLE_EVAL_HOOKS=true`, `ENABLE_REMINDER_WORKER=true`, and `ENABLE_OUTBOX_WORKER=true` (and revert `.env.example` `ENABLE_EVAL_HOOKS` to `false` if keeping template safe by default).
