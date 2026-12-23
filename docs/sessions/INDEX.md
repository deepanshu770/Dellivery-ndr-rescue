# Session Memory Index

| Session | Focus | Key Files | Status | Doc |
|---|---|---|---|---|
| 01 | TMS API probe, dataset profiling & discovery | `docs/discovery.md`, `docs/tms_contract.md`, `docs/dataset_analysis.md` | Done | — |
| 02 | PostgreSQL schema (9 tables), Alembic, FSM, idempotency & audit repo | `backend/app/models/`, `backend/app/domain/`, `backend/app/repositories/conversation_repo.py` | Done | [02-schema-and-domain.md](02-schema-and-domain.md) |
| 03 | Resilient TMS client, priority rate limiter, reconciler, pincode cache & NDR sync | `backend/app/integrations/tms/`, `backend/tests/test_tms_*.py` | Done | [03-tms-client.md](03-tms-client.md) |
| 04 | PII vault, safety guards, Gemini/Fake LLM provider, templates & orchestrator | `backend/app/agent/`, `backend/tests/test_agent_*.py` | Done | [04-agent-and-safety.md](04-agent-and-safety.md) |
| 05 | FastAPI server, eval hooks, Ops/Chat APIs, reminder worker & G1 eval harness | `backend/app/api/`, `backend/app/workers/`, `backend/scripts/eval_harness.py` | Done | [05-api-worker-and-eval.md](05-api-worker-and-eval.md) |
