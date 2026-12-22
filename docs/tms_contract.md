# Plain-English Guide to the Dellivery TMS API

> **How we verified this:** Every detail below was tested directly against the live sandbox (`https://d2fx6o52qv8n2b.cloudfront.net`) using `scripts/discovery/probe_tms.py` (56 total requests spaced at least 2.6 seconds apart, saved in `data/pilot_pack/tms_probe_log.json`). Anything we could not directly observe is marked `UNVERIFIED`. All API keys and customer personal details are hidden.

---

## 1. Getting Started & Logging In

- **Base URL:** `https://d2fx6o52qv8n2b.cloudfront.net`
- **Built-in Docs:** `GET /` and `GET /docs` return a short plain-text summary (`200`). There is no public Swagger/OpenAPI spec (`/openapi.json` and `/swagger.json` both return `401`).
- **Getting a Sandbox Key:** Send `POST /v1/sandbox/tenants` with `{"name": "<your-name>"}`. It returns `201` with a `tenant_id`, your `api_key`, and seeds `2,000` sample failed orders (`ndr_events: 2000`) just for your tenant.
- **How to Authenticate:** Every API call (except `/`, `/docs`, and creating a tenant) **must** include this header:
  - `Authorization: Bearer <your_api_key>`
  - Passing `X-API-Key` instead does **not** work (`401 UNAUTHORIZED`).

---

## 2. Speed Limit & Random Server Glitches

- **Speed Limit:** The API docs state **30 requests per minute per key** (`429` + `Retry-After` header if you go too fast).
  - *Note:* Live `429` response text is `UNVERIFIED` because we intentionally stayed below 24 requests/minute during testing.
- **Flaky `500` Errors:** During our first 52 test requests, **3 requests (~5.8%) randomly failed** with `500` `{"error": {"code": "INTERNAL", "message": "Upstream timeout"}}`. Retrying after a short wait succeeded every time.

---

## 3. Reading Orders & Checking Pincodes

### 3.1 Fetch Failed Deliveries: `GET /v1/ndr`
- **What it does:** Lists failed deliveries (`status=open` or `status=closed`), 50 at a time, or looks up one order with `?awb=<AWB>`.
- **Important Quirk (Max Page Size = 50):** Even if you ask for `per_page=100`, the server quietly caps it back down to `per_page: 50`. That means 2,000 orders = 40 pages.
- **How you know you reached the last page:** On page 40, `next_page` becomes `null` (and page 41 returns `data: []`).
- **Response Format (`200`):**
  ```json
  {
    "data": [ /* list of NDR items */ ],
    "page": 1,
    "per_page": 50,
    "total": 2000,
    "next_page": 2
  }
  ```
- **What each NDR item contains:**
  - `ndr_id`, `awb`, `brand`, `reason_code`, `courier_remark`, `attempt_no` (`1` or `2`), `attempted_at` (UTC timestamp), `payment_mode` (`"COD"`), `cod_amount` (integer rupees).
  - `customer`: `name`, `phone`, `preferred_language` (`"hi"`, `"en"`, `"ta"`, or `null`).
  - `address`: `line1`, `city`, `pincode` (no `landmark` field on new NDRs).
  - `items`: list of `{"sku", "name", "qty"}`.
  - `status` (`"open"` or `"closed"`): **Only included when you filter with `?awb=...`**, omitted in bulk pages.

> **Important Watch-Out:** `GET /v1/ndr?awb={awb}` shows the **original frozen snapshot** of the order (for example, it still shows the old address and `"COD"` even after an update). However, its `"status"` flips to `"closed"` after a `reattempt` or `rto`, while staying `"open"` after `payment-mode: prepaid` or `opt-out`.

### 3.2 Get Live Shipment Details: `GET /v1/shipments/{awb}`
- **What it does:** This is the **source of truth** for what is happening on an order right now—its live status, latest address, payment link, opt-out flag, next delivery slot, and full event timeline.
- **Observed `status` values:** `NDR`, `REATTEMPT_SCHEDULED`, `RTO_CONFIRMED` (any others are `UNVERIFIED`).
- **Observed `payment_mode` values:** `COD`, `PREPAID_PENDING` (what it becomes after the customer pays is `UNVERIFIED`).
- **Observed `timeline[].event` values:** `DELIVERY_FAILED`, `REATTEMPT_SCHEDULED`, `ADDRESS_UPDATED`, `PAYMENT_LINK_SENT`, `CUSTOMER_OPTED_OUT`, `RTO_CONFIRMED`.

### 3.3 Check if a Pincode Can Be Delivered: `GET /v1/pincodes/{pincode}`
- **Serviceable 6-digit pincode (`560038`):** Returns `200` `{"pincode": "560038", "valid": true, "serviceable": true}`.
- **Unserviceable 6-digit pincode (`999999`):** Returns `200` `{"pincode": "999999", "valid": true, "serviceable": false}`.
  - **Watch-Out:** Notice `"valid"` is `true` even for `999999`! Always check **both** `valid` AND `serviceable`.
- **Wrong-length pincode (`40002`):** Returns `200` `{"pincode": "40002", "valid": false, "serviceable": false}`.
- **Letters instead of numbers (`abc`):** Returns `404 NOT_FOUND`.

---

## 4. Saving Updates Back to the TMS (Write Endpoints)

Every write endpoint returns `200` with the updated shipment summary, and calling `GET /v1/shipments/{awb}` right afterward immediately shows the change.

| What You Want to Do | Endpoint & Method | Body to Send | Important Rules & What Happens |
|---|---|---|---|
| **Schedule Re-attempt** | `POST /v1/shipments/{awb}/reattempt` | `{"date": "YYYY-MM-DD", "slot": "morning"\|"afternoon"\|"evening", "note": "..."}` | Date must be **today to +3 days (India time)** and **not Sunday** (`422 BAD_DATE` otherwise). Invalid slot gives `422 BAD_SLOT`. Closes the NDR (`status: "closed"`). |
| **Update Address** | `POST /v1/shipments/{awb}/address` | `{"line1": "...", "landmark": "...", "city": "...", "pincode": "..."}` | `landmark` is optional in the API (defaults to `null`), so our chatbot must enforce collecting it. Bad pincodes give `422 NOT_SERVICEABLE`. Calling it on a `REATTEMPT_SCHEDULED` order kept `REATTEMPT_SCHEDULED`; effect on a plain `NDR` order without reattempt is `UNVERIFIED`. |
| **Switch to Prepaid** | `POST /v1/shipments/{awb}/payment-mode` | `{"mode": "prepaid"}` | Sets `payment_mode` to `"PREPAID_PENDING"` and creates `payment_link` (`https://pay.dellivery.example/{awb}`). Anything other than `"prepaid"` gives `422 BAD_MODE`. |
| **Confirm Return (RTO)** | `POST /v1/shipments/{awb}/rto` | `{"reason": "..."}` | Sets shipment status to `"RTO_CONFIRMED"` and closes the NDR (`status: "closed"`). |
| **Customer Opt-Out** | `POST /v1/shipments/{awb}/opt-out` | `{}` | Sets `opted_out: true` and adds `CUSTOMER_OPTED_OUT` to the timeline. Leaves NDR `status` as `"open"`. |
| **Register Webhook** | `POST /v1/webhooks` | `{"url": "https://..."}` | Sending `{}` returned `200 {}` in sandbox; real event delivery behavior is `UNVERIFIED`. |
| **Create Test NDR** | `POST /v1/sandbox/ndr` | `{"reason_code", "language", "customer_name"}` | Creates a fresh test NDR (`201`). *Quirk:* Always sets brand to `"Wakefit"`, amount to `399`, and a default remark/address regardless of `reason_code`. |

---

## 5. Preventing Double-Bookings (`Idempotency-Key`)

This is one of the biggest discoveries from testing:
1. **If you do NOT send an `Idempotency-Key` header:** Sending the same re-attempt request twice returns `200` both times **and creates 2 duplicate bookings** in the shipment timeline. That causes couriers to get penalized.
2. **If you DO send an `Idempotency-Key` header:**
   - Sending the exact same request twice returns `200` with header `idempotent-replay: true`, sends back the saved answer, and creates **only 1** booking.
   - **Critical Quirk:** If you send **different details** (like changing `"afternoon"` to `"evening"`) with the **same `Idempotency-Key`**, the TMS **does NOT reject it with an error (`409`)**—it silently returns `200` with the **old `"afternoon"` answer**!
   - **What our code must do:** Always build the `Idempotency-Key` from `(ndr_id + action + hash of exact request details)` so retries are safe, while new customer changes get a new key.

---

## 6. Error Codes Reference

All errors follow one simple format: `{"error": {"code": "<CODE>", "message": "<explanation>"}}`.

| Status | Error Code | When It Happens |
|---|---|---|
| `400` | `BAD_JSON` | Request body isn't valid JSON (`"Body is not JSON"`). |
| `401` | `UNAUTHORIZED` | Missing/wrong Bearer token, or used `X-API-Key` instead. |
| `404` | `NOT_FOUND` | Unknown AWB (`"No such shipment"`) or non-numeric pincode (`"No such route"`). |
| `422` | `BAD_DATE`, `BAD_SLOT`, `NOT_SERVICEABLE`, `BAD_MODE` | Invalid date/Sunday/past 3 days, bad slot, unserviceable pincode, or non-prepaid mode. |
| `429` | `UNVERIFIED` | Over 30 requests/minute (per docs, includes `Retry-After` header). |
| `500` | `INTERNAL` | Random upstream timeout (~5.8% observed rate) — safe to retry with `Idempotency-Key`. |
