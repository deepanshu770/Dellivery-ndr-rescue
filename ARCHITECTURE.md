# Architecture — Dellivery NDR Rescue

## 1. System Overview

Dellivery NDR Rescue connects the Dellivery TMS API, a stateful PostgreSQL persistence layer, a two-phase conversational orchestrator powered by Gemini (`gemini-3.1-flash-lite`), an async outbox drain worker with a TMS circuit breaker, and a Next.js 15 Ops Console + WhatsApp Simulator.

```mermaid
flowchart LR
    TMS["Dellivery TMS Sandbox (30 RPM, 5xx, Paginated)"]
    Sync["NDR Poller and Reconciler"]
    Client["TMSClient + Priority Token Bucket + Circuit Breaker + Idempotency"]
    Orch["ConversationOrchestrator (Two-Phase Lock)"]
    Vault["Reversible PII Vault and Safety Guards"]
    LLM["GeminiLLMProvider (Structured TurnExtraction)"]
    DB[("PostgreSQL 16 (9 Tables)")]
    Outbox["Async Outbox Worker (Backoff + Max Retries + DLQ)"]
    Worker["Reminder Worker (Max 1 Reminder + Escalate)"]
    API["FastAPI (/api/ops, /api/chat, /api/eval)"]
    UI["Next.js 15 (Ops Console + WhatsApp Simulator)"]

    TMS -->|"GET /v1/ndr (LOW priority)"| Sync
    Sync --> DB
    UI --> API
    API --> Orch
    Orch <--> DB
    Orch -->|"Masked text only"| Vault
    Vault <--> LLM
    Orch -->|"HIGH priority + Idempotency-Key"| Client
    Client -->|"POST reattempt/address/payment-mode/rto/opt-out"| TMS
    Client -->|"GET /v1/shipments/{awb} (409/5xx reconcile)"| TMS
    Orch -->|"On 5xx/Circuit Open: queue PENDING"| DB
    Outbox <-->|"Drain PENDING (LOW priority) / Park DLQ"| DB
    Outbox -->|"HALF_OPEN probe + replay"| Client
    Worker --> DB
```

---

## 2. Data Model & Multi-Tenant Isolation

All tenant-owned data is partitioned by `tenant_key_hash` (SHA-256 of the normalized Bearer token). Plaintext TMS API keys are never stored in PostgreSQL logs or columns (only optionally Fernet-encrypted in `tenants.encrypted_api_key` via `TenantKeyVault` for `/api/eval/*` turn continuity).

| Table | Purpose | Key Constraints / Notes |
|---|---|---|
| `tenants` | Registered TMS tenants | `tenant_key_hash` (PK/unique), optional Fernet `encrypted_api_key` |
| `brand_configs` | Per-brand policy (`G2`) | `brand_name` (unique), `tone`, `allowed_actions`, `supported_languages`, `default_language`, `custom_rules` |
| `shipments` | Local NDR + live TMS snapshot | Unique `(tenant_key_hash, awb)`; stores raw customer snapshot for masking/rehydration |
| `conversations` | Active/closed NDR chat state | Partial unique index `uq_conversations_active_tenant_awb` for non-terminal states; `handler_mode` (`BOT`/`HUMAN`), `fsm_state`, `outcome_class`, token & INR cost counters |
| `pii_vault` | Per-conversation PII placeholders | Maps `[NAME_1]`, `[PHONE_1]`, `[EMAIL_1]`, `[UPI_1]`, `[ORIG_ADDR_1]` to raw values for rehydration |
| `messages` | Inbound & outbound chat log | Stores both `raw_text` and `masked_text`, `detected_language`, `detected_script` |
| `tms_mutations` | Write-ahead idempotency ledger | Unique `idempotency_key` = SHA-256(`tenant_key_hash`, `awb`, `ndr_id`, `action_type`, canonical payload); tracks `attempts`, `http_status`, `idempotent_replay` |
| `shipment_events` | Immutable audit timeline (`M4`) | `BIGSERIAL` append-only; enforced PII-free via `assert_pii_free()` before insert |
| `pincode_cache` | Cached serviceability lookups | Stores `valid`, `serviceable`, `city`, `state` with 7-day TTL (`GET /v1/pincodes/{pincode}`) |

---

## 3. Conversation State Machine & Turn Pipeline

### FSM States
- **Active states:** `INIT` -> `AWAITING_USER_REPLY` <-> `COLLECTING_DETAILS` -> `AWAITING_CONFIRMATION`
- **Terminal states:** `RESOLVED_REATTEMPT`, `RESOLVED_ADDRESS`, `RESOLVED_PREPAID`, `RESOLVED_RTO`, `CLOSED_OPT_OUT`, `CLOSED_ABUSE`, `ESCALATED_NO_REPLY`, `ESCALATED_HUMAN`

### Two-Phase Non-Blocking Turn Execution
1. **Phase 1 (Short DB Lock):** Lock conversation row (`SELECT ... FOR UPDATE`), mask inbound text into `pii_vault`, persist `Message`, increment `turn_count`. If `handler_mode == HUMAN` or state is terminal, return silently. If deterministic `"STOP"` matches (`check_deterministic_opt_out`, ignoring `"bus stop"` / `"stop wasting"`), execute `/opt-out` immediately without calling Gemini. If cumulative `estimated_cost_inr > MAX_CONVERSATION_COST_INR` (`₹10.00`) or `turn_count > MAX_CONVERSATION_TURNS` (`20`), flip `handler_mode = HUMAN`, emit `AUTO_HUMAN_TAKEOVER`, and hand off to Ops with `0` LLM calls.
2. **External I/O (No DB Lock Held):** Call `LLMProvider.extract_turn()` with PII-masked context, enforce `BrandConfig.supported_languages`, validate `GET /v1/pincodes/{pincode}` if an address update is present, and generate bounded LLM replies only for `no_promise`, `redirect`, or `clarify`.
3. **Phase 2 (Short DB Lock):** Re-acquire `FOR UPDATE` lock and re-check `handler_mode == HUMAN` (preventing bot replies or TMS writes if an Ops agent clicked **Take Over** while the LLM was in-flight). Accumulate token usage and INR cost; if `estimated_cost_inr > MAX_CONVERSATION_COST_INR` (`₹10.00`), immediately trigger automatic `HUMAN` takeover (`AUTO_HUMAN_TAKEOVER`, no TMS writes) so Ops handles the query. Otherwise validate deterministic rules (IST today..+3 days, no Sundays, `allowed_actions`, non-empty landmark, 2-turn RTO confirmation after the opening family-member check), run `TMSClient.execute_mutation()` on `confirm_yes` (falling back on 5xx/circuit-open to non-blocking `PENDING` outbox persistence + `TMS_WRITE_QUEUED_OUTBOX` + immediate polite reply), scan outbound text with `check_output_no_promise()`, rehydrate vault placeholders, and persist `Message` + `ShipmentEvent`.

---

## 4. Key Engineering Trade-Offs

1. **Incremental Polling over TMS Webhooks:** `docs/discovery.md` established that `POST /v1/webhooks` drops events. We chose prioritized incremental polling (`GET /v1/ndr`) at `LOW` token-bucket priority (`24 RPM` budget vs `30 RPM` hard cap) so live customer write-backs (`HIGH` priority) never starve behind sync traffic.
2. **Write-Ahead Idempotency, Reconciler, Async Outbox & Circuit Breaker:** Because the TMS randomly returns `5xx` (~5.8%) or drops responses after applying writes, every mutation writes a `PENDING` `tms_mutations` row first with a deterministic `Idempotency-Key`. On `5xx`/timeout/ambiguity, `TMSClient` retries with exponential backoff + jitter and reconciles against `GET /v1/shipments/{awb}` before retrying or escalating `409` conflicts. During sustained TMS outages, `TMSCircuitBreaker` trips `OPEN` after `5` consecutive `5xx`/transport failures (`30s`–`300s` cooldown with `HALF_OPEN` single-request recovery probes), `orchestrator.py` queues confirmed writes in `tms_mutations` (`PENDING`) with an immediate non-blocking customer reply, and `outbox_worker.py` drains queued rows asynchronously at `LOW` priority (`24 RPM` safe) with per-row exponential backoff (`15s`–`300s`) and a `outbox_max_attempts=8` limit that parks exhausted rows as `FAILED_TERMINAL` (`OUTBOX_MAX_RETRIES_EXCEEDED:`) for zero-loss `POST /api/ops/outbox/requeue` recovery.
3. **Strict Deterministic Guardrails Around LLM Extraction:** Gemini only extracts structured intent/slots and writes bounded redirects; all business invariants (Sunday ban, +3 day IST window, serviceable pincode requirement, `allowed_actions`, `supported_languages`, no-promise filter, `"STOP"` opt-out) are enforced in Python so prompt drift cannot cause invalid TMS bookings or financial promises.
4. **Two-Phase Locking vs Long Transaction:** Holding `FOR UPDATE` across a 1–3s Gemini HTTP call would block Ops **Take Over** requests. Splitting Phase 1 and Phase 2 lets Ops take over mid-turn and cleanly abort the pending bot response.
5. **2-Turn `CUSTOMER_REFUSED` RTO Policy:** The `CUSTOMER_REFUSED` opening greeting (`templates.py`) already asks whether a family member placed the COD order, so Turn 1 return intent proceeds directly to `AWAITING_CONFIRMATION` (whose confirmation prompt reiterates the family check) before Turn 2 executes `POST /rto`—preventing redundant looping questions while preserving explicit confirmation and `100%` `rto` benchmark completion.
6. **Cost vs Latency (`gemini-3.1-flash-lite`):** Using `gemini-3.1-flash-lite` with compact masked JSON prompts keeps cost under `₹0.30` per rescued shipment (`₹0.28` observed in live E2E scenarios, well below the `₹10.00` pilot target).

---

## 5. Week 1 Rollout Metrics & Guardrails

In Week 1 of production rollout, Ops and Engineering should monitor:
- **Delivery & Rescue:** Contact rate within 30 minutes (target 100%), re-attempt delivery success rate (`> 70%`), and RTO rate reduction (`31% -> < 24%`).
- **TMS Reliability:** `429` rate (target `0%` under 24 RPM cap), `5xx` recovery/reconciliation rate, and duplicate booking count (`0`).
- **Safety & Cost:** PII-leak audit pass rate (`100%`), `SAFETY_GUARD_TRIGGERED` frequency, human takeover rate, and INR cost per rescued shipment (`<= ₹10`).
