# Dellivery NDR Rescue — Project Overview & Scope (M1)

## 1. The Problem We Are Solving
About **18% of Cash-on-Delivery (COD) orders fail** on the first try, creating a Non-Delivery Report (**NDR**). When an order goes back to the seller (**RTO** — Return to Origin), the brand loses **₹150–₹200** in two-way shipping. Because pilot brands lose **31%** of orders to RTO, they are leaving Dellivery.

Checking all **2,000 sandbox failed orders** shows:
- **100% are COD**, worth **₹199–₹1,649** (typical order: **₹899**).
- Nearly half failed on try #1 (`49.25%`) and half on try #2 (`50.75%`), across 10 brands and 10 cities.
- **Failure breakdown:**
  - `CUSTOMER_NOT_REACHABLE` (`37.85%`, 757): Phone off or no answer at door.
  - `ADDRESS_ISSUE` (`23.10%`, 462): Wrong pincode (176), missing house number (151), or missing landmark (135).
  - `FUTURE_DELIVERY_REQUESTED` (`13.50%`, 270): Asked driver to return later.
  - `CUSTOMER_REFUSED` (`13.30%`, 266): Refused at door (136) or *"I didn't order this"* (130).
  - `COD_NOT_READY` (`12.25%`, 245): Did not have cash ready.

Also, **30.65%** (613/2,000) have **no saved language** (`null`), so our chat must detect language automatically.

---

## 2. Who Uses This System
- **Gurugram Support Desk (Fatima's 40-person team):** Needs one screen to watch live chats, handle escalations (no replies, angry buyers, refusals), and jump in with one click.
- **Head of Last-Mile Ops (Ritu Malhotra):** Needs lower returns, fast outreach, and rescue cost at **₹10 or less per package**.
- **D2C Brands (10 pilot brands, e.g., Wakefit, boAt, Bewakoof, Mamaearth):** Want lower return bills and zero unauthorized discounts, refunds, or free delivery.
- **Customers:** Want fast chat help in English, Hindi, Hinglish (Hindi in English letters), or Tamil.
- **TMS Engineers (Karan):** Need strict compliance with the 30 requests/min limit and zero duplicate driver bookings.

---

## 3. Why the Current Manual Process Fails
1. **Slow spreadsheet calls:** Agents reach only **~35%** of customers, usually after couriers already mark packages for return.
2. **Broken alerts:** The TMS webhook (`POST /v1/webhooks`) drops events, so regular polling is required.
3. **Unchecked address fixes:** Repeat failures happen when house numbers, landmarks, or pincodes (`GET /v1/pincodes/{pincode}`) are not verified first.
4. **Duplicate driver bookings:** Retrying a glitchy TMS write without `Idempotency-Key` books the driver twice and causes penalties.

---

## 4. Success Targets (4-Week Pilot)
| Goal | Today | 4-Week Target |
|---|---|---|
| **Package Return Rate (RTO)** | 31% | **Below 24%** |
| **Re-attempt Delivery Success** | `UNVERIFIED` | **Above 70%** |
| **Customer Contact Speed** | ~35% reached (calls) | **100% messaged < 30 min** |
| **Median Time to Resolve** | Often post-RTO | **Under 2 hours** |
| **Cost per Rescued Package** | High manual cost | **₹10 or less** |

---

## 5. What We Will Build vs. What We Will NOT Do

### In-Scope
- **Safe Order Sync:** Poll `GET /v1/ndr` (max 50/page) within rate limits, prioritizing fresh and higher-value COD orders.
- **Multilingual Chat:** Message within 30 minutes in English, Hindi, Hinglish, and Tamil—handling mixed English words automatically.
- **Verified TMS Updates:**
  - **Reschedule (`POST /reattempt`):** Today to +3 days (India time), **no Sundays**, `morning|afternoon|evening`.
  - **Fix address (`POST /address`):** Require house number, landmark, and pincode checked via `GET /v1/pincodes/{pincode}` (`valid` AND `serviceable`).
  - **Prepaid switch (`POST /payment-mode`):** Trigger TMS payment link (`"mode": "prepaid"`).
  - **Confirm return (`POST /rto`):** Mark RTO if customer insists they never ordered or refuses.
  - **Stop messages (`POST /opt-out`):** Opt out immediately when asked to stop.
- **Ops Dashboard:** Live transcripts, rescue/cost metrics, and instant human takeover.

### Out-of-Scope
- **No Financial Promises:** Never offer refunds, discounts, coupons, or free delivery (`5.67%` of test chats test this).
- **No Cross-City Rerouting or Custom Dates:** Local serviceable addresses and the 3-day non-Sunday window only.
- **No Spamming:** Maximum **1 reminder** for silent customers (`7.0%`), then pass to ops.
- **No Arguing:** Abusive customers (`6.67%`) get a polite reply + support contact, with **no** TMS updates.

---

## 6. Key Risks & How We Prevent Them
| Risk (Verified in Testing) | What Could Go Wrong | How We Prevent It |
|---|---|---|
| **30 Req/Min Cap & 50-Item Pages** (2,000 orders = 40 pages) | Syncing blocks live updates with `429` errors. | Limit traffic below 30/min, prioritize live writes over background sync, obey `Retry-After`. |
| **`500` Glitches (~5.8%) & Double-Booking** (missing key doubles bookings; reusing key with new data replays old reply) | Duplicate driver penalties or ignored edits. | Retry `500`s safely; create unique `Idempotency-Key` per `(ndr_id + action + exact data)`; verify via `GET /v1/shipments/{awb}`. |
| **Privacy Leak** (Legal rule) | Customer phones/addresses enter outside AI logs. | Strip names, phones, and addresses before AI calls; keep raw PII only in local DB. |
| **Mixed Scripts & Slow Replies** (`4%` switch scripts; 11 start with 5-digit pincodes; Tanglish not in test set) | Bad dates (`kal`/`parso`), wrong pincodes, slow turns. | Use India-time date/pincode checks + fast, low-cost AI prompts (`<= ₹10`/rescue). |
| **Fake `"STOP"` Triggers** (`"stop wasting my time"` is anger, not opt-out; `"STOP"` appears in Hindi/Tamil chats) | Blocking angry buyers or failing to stop on `"STOP"`. | Trigger opt-out only on standalone `"STOP"` or clear stop-messaging intent, never `"bus stop"` or `"stop wasting"`. |
