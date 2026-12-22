# Session 02 — PostgreSQL Schema, Migrations, Idempotency, Audit & Domain FSM

## Goal & Status
- **Goal:** Configure Graphify + session logging in `AGENTS.md`, stand up PostgreSQL 16, implement all 9 schema tables + Alembic migration, pure domain rules (idempotency, IST scheduling, FSM), row-locking/audit repository helpers, idempotent brand seeding, and tests.
- **Status:** Complete (`26/26` pytest unit + Postgres integration tests passing).

## Key Decisions & Quirks Handled
- **Non-conflicting Postgres Port:** Host port `5432` was occupied by an unrelated container, so `docker-compose.yml` maps `${POSTGRES_PORT:-5433}:5432` (`dellivery-postgres`, `postgres:16-alpine`).
- **Alembic Enum Lifecycle:** `pg_enum()` stores exact lowercase/verified `.value` strings (`morning`, `reattempt`, `en`, `latin`, `payment_mode`), and migration `downgrade()` drops all 15 PostgreSQL `ENUM` types cleanly.
- **Bearer Normalization:** `hash_tenant_key()` strips `"Bearer"` (case-insensitive) and rejects empty/bare `"Bearer"` tokens before computing SHA-256.
- **FSM & TMS Quirks:** `prepaid` and `opt_out` resolve locally even though `/v1/ndr` stays `"open"`; `close_politely` transitions to `CLOSED_ABUSE` with `tms_action=None` (never `/opt-out`); `address_update` enforces non-empty `landmark` and `pincode_valid=True AND pincode_serviceable=True` before `AWAITING_CONFIRMATION`.
- **PII Guardrail:** `record_shipment_event()` runs `assert_pii_free()` before flushing to `shipment_events`, rejecting raw Indian phones, emails/UPIs, Bearer/API keys, and forbidden PII keys.

## Files Created / Modified
- `AGENTS.md` — Persistent Graphify AST, `docs/sessions/` log, multi-tenant, and PII hygiene rules.
- `.graphifyignore`, `.gitignore` — Excludes `data/pilot_pack/`, `.env*`, `.venv/`, and `graphify-out/`.
- `docs/sessions/INDEX.md`, `docs/sessions/02-schema-and-domain.md` — Session index & compact handoff log.
- `docker-compose.yml`, `.env.example`, `pyproject.toml` — Postgres 16 container (`5433`) & Python 3.12 project deps.
- `backend/app/core/{config,db,security,logging}.py` — Settings, async `asyncpg` engine, SHA-256/JSON canonicalization, PII-safe logger.
- `backend/app/domain/{enums,idempotency,scheduling,fsm}.py` — Verified enums, deterministic key builder, IST date/slot validator, FSM rules.
- `backend/app/models/{pg_enums,tenant,shipment,conversation,ledger,__init__}.py` — All 9 SQLAlchemy 2.0 ORM tables + partial unique index.
- `backend/app/repositories/conversation_repo.py` — `lock_conversation_for_update`, `record_shipment_event`, `claim_reminder_candidates`.
- `backend/alembic/{alembic.ini,env.py,script.py.mako,versions/59a366651fb6_initial_schema.py}` — Async Alembic setup & initial migration.
- `backend/scripts/seed_brands.py` — Idempotent upsert for all 10 verified pilot brands.
- `backend/tests/{conftest,test_idempotency,test_scheduling,test_fsm,test_db_integration}.py` — Unit + Postgres integration suite.

## Schemas, Exports & Commands
- **Tables (9):** `tenants`, `brand_configs`, `shipments`, `conversations` (`uq_conversations_active_tenant_awb` partial unique index), `pii_vault`, `messages`, `tms_mutations` (`idempotency_key` unique), `shipment_events` (`BIGSERIAL`, PII-free), `pincode_cache`.
- **Key Exports:** `build_idempotency_key`, `validate_reattempt_schedule`, `next_valid_dates`, `evaluate_outcome`, `escalate_to_human`, `lock_conversation_for_update`, `record_shipment_event`, `claim_reminder_candidates`, `hash_tenant_key`.
- **Commands:**
  - `docker compose up -d`
  - `.venv/bin/alembic -c backend/alembic.ini upgrade head`
  - `PYTHONPATH=backend .venv/bin/python backend/scripts/seed_brands.py`
  - `.venv/bin/pytest -v`
  - `graphify extract . --code-only && graphify cluster-only .`

## Verification Results
- **Alembic:** `upgrade head` -> `downgrade base` -> `upgrade head` passed (`59a366651fb6`).
- **Brand Seed:** Ran twice cleanly (`10` rows upserted, `10` total in `brand_configs`).
- **Tests:** `26 passed, 0 failed` (`pytest -v` against live `dellivery-postgres`).
- **Graphify:** `graphify-out/graph.json` (`323` nodes, `800` edges, `15` communities; `0` `pilot_pack` nodes).

## Next Session Handoff
- **Next Step (Step 3):** Build live TMS HTTP client (`backend/app/clients/tms_client.py` or `backend/app/services/`) with token-bucket rate limiter (< 30 req/min), `500`/`429` retry handling, write-ahead `tms_mutations` execution + `Idempotency-Key` header, and `GET /v1/shipments/{awb}` reconciliation.
- **Entry Points:** `backend/app/models/ledger.py` (`TmsMutation`), `backend/app/domain/idempotency.py`, `docs/tms_contract.md`.
- **Open Risks:** Live `429` payload and non-`NDR`/`REATTEMPT_SCHEDULED`/`RTO_CONFIRMED` edge statuses remain `UNVERIFIED` until Step 3 live client tests.
