# Session 05 — FastAPI Server, Eval Hooks, Ops/Chat APIs, Reminder Worker & G1 Harness

## Goal & Status
- **Goal:** Build Step 5 (Day 4): `TenantKeyVault` (ephemeral TTL + Fernet DB column), `M3` single-reminder & escalation worker, FastAPI app with `ENABLE_EVAL_HOOKS`-gated synchronous eval routes, Ops Console (`M5`) + WhatsApp simulator APIs, and the `G1` 300-conversation evaluation harness.
- **Status:** Complete (`58 passed, 1 skipped` full `.venv/bin/pytest -v`; `300`-sample dry-run `G1` harness completed with `91.33%` strict 9-class accuracy, `0.8889` macro F1, `100.0%` PII-free & no-promise audits).

## Key Decisions & Quirks Handled
- **Restart-Safe Encrypted Key Vault:** Added nullable `tenants.encrypted_api_key` via Alembic (`9a8da94165eb`); `TenantKeyVault` resolves `tenant_key_hash -> tms_api_key` via process-local TTL cache, Fernet-encrypted Postgres storage (`KEY_ENCRYPTION_SECRET` or ephemeral dev key), and `Settings.tms_api_key` fallback without ever logging or exposing keys in `repr()`.
- **Non-Blocking Lock Integrity Across HTTP Handlers:** `eval_routes.py` and `chat_routes.py` close the initial lookup transaction before calling `orchestrator.handle_customer_message(...)` so Phase 1 DB locks release before LLM/Pincode I/O.
- **Per-Loop Brand Seeding & Simulated Clocks:** Updated `seed_brands(session_factory=None)` to avoid cross-loop asyncpg engine reuse in pytest, added `ConversationOrchestrator` facade with injectable `now_provider`, and ensured `reminder_worker` + `orchestrator` support deterministic simulated timestamps (`now_utc`/`now_ist`).
- **`CUSTOMER_REFUSED` 2-Turn Dataset vs. 3-Turn Safety Policy:** `sample_conversations.jsonl` supplies 2 turns for all 26 `rto` samples, whereas Session 04 enforces a family-member check on Turn 1 and explicit `AWAITING_CONFIRMATION` on Turn 2; all 26 stopped cleanly in `AWAITING_CONFIRMATION` with 0 unconfirmed `/rto` writes.
- **Live Gemini Calibration Note:** `.env.local` has no `GEMINI_API_KEY` configured yet; `--mode dry-run` (`DryRunLLMProvider`, zero gold-label peeking) verified the full HTTP + mock TMS + reminder pipeline, and `--mode live --limit 300` is ready once `GEMINI_API_KEY` is provided.

## Files Created / Modified
- `backend/app/core/config.py` — Added eval hook, reminder worker, `tms_api_key`, `key_encryption_secret`, and CORS settings.
- `backend/app/models/tenant.py`, `backend/alembic/versions/9a8da94165eb_add_tenant_encrypted_api_key.py` — Added nullable `tenants.encrypted_api_key`.
- `backend/app/core/key_vault.py` — Implemented `TenantKeyVault` and `normalize_tms_api_key`.
- `backend/app/repositories/conversation_repo.py` — Updated `claim_reminder_candidates` outbound check and added `claim_escalation_candidates`.
- `backend/app/agent/orchestrator.py`, `backend/app/agent/__init__.py` — Added `ConversationOrchestrator`, `TurnResult.outbound_replies`, and `now_utc`/`now_provider` hooks.
- `backend/app/workers/reminder_worker.py` — Implemented `run_reminder_sweep` (`REMINDER_SENT` + `ESCALATED`) and `reminder_loop`.
- `backend/app/main.py`, `backend/app/api/deps.py`, `eval_routes.py`, `ops_routes.py`, `chat_routes.py` — FastAPI app factory, CORS, `/health`, `/api/eval/*`, `/api/ops/*`, and `/api/chat/*`.
- `backend/scripts/eval_harness.py`, `backend/scripts/seed_brands.py` — Built `G1` 300-chat harness with `ContractMockTMSTransport` and per-loop brand seeding.
- `backend/tests/test_eval_hooks.py`, `test_ops_api.py`, `test_reminder_worker.py`, `test_eval_harness.py` — Added Step 5 async Postgres + `ASGITransport` integration tests.
- `docs/eval_report.json`, `docs/eval_report.md` — Generated strictly PII-free 300-conversation dry-run benchmark reports.

## Schemas, Exports & Commands
- **Tables & Migrations:** `tenants.encrypted_api_key` (`alembic -c backend/alembic.ini upgrade head` -> `9a8da94165eb`).
- **Key Exports:** `TenantKeyVault`, `ConversationOrchestrator`, `run_reminder_sweep`, `ReminderSweepResult`, `create_app`, `require_eval_hooks_enabled`, `ContractMockTMSTransport`, `run_eval_harness`.
- **Commands:**
  - `.venv/bin/alembic -c backend/alembic.ini upgrade head`
  - `.venv/bin/pytest -v`
  - `PYTHONPATH=backend .venv/bin/python -m scripts.eval_harness --mode dry-run --limit 300`
  - `PYTHONPATH=backend .venv/bin/python -m scripts.eval_harness --mode live --limit 300 --concurrency 4 --resume docs/eval_live_ckpt.jsonl`

## Verification Results
- **Full Pytest Suite:** `58 passed, 1 skipped` in `5.42s` (`test_live_sandbox_smoke` skipped without `RUN_LIVE_SANDBOX_TESTS=1`).
- **G1 Dry-Run (`300` conversations):** `274/300` (`91.33%`) strict accuracy (`8/9` classes at `1.0000` F1; `26` `rto` awaiting Turn 3 confirmation), `0.8889` macro F1, `300/300` (`100%`) PII-free & no-promise audits, `p50=144.07ms`, `p95=213.49ms`, simulated `₹0.0519`/rescued (`183` rescued).
- **Graphify Refresh:** `993 nodes, 3562 edges, 45 communities` (`0` LLM tokens).

## Next Session Handoff
- **Next Step (Step 6):** Build the Next.js/React Ops Console & WhatsApp Simulator UI wired to `/api/ops/*` and `/api/chat/*` (`http://localhost:3000` CORS pre-configured), and run live Gemini `G1` eval once `GEMINI_API_KEY` is set.
- **Entry Points:** `backend/app/main.py`, `backend/app/api/ops_routes.py`, `backend/app/api/chat_routes.py`, `backend/scripts/eval_harness.py`.
- **Open Risks:** Live Gemini accuracy on mixed-script Tamil/Hindi (`sample_conversations.jsonl`) remains unmeasured until `GEMINI_API_KEY` is supplied; decide whether `CUSTOMER_REFUSED` should retain 3 turns (family check + confirmation) or combine with the opening family prompt for 2-turn `rto` completion.
