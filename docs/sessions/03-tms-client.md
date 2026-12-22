# Session 03 — Resilient Multi-Tenant TMS Client, Rate Limiter, Reconciler & Sync

## Goal & Status
- **Goal:** Build the Step 3 Dellivery TMS integration layer: typed error parser, per-tenant priority token-bucket rate limiter, pure lost-response reconciler, write-ahead idempotent mutation executor, DB-backed pincode cache, incremental NDR poller, and fault-injection test suite.
- **Status:** Complete (`39 passed, 1 skipped` default `pytest -v`; `40 passed` with `RUN_LIVE_SANDBOX_TESTS=1`).

## Key Decisions & Quirks Handled
- **SHA-256 False-Positive Phone Guard:** Full 64-char SHA-256 hex strings can randomly contain 10 consecutive `[6-9]\d{9}` digits and trip `assert_pii_free()`'s `PHONE_PATTERN`. Audit events in `shipment_events` record `idempotency_key_prefix` (`[:8]`) instead of full hashes, and `address` / `rto` audit metadata omit `line1` and free-text reasons.
- **Priority Token Bucket (`24 RPM`):** `TenantRateLimiter` keys buckets strictly by `hash_tenant_key(tms_api_key)` (`capacity=min(rpm, 4)`), dequeues `Priority.HIGH` (writes, reconciliation GETs, pincodes) ahead of `Priority.LOW` (NDR sync) via a min-heap + `asyncio.Event`, and pushes `blocked_until` forward on `429 Retry-After` via `notify_rate_limited()`.
- **Lost-Response Defense:** On `5xx` or `httpx.TimeoutException`/`TransportError`, `execute_mutation` always calls `GET /v1/shipments/{awb}` and runs `is_mutation_reflected()` *before* retrying the `POST`; when reflected, it marks `RECONCILED` and emits `TMS_WRITE_RECONCILED` with 0 duplicate POSTs.
- **Non-Destructive Sync & Pincode Trap:** `sync_open_ndrs` clamps `per_page <= 50` and `ON CONFLICT DO UPDATE` never touches `shipments.live_*`. `PincodeService` rejects non-`^[1-9][0-9]{5}$` locally and requires `valid && serviceable` (blocking `999999` where `valid=True, serviceable=False`).

## Files Created / Modified
- `pyproject.toml` — Added `httpx>=0.27.0`, `respx>=0.21.1`, and `live_sandbox` pytest marker.
- `backend/app/core/config.py` — Added `tms_*` base URL, RPM, timeout, retry, backoff, and `pincode_cache_ttl_days` settings.
- `backend/app/integrations/__init__.py`, `backend/app/integrations/tms/__init__.py` — Package exports.
- `backend/app/integrations/tms/errors.py` — Typed retryable/terminal `TMSError` hierarchy and safe envelope/`Retry-After` parser.
- `backend/app/integrations/tms/rate_limiter.py` — Per-tenant `Priority` (`HIGH`/`LOW`) token-bucket limiter with injectable clock/sleeper.
- `backend/app/integrations/tms/reconciler.py` — Pure `is_mutation_reflected()` for all 5 actions and `apply_live_shipment_to_model()`.
- `backend/app/integrations/tms/client.py` — `TMSClient` read methods and write-ahead `execute_mutation()` ledger executor.
- `backend/app/integrations/tms/pincode_service.py` — `PincodeService` with regex pre-check and `pincode_cache` TTL upsert.
- `backend/app/integrations/tms/ndr_sync.py` — `sync_open_ndrs()` incremental poller and `hydrate_shipment_for_eval()`.
- `backend/tests/test_tms_{reconciler,client,sync_and_pincode}.py` — Unit, fault-injection (`respx` + Postgres `5433`), and guarded live tests.
- `docs/sessions/INDEX.md`, `docs/sessions/03-tms-client.md` — Session index and compact handoff log.

## Schemas, Exports & Commands
- **Tables Touched:** `tenants`, `shipments`, `tms_mutations`, `shipment_events`, `pincode_cache` (no schema changes).
- **Key Exports:** `TMSClient`, `MutationExecutionResult`, `TenantRateLimiter`, `Priority`, `is_mutation_reflected`, `apply_live_shipment_to_model`, `PincodeService`, `PincodeCheckResult`, `sync_open_ndrs`, `hydrate_shipment_for_eval`, `parse_tms_error`.
- **Commands:**
  - `.venv/bin/pytest -v`
  - `RUN_LIVE_SANDBOX_TESTS=1 .venv/bin/pytest -v`
  - `graphify update . && graphify cluster-only .`

## Verification Results
- **Default Suite:** `39 passed, 1 skipped` (`test_live_sandbox_smoke` skipped by default) in `1.35s` against `dellivery-postgres` (`5433`).
- **Live Sandbox Smoke:** `1 passed` (`40 passed` full suite with `RUN_LIVE_SANDBOX_TESTS=1`), verifying `/v1/ndr` pagination and `/v1/pincodes/999999` (`valid=True, serviceable=False`).

## Next Session Handoff
- **Next Step (Step 4):** Implement PII vault masking/unmasking (`pii_vault`), LLM intent/reply pipeline with brand rules & language/script matching, and conversation orchestrator tying `FsmState`, `lock_conversation_for_update`, `PincodeService`, and `TMSClient.execute_mutation()` together.
- **Entry Points:** `backend/app/integrations/tms/` (`TMSClient`, `PincodeService`, `hydrate_shipment_for_eval`), `backend/app/domain/fsm.py`, `backend/app/repositories/conversation_repo.py`.
- **Open Risks:** `429` response JSON shape in live sandbox remains `UNVERIFIED` (parser handles both `{"error": {"code", "message"}}` and plain fallbacks); `PUT`/`POST` after `PREPAID_PENDING` settlement status remains `UNVERIFIED`.
