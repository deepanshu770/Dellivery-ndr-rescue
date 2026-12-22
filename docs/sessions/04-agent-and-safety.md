# Session 04 — Reversible PII Vault, Safety Guards, Multilingual Templates & Agent Orchestrator

## Goal & Status
- **Goal:** Fix the Step 3 `PHONE_PATTERN` hex boundary bug and build Step 4 (`backend/app/agent/`): reversible PII vault, deterministic pre/post-LLM safety guards, Gemini + Fake LLM providers with INR cost tracking, brand-aware multilingual opening/fallback templates, and the end-to-end conversation orchestrator.
- **Status:** Complete (`52 passed, 1 skipped` default `.venv/bin/pytest -v`; `test_live_sandbox_smoke` skipped without `RUN_LIVE_SANDBOX_TESTS=1`).

## Key Decisions & Quirks Handled
- **Hex-Safe Phone Regex:** Updated `PHONE_PATTERN` in `backend/app/core/security.py` to `(?<![0-9a-fA-F])(?:\+?91[\s-]?)?[6-9]\d{9}(?![0-9a-fA-F])` so 64-char SHA-256 digests never trigger `PiiViolationError`.
- **PII Vault & Address Extraction Seam:** `pii_vault.py` masks seeded `customer_name`, `customer_phone`, `original_address` (`[NAME_1]`, `[PHONE_1]`, `[ORIG_ADDR_1]`) plus new emails, UPI handles (`UPI_PATTERN` allowing trailing sentence punctuation while excluding `@domain.tld`), and alternate phones (`[PHONE_2]`), while leaving 6-digit pincodes and new street/landmark phrases intact for extraction; `_sanitize_pending_for_llm()` replaces stored `line1` with `[NEW_ADDR_1]`.
- **Two-Phase Non-Blocking Lock for `HUMAN` Race Defense:** `handle_customer_message` releases the Phase 1 `SELECT ... FOR UPDATE` lock before calling `LLMProvider` or `PincodeService`, then re-acquires `lock_conversation_for_update` in Phase 2 and aborts with empty replies and 0 TMS writes if `handler_mode == HUMAN` or state became terminal while in-flight.
- **Zero Unconfirmed TMS Writes & Mid-Confirmation Edits:** `reattempt`, `address_update`, `prepaid`, and `rto` (with single family-member check for `CUSTOMER_REFUSED`) must pass through `AWAITING_CONFIRMATION`; mid-confirmation edits (`modifies_pending_action` or changed fields) update `pending_action` and re-confirm instead of committing stale values. Only standalone `check_deterministic_opt_out()` or explicit `opt_out_intent` writes `/opt-out` immediately.
- **Post-LLM Output Guard:** `check_output_no_promise()` scans outbound clauses across `en`, `hinglish`, `hi`, and `ta`, allows explicit negations, and substitutes `render_no_promise_fallback()` + `SAFETY_GUARD_TRIGGERED` event on unauthorized promises.

## Files Created / Modified
- `pyproject.toml` — Added `google-genai>=1.0.0` dependency.
- `backend/app/core/config.py` — Added `gemini_*` model, API key, timeout, and USD/INR cost-rate settings.
- `backend/app/core/security.py` — Updated `PHONE_PATTERN` to hex-safe boundaries.
- `backend/app/agent/__init__.py` — Exported PII vault, safety, LLM provider, and orchestrator APIs.
- `backend/app/agent/pii_vault.py` — Implemented `seed_vault_from_shipment`, `mask_text`, `rehydrate_text`, `rehydrate_from_mapping`.
- `backend/app/agent/safety.py` — Implemented `check_deterministic_opt_out`, `check_output_no_promise`, `detect_script`, `is_empty_turn`.
- `backend/app/agent/llm_provider.py` — Implemented `TurnExtraction`, `LLMProvider`, `GeminiLLMProvider` (with 1 JSON repair retry + fallback), `FakeLLMProvider`, and `calculate_cost_inr`.
- `backend/app/agent/templates.py` — Built 5x4 brand-tone-aware openings (`en`, `hinglish`, `hi`, `ta`) and deterministic fallbacks/prompts.
- `backend/app/agent/orchestrator.py` — Implemented `start_conversation`, `handle_customer_message`, and `send_no_reply_reminder`.
- `backend/tests/test_idempotency.py` — Added `PHONE_PATTERN` SHA-256 hex boundary regression test.
- `backend/tests/test_agent_pii_and_safety.py`, `backend/tests/test_agent_orchestrator.py` — Unit and Postgres `5433` + `respx` integration tests.
- `docs/sessions/INDEX.md`, `docs/sessions/04-agent-and-safety.md` — Session index and compact handoff log.

## Schemas, Exports & Commands
- **Tables Touched:** `conversations`, `messages`, `pii_vault`, `shipments`, `brand_configs`, `tms_mutations`, `shipment_events`, `pincode_cache` (no DDL changes).
- **Key Exports:** `seed_vault_from_shipment`, `mask_text`, `rehydrate_text`, `check_deterministic_opt_out`, `check_output_no_promise`, `detect_script`, `TurnExtraction`, `GeminiLLMProvider`, `FakeLLMProvider`, `calculate_cost_inr`, `start_conversation`, `handle_customer_message`, `send_no_reply_reminder`.
- **Commands:**
  - `.venv/bin/pytest -v`
  - `graphify update . && graphify cluster-only .`

## Verification Results
- **Full Pytest Suite:** `52 passed, 1 skipped` in `3.17s` against `dellivery-postgres` (`5433`) (`test_live_sandbox_smoke` skipped by default).
- **Graphify Refresh:** `733 nodes, 2463 edges, 31 communities` (`0` LLM tokens).

## Next Session Handoff
- **Next Step (Step 5):** Build FastAPI HTTP API routes, eval runner endpoint/harness, reminder worker hook, and human takeover/ops endpoints wired to `start_conversation`, `handle_customer_message`, `send_no_reply_reminder`, and `sync_open_ndrs`.
- **Entry Points:** `backend/app/agent/orchestrator.py`, `backend/app/agent/llm_provider.py`, `backend/app/integrations/tms/ndr_sync.py`.
- **Open Risks:** Live Gemini JSON extraction accuracy across `sample_conversations.jsonl` (including Tanglish and mid-chat switches) should be benchmarked in Step 5 eval harness; ensure `GEMINI_API_KEY` is provided at runtime for live eval.
