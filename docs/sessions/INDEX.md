# Session Memory Index

| Session | Focus | Key Files | Status | Doc |
|---|---|---|---|---|
| 01 | TMS API probe, dataset profiling & discovery | `docs/discovery.md`, `docs/tms_contract.md`, `docs/dataset_analysis.md` | Done | — |
| 02 | PostgreSQL schema (9 tables), Alembic, FSM, idempotency & audit repo | `backend/app/models/`, `backend/app/domain/`, `backend/app/repositories/conversation_repo.py` | Done | [02-schema-and-domain.md](02-schema-and-domain.md) |
| 03 | Resilient TMS client, priority rate limiter, reconciler, pincode cache & NDR sync | `backend/app/integrations/tms/`, `backend/tests/test_tms_*.py` | Done | [03-tms-client.md](03-tms-client.md) |
| 04 | PII vault, safety guards, Gemini/Fake LLM provider, templates & orchestrator | `backend/app/agent/`, `backend/tests/test_agent_*.py` | Done | [04-agent-and-safety.md](04-agent-and-safety.md) |
| 05 | FastAPI server, eval hooks, Ops/Chat APIs, reminder worker & G1 eval harness | `backend/app/api/`, `backend/app/workers/`, `backend/scripts/eval_harness.py` | Done | [05-api-worker-and-eval.md](05-api-worker-and-eval.md) |
| 06 | Next.js 15 Ops Console, Audit Timeline & WhatsApp Simulator | `frontend/src/`, `frontend/src/components/` | Done | [06-frontend-ui.md](06-frontend-ui.md) |
| 07 | G2 brand policy API/UI, language enforcement, RTO Turn 1 rule, `.env.example`, `README.md` & `ARCHITECTURE.md` | `backend/app/api/ops_routes.py`, `frontend/src/components/BrandConfigModal.tsx`, `README.md`, `ARCHITECTURE.md` | Done | [07-g2-docs-and-rto-policy.md](07-g2-docs-and-rto-policy.md) |
| 08 | Deep-link fix, 2-turn RTO 100% eval, async outbox worker, circuit breaker & requeue | `backend/app/integrations/tms/circuit_breaker.py`, `backend/app/workers/outbox_worker.py`, `ARCHITECTURE.md` | Done | [08-outbox-circuit-breaker-and-fixes.md](08-outbox-circuit-breaker-and-fixes.md) |
