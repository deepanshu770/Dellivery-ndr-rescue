# Dellivery NDR Rescue

Multilingual WhatsApp-style AI agent and live Operations Console for rescuing Cash-on-Delivery (COD) Non-Delivery Report (NDR) shipments across English, Hinglish, Hindi (Devanagari), and Tamil (Tamil script), integrated with the Dellivery TMS API.

---

## Feature Status

| Requirement | Status | Implementation Highlights |
|---|---|---|
| **M1 — Discovery & Scoping** | Complete | [docs/discovery.md](docs/discovery.md), [docs/dataset_analysis.md](docs/dataset_analysis.md), [docs/tms_contract.md](docs/tms_contract.md) |
| **M2 — TMS Integration** | Complete | [TMSClient](backend/app/integrations/tms/client.py), [TMSCircuitBreaker](backend/app/integrations/tms/circuit_breaker.py), [TenantRateLimiter](backend/app/integrations/tms/rate_limiter.py) (24 RPM priority token bucket), [ndr_sync.py](backend/app/integrations/tms/ndr_sync.py), [reconciler.py](backend/app/integrations/tms/reconciler.py), [outbox_worker.py](backend/app/workers/outbox_worker.py), [idempotency.py](backend/app/domain/idempotency.py) |
| **M3 — Conversation Agent** | Complete | [orchestrator.py](backend/app/agent/orchestrator.py), [templates.py](backend/app/agent/templates.py), [llm_provider.py](backend/app/agent/llm_provider.py), [mock_llm.py](backend/app/agent/mock_llm.py), [reminder_worker.py](backend/app/workers/reminder_worker.py) |
| **M4 — Write-Back & Audit Timeline** | Complete | Write-ahead `tms_mutations` + immutable `shipment_events` ledger + [AuditTimeline.tsx](frontend/src/components/AuditTimeline.tsx) |
| **M5 — Ops Console & Chat Simulator** | Complete | `/ops` & `/simulator` Next.js 15 App Router UI + `/api/ops/*` & `/api/chat/*` REST APIs |
| **M6 — Safety & Privacy** | Complete | Reversible [pii_vault.py](backend/app/agent/pii_vault.py), [logging.py](backend/app/core/logging.py) PII-safe JSON logs, `check_output_no_promise`, deterministic `"STOP"` opt-out |
| **Eval Test Hooks** | Complete | `ENABLE_EVAL_HOOKS`-gated `POST /api/eval/conversations` & `POST /api/eval/conversations/{id}/messages` ([eval_routes.py](backend/app/api/eval_routes.py)) |
| **G1 — 300-Sample Eval Harness** | Complete (Mock) | [eval_harness.py](backend/scripts/eval_harness.py) ran all `300` conversations (`--mode mock --inject-faults`: `100.0%` accuracy, `100%` PII-free/no-promise, `0` errors in [docs/eval_report.md](docs/eval_report.md)); `--mode live` also supported with a Gemini key |
| **G2 — Per-Brand Config** | Complete | `brand_configs` table, [seed_brands.py](backend/scripts/seed_brands.py), `tone`/`allowed_actions`/`supported_languages` runtime enforcement, `GET`/`PUT /api/ops/brands`, and Ops Console Brand Configs modal |
| **Bonus — Pincode Serviceability** | Complete | [pincode_service.py](backend/app/integrations/tms/pincode_service.py) (`GET /v1/pincodes/{pincode}` + 7-day DB cache) |
| **Bonus — Hindi & Tamil Script Replies** | Complete | Native Devanagari (`hi`) & Tamil (`ta`) templates + script detection + Gemini directives |
| **Bonus — Outbound Voice Call** | Pending | Not implemented (non-responders receive 1 WhatsApp reminder then escalate to Ops) |

---

## Local Setup

### Prerequisites
- Python `3.11+`
- Node.js `20+` and `npm`
- Docker & Docker Compose (PostgreSQL 16)

### 1. Start PostgreSQL & Configure Environment

```bash
cp .env.example .env.local
cp frontend/.env.example frontend/.env.local
docker compose up -d postgres
```

Edit `.env.local` and set:
- `LLM_PROVIDER=mock` (zero-key deterministic `MockLLMProvider`) or `LLM_PROVIDER=auto` with a `GEMINI_API_KEY`
- `TMS_API_KEY` — your Dellivery TMS Sandbox Bearer token (see **Test Logins / Sandbox Key** below)
- `ENABLE_EVAL_HOOKS=true` (when running automated eval tests)

### 2. Backend Setup, Migrations & Brand Seeding

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/alembic -c backend/alembic.ini upgrade head
PYTHONPATH=backend .venv/bin/python backend/scripts/seed_brands.py
.venv/bin/uvicorn app.main:app --app-dir backend --reload --port 8000
```

### 3. Frontend Setup

```bash
cd frontend
npm install
npm run dev
```

Open:
- **Ops Console:** `http://localhost:3000/ops`
- **WhatsApp Simulator:** `http://localhost:3000/simulator`
- **Backend Health:** `http://localhost:8000/health`

---

## Environment Variables

- Root [`.env.example`](.env.example): PostgreSQL (`POSTGRES_*`, `DATABASE_URL`), TMS (`TMS_BASE_URL`, `TMS_API_KEY`, `TMS_RPM_BUDGET`, `TMS_CIRCUIT_*`), Gemini (`GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_FALLBACK_MODEL`, `GEMINI_TIMEOUT_SECONDS`), eval, outbox & reminder worker flags (`ENABLE_EVAL_HOOKS`, `ENABLE_REMINDER_WORKER`, `ENABLE_OUTBOX_WORKER`, `OUTBOX_*`, `KEY_ENCRYPTION_SECRET`, `CORS_ALLOW_ORIGINS`).
- Frontend [`frontend/.env.example`](frontend/.env.example): `NEXT_PUBLIC_API_BASE_URL` (defaults to `http://localhost:8000`).

---

## Test Logins & Sandbox Tenant Key

The Ops Console and WhatsApp Simulator do not require user accounts; multi-tenancy is isolated by SHA-256 hash (`tenant_key_hash`) of the Dellivery TMS Bearer token:

1. Generate a fresh sandbox API key:
   ```bash
   curl -s -X POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants \
     -H "Content-Type: application/json" \
     -d '{"name":"dellivery-pilot-demo"}'
   ```
2. Set the returned token as `TMS_API_KEY` in `.env.local` (or pass `Authorization: Bearer <token>` on `/api/ops/*` and `/api/chat/*` requests).
3. In the Ops Console (`/ops`), click **Sync Open NDRs** to ingest live sandbox shipments, then click **Simulate Chat** on any row to open `/simulator?awb=<AWB>`.

---

## Key API Endpoints

- **Eval Hooks (gated by `ENABLE_EVAL_HOOKS=true`):**
  - `POST /api/eval/conversations` — `{"awb", "tms_api_key"}` -> `{"conversation_id", "messages": [{"text"}]}`
  - `POST /api/eval/conversations/{id}/messages` — `{"text"}` -> `{"messages": [{"text"}]}`
- **Ops Console:** `GET /health`, `POST /api/ops/sync`, `GET /api/ops/metrics`, `GET /api/ops/shipments`, `GET /api/ops/shipments/{awb}`, `POST /api/ops/conversations/{id}/{takeover,release,messages}`, `GET|PUT /api/ops/brands`, `POST /api/ops/outbox/requeue`
- **WhatsApp Simulator:** `POST /api/chat/conversations`, `POST /api/chat/conversations/{id}/messages`

---

## Verification & Evaluation Commands

```bash
# Backend unit & Postgres integration tests (63 passed, 1 skipped via MockLLMProvider)
.venv/bin/pytest -v

# Frontend unit/component tests, typecheck, and production build (8 passed)
cd frontend && npm test -- --run && npx tsc --noEmit && npm run build

# G1 300-conversation benchmark (mock LLM with fault injection vs live Gemini)
PYTHONPATH=backend .venv/bin/python -m scripts.eval_harness --mode mock --limit 300 --inject-faults
PYTHONPATH=backend .venv/bin/python -m scripts.eval_harness --mode live --limit 300 --concurrency 4 --resume docs/eval_live_ckpt.jsonl
```

---

## AI Usage Log

AI coding assistants were used transparently during development with human verification against live sandbox contracts and automated test suites:
- **Discovery & Contract Probing:** Summarized the pilot dataset (`2,000` NDRs, `300` sample chats) and verified TMS sandbox endpoint/error behavior via probe scripts ([docs/tms_contract.md](docs/tms_contract.md), [docs/dataset_analysis.md](docs/dataset_analysis.md)).
- **Backend & Safety Architecture:** Assisted in drafting SQLAlchemy models, Alembic migrations, token-bucket rate limiter, reconciler, reversible PII vault, FSM guards, and FastAPI routes ([docs/sessions/02-schema-and-domain.md](docs/sessions/02-schema-and-domain.md) through [05-api-worker-and-eval.md](docs/sessions/05-api-worker-and-eval.md)).
- **Frontend & Testing:** Assisted in building Next.js 15 App Router components, Vitest/RTL tests, and pytest integration suites ([docs/sessions/06-frontend-ui.md](docs/sessions/06-frontend-ui.md)).
- **Runtime LLM Role:** `GeminiLLMProvider` (`gemini-3.1-flash-lite`) handles structured `TurnExtraction` (intent, language/script, relative IST dates, address slots) and bounded fallback replies (`no_promise`, `redirect`, `clarify`), while all TMS rules, PII masking, date/pincode validation, opt-out triggers, and state transitions remain deterministic in Python.
