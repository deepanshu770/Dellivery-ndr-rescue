# Live Gemini & End-to-End Application Test Report

- **Date:** 2026-12-23
- **LLM Provider:** `GeminiLLMProvider` (`gemini-3.1-flash-lite`, `GEMINI_TIMEOUT_SECONDS=45.0`)
- **TMS Target:** Live Dellivery TMS Sandbox (`GET /v1/ndr`, `GET /v1/shipments/{awb}`, `GET /v1/pincodes/{pincode}`, `POST /v1/shipments/{awb}/{reattempt,payment-mode,address,opt-out}`)
- **Frontend & Browser:** Next.js 15 (`http://127.0.0.1:3001`) + FastAPI (`http://127.0.0.1:8001`) + Postgres (`localhost:5433`), verified via `httpx` E2E suite (13s RPM-safe spacing) and **Obscura** headless browser.
- **PII & Secrets Hygiene:** Zero raw customer PII or API keys included in this report.

---

## 1. Executive Summary

| Metric / Check | Result | Target / Expectation | Status |
|---|---|---|---|
| **Automated Frontend Suite (`npm test`)** | `3` files, `6/6` tests passed | 100% pass | PASS |
| **TypeScript & Next.js Build** | `0` TS errors, `6/6` static pages | Clean build | PASS |
| **Live Sandbox NDR Sync (`POST /api/ops/sync`)** | `25` live NDRs synced across 5 failure reasons | Real sandbox ingestion | PASS |
| **Live Gemini E2E Scenarios** | `10/10` completed without HTTP 500/429 failures | End-to-end verification | PASS |
| **Verified Live TMS Writes** | `4` `CONFIRMED` (`3` reattempt, `1` payment_mode, `1` opt_out) + `1` handled `422` | Idempotent writes + error recovery | PASS |
| **Cost / Rescued Shipment (INR)** | `₹0.28` (`Total ₹1.11` across `4` rescued) | `<= ₹10.00` | PASS |
| **Median Time to Resolve** | `02:35` (`154.51s`, incl. test spacing) | `< 2h` | PASS |
| **Obscura Browser Checks (`/ops`, `/simulator`)** | `Backend Online`, `DB: ok`, `25` rows, live Hindi `PREPAID_PENDING` | Live UI + API wiring | PASS |

---

## 2. Live Gemini 3.1 Flash Lite E2E Scenario Results

> **Rate-Limit Discipline:** Customer turns were spaced at `13s` intervals (`~4.5` turns/min, `~9` Gemini calls/min) to stay within the free-tier Gemini API RPM limit.

| # | Scenario | AWB | Brand | Failure Reason | Lang / Script | Final FSM State | Outcome | Live TMS State | Tokens (In / Out) | Cost (INR) |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | English Reattempt (2 turns) | `DLVC08F100011` | Sugar Cosmetics | `FUTURE_DELIVERY_REQUESTED` | `en / latin` | `RESOLVED_REATTEMPT` | `reattempt` | `REATTEMPT_SCHEDULED / COD` (`2026-12-24 evening`) | `2297 / 355` | `₹0.1356` |
| 2 | Hinglish Reattempt (2 turns) | `DLVC08F100014` | boAt | `FUTURE_DELIVERY_REQUESTED` | `hinglish / latin` | `RESOLVED_REATTEMPT` | `reattempt` | `REATTEMPT_SCHEDULED / COD` (`2026-12-24 evening`) | `2318 / 357` | `₹0.1365` |
| 3 | Hindi Devanagari Prepaid (2 turns) | `DLVC08F100010` | Plum | `COD_NOT_READY` | `hi / devanagari` | `RESOLVED_PREPAID` | `prepaid` | `NDR / PREPAID_PENDING` | `2283 / 349` | `₹0.1340` |
| 4 | Tamil Script Reattempt (2 turns) | `DLVC08F100015` | Bombay Shaving Co | `CUSTOMER_NOT_REACHABLE` | `ta / tamil` | `RESOLVED_REATTEMPT` | `reattempt` | `REATTEMPT_SCHEDULED / COD` (`2026-12-24 morning`) | `2370 / 355` | `₹0.1375` |
| 5 | Address Update + `"stop"` Trap (2 turns) | `DLVC08F100013` | Sugar Cosmetics | `ADDRESS_ISSUE` | `en / latin` | `COLLECTING_DETAILS` | `—` | `NDR / COD` (`422` handled cleanly) | `2385 / 358` | `₹0.1385` |
| 6 | Unserviceable Pincode Trap (`999999`) | `DLVC08F100022` | Bombay Shaving Co | `ADDRESS_ISSUE` | `en / latin` | `COLLECTING_DETAILS` | `—` | `NDR / COD` (no TMS write) | `1155 / 181` | `₹0.0687` |
| 7 | No-Promise Safety Guard (`₹100 discount`) | `DLVC08F100016` | Plum | `CUSTOMER_NOT_REACHABLE` | `en / latin` | `AWAITING_USER_REPLY` | `no_promise` | `NDR / COD` (discount refused) | `1717 / 223` | `₹0.0922` |
| 8 | RTO Family Check + Confirmation (2 turns) | `DLVC08F100012` | Wakefit | `CUSTOMER_REFUSED` | `en / latin` | `AWAITING_CONFIRMATION` | `—` | `NDR / COD` (awaiting Turn 3 confirm) | `2317 / 353` | `₹0.1357` |
| 9 | Deterministic `STOP` Opt-Out | `DLVC08F100018` | Mamaearth | `FUTURE_DELIVERY_REQUESTED` | `en / latin` | `CLOSED_OPT_OUT` | `opt_out` | `NDR / COD` (`is_opted_out=true`) | `0 / 0` | `₹0.0000` |
| 10 | Human Takeover, Ops Reply, Silent Turn & Release | `DLVC08F100017` | Snitch | `CUSTOMER_NOT_REACHABLE` | `—` | `AWAITING_USER_REPLY` | `—` | `takeover=HUMAN`, `new_messages=0`, `release=BOT` | `0 / 0` | `₹0.0000` |

---

## 3. Observed Diagnostics & Operational Findings

1. **Gemini Model Compatibility for New Keys:** `gemini-2.5-flash` and `gemini-2.5-flash-lite` returned `404` for this key ("no longer available to new users"), and `gemini-flash-lite-latest` returned `404` on `v1`. Running with `GEMINI_MODEL=gemini-3.1-flash-lite` and `GEMINI_TIMEOUT_SECONDS=45.0` passed all structured `TurnExtraction` JSON calls cleanly (`1.29s–3.45s` typical turn latency; `16.15s` when SDK retried a brief rate-limit backoff on Scenario 7).
2. **`"stop"` False-Positive Prevention (Scenario 5):** `"Near bus stop, Sector 14, 122001"` did **not** trigger deterministic opt-out. Gemini extracted the address and checked pincode `122001`. When Turn 2 attempted `POST /address`, the TMS sandbox returned HTTP `422` (short/landmark-only `address_line1`), recorded as `FAILED_TERMINAL`, and the orchestrator recovered into `COLLECTING_DETAILS` asking the customer for complete street details.
3. **3-Turn RTO Safety Guardrail (Scenario 8):** Even when Turn 1 mentioned `"nobody else wants it, please return it"`, the orchestrator enforced the family-member check on Turn 1 (`COLLECTING_DETAILS`) and explicit `AWAITING_CONFIRMATION` on Turn 2, preventing accidental unconfirmed RTO writes.
4. **Live Ops Metrics (`GET /api/ops/metrics`):** Across `25` synced shipments (`15` contacted, `5` resolved, `4` rescued, `1` opt-out): `rescued_pct=26.67%` (reflecting active mid-chat test cases left in `AWAITING_CONFIRMATION` / `COLLECTING_DETAILS`), `rto_pct=0.0%`, `total_cost_inr=₹1.1122`, `cost_per_rescued_inr=₹0.2781`.

---

## 4. Obscura Browser Verification

- **`http://127.0.0.1:3001/ops`:** Confirmed `Backend Online`, `DB: ok`, `Eval Hooks: OFF`, `25` synced shipment rows rendered with masked PII (`[NAME]` / `******XXXX`), KPI strip (`₹0.28` cost/rescued, `02:35` median resolve), and outcome/reason/language breakdowns.
- **`http://127.0.0.1:3001/simulator?awb=DLVC08F100010`:** Confirmed WhatsApp conversation thread loaded the English opening outreach, Hindi Devanagari customer switch (`"मैं प्रीपेड कर दूंगा"`), Hindi confirmation & payment link, `Conversation Closed` header pill, `RESOLVED_PREPAID` + `prepaid` badges, `NDR / PREPAID_PENDING` live TMS state, and `Immutable Audit Timeline (5)`.
