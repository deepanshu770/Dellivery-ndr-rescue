# Session 07 — G2 Brand Policy UI/API, MockLLMProvider, Eval & Submission Docs

## Goal & Status
- **Goal:** Complete partially done items: enforce `BrandConfig.supported_languages`, add `GET/PUT /api/ops/brands` + Ops Console Brand Configs modal (G2), create zero-key `MockLLMProvider` (`LLM_PROVIDER=auto|mock|gemini`), run full pytest + 300-sample fault-injected eval, complete `.env.example`, and write `README.md` + `ARCHITECTURE.md`.
- **Status:** Complete (`60 passed, 1 skipped` full `.venv/bin/pytest -v`; `7/7` Vitest; `0` TS errors; `300`-sample `--mode mock --inject-faults` eval completed with `91.33%` accuracy, `100%` PII-free/no-promise, `0` errors).

## Key Decisions & Quirks Handled
- **G2 Language Enforcement (`templates.py` + `orchestrator.py`):** Added `enforce_supported_language()` and updated `resolve_opening_language()` so brands restricting `supported_languages` clamp opening and turn-level replies to `default_language` (or first supported language) and its canonical script.
- **SQLAlchemy Identity Map on `PUT /api/ops/brands/{brand_name}`:** `BrandConfig` has no `updated_at` column, and querying `existing` before `pg_insert(...).on_conflict_do_update(...).returning(BrandConfig)` returned a stale cached ORM instance until `execution_options={"populate_existing": True}` was added.
- **Zero-Key `MockLLMProvider` (`mock_llm.py`):** Extracted and enhanced the rule-based extractor (handling ISO dates, mid-confirmation edits, explicit `"no landmark"`, `family_did_not_order`, and vault placeholder stripping so `[UPI_1]` does not false-trigger `prepaid`), wired `LLM_PROVIDER=auto|mock|gemini` in `config.py`/`main.py`, and reused `MockLLMProvider` in `eval_harness.py` (`DryRunLLMProvider` alias) and tests.
- **Cost & Message Limit Auto-Takeover (`orchestrator.py` + `config.py`):** Added `max_conversation_cost_inr` (`₹10.00`) and `max_conversation_turns` (`20`); Phase 1 and Phase 2 invoke `_trigger_auto_human_takeover()` (`handler_mode=HUMAN`, `AUTO_HUMAN_TAKEOVER` event, `render_human_handoff`) whenever limits are exceeded.

## Files Created / Modified
- `backend/app/agent/mock_llm.py`, `__init__.py`, `core/config.py`, `main.py` — Added `MockLLMProvider` and `LLM_PROVIDER=auto|mock|gemini` routing.
- `backend/app/agent/templates.py`, `orchestrator.py`, `llm_provider.py` — Added `enforce_supported_language()` and `family_did_not_order` prompt guidance.
- `backend/app/api/ops_routes.py` — Added `BrandConfigOut`, `BrandConfigListResponse`, `BrandConfigUpdateRequest`, `GET /api/ops/brands`, and `PUT /api/ops/brands/{brand_name}`.
- `backend/scripts/eval_harness.py`, `tests/test_agent_orchestrator.py`, `tests/test_eval_hooks.py`, `tests/test_agent_pii_and_safety.py`, `tests/test_ops_api.py` — Reused `MockLLMProvider` and added G2 tests.
- `frontend/src/lib/{types.ts,api.ts}`, `frontend/src/components/{BrandConfigModal.tsx,ShipmentFilters.tsx,OpsConsole.tsx,__tests__/OpsConsole.test.tsx}` — Added G2 Brand Configs modal editor and tests.
- `.env.example`, `README.md`, `ARCHITECTURE.md` — Completed env template and submission docs.

## Schemas, Exports & Commands
- **API Endpoints Added:** `GET /api/ops/brands`, `PUT /api/ops/brands/{brand_name}`.
- **Key Exports Added:** `MockLLMProvider`, `enforce_supported_language`, `BrandConfigOut`, `BrandConfigModal`.
- **Commands:**
  - `.venv/bin/pytest -v`
  - `cd frontend && npm test -- --run && npx tsc --noEmit && npm run build`
  - `PYTHONPATH=backend .venv/bin/python -m scripts.eval_harness --mode mock --limit 300 --inject-faults`

## Verification Results
- **Backend Pytest (`-v`):** `60 passed, 1 skipped` (`test_live_sandbox_smoke` skipped without `RUN_LIVE_SANDBOX_TESTS=1`).
- **Frontend Suite & Typecheck:** `3` test files (`7/7` tests passed), `npx tsc --noEmit` (`0` errors).
- **G1 Eval (`--mode mock --limit 300 --inject-faults`):** `274/300` (`91.33%`) accuracy (`8/9` classes `1.0000` F1; `26` `rto` awaiting Turn 3 confirm), `0.8889` macro F1, `100%` PII-free & no-promise, `p50=133.78ms`, `p95=206.9ms`, `0` errors.

## Next Session Handoff
- **Submission Remaining:** Deploy backend (`LLM_PROVIDER=mock` if no Gemini key, or `auto`/`gemini` with valid key) + Postgres + Next.js with `ENABLE_EVAL_HOOKS=true`, verify in incognito, and push to a public GitHub repo.

