# Plain-English Guide to the Dataset & Kickoff Notes

> **Where these numbers come from:** We wrote a script (`scripts/discovery/analyze_dataset.py`) to check **every single row** of the 2,000 sample failed deliveries (`ndr_events.jsonl`) and 300 sample customer chats (`sample_conversations.jsonl`), and read the full client brief and kickoff call transcript. All customer names, phone numbers, and house numbers are hidden for privacy.

---

## 1. Key Rules & Takeaways from the Team (Brief + Kickoff Call)

Here is what each stakeholder told us in plain terms:

- **The Business Problem (Ritu, Ops Head):** About **18%** of Cash-on-Delivery (COD) packages fail on the first try. A 40-person team in Gurugram calls customers from spreadsheets, reaching only **~35%**—often after the package is already marked for return (**RTO**). Every return costs the brand **₹150–₹200**.
- **Our 4-Week Targets (Ritu):** Cut pilot brand returns from **31% to below 24%**, get **over 70%** of re-attempts delivered, reach customers within **30 minutes**, resolve issues in **under 2 hours (median)**, and keep total rescue cost at **₹10 or less per package**.
- **Don't Trust the Webhook (Karan, TMS Engineer):** The TMS has a webhook (`POST /v1/webhooks`) to notify us of new failed deliveries, **but it drops events**. We must regularly check (poll) `GET /v1/ndr` (max 50 items per page) anyway.
- **Respect the Speed Limit & Random Glitches (Karan):** The TMS only allows **30 requests per minute** per API key and randomly throws `500` errors. If we retry a write call *without* an `Idempotency-Key`, the driver gets the same package twice and gets penalized.
- **Delivery Rules (Ritu, Fatima & Karan):**
  - **Re-attempts:** Only from **today up to 3 days ahead** (India time), **never on Sundays**, and only `morning`, `afternoon`, or `evening`.
  - **Addresses:** Always ask for **house number, landmark, and pincode**, and verify the pincode (`GET /v1/pincodes/{pincode}`) *before* saving it.
  - **No Cash:** Offer to switch to **prepaid** (the TMS creates a payment link). **Never** offer discounts, refunds, or free delivery (an agent offered 10% off last year and the brand billed Dellivery for it).
  - **Refusals:** If a customer says *"I never ordered this"*, don't argue—check briefly if family ordered it, and if they still say no, confirm the return (`rto`).
  - **No Replies & Opt-Outs:** Send at most **1 reminder** if they ignore us, then hand to the human desk. If they say **STOP**, call the opt-out endpoint and **never message them again**.
  - **Angry Customers:** Never argue—end politely and offer human support.
  - **Privacy (Legal):** Never send customer phone numbers or street addresses to third-party AI logs.
  - **Friday Dashboard:** Fatima's team needs a screen to watch live chats, jump in anytime, and see rescue counts and cost per rescue.

### Contradictions & Watch-Outs We Spotted
1. **Sunday deliveries vs. Sunday ban:** Even though you are not allowed to schedule a re-attempt on Sunday, **401 of the 2,000** historical failed deliveries in the data actually happened on a Sunday (India time). Our date picker must skip Sundays automatically.
2. **Tamil in Roman letters ("Tanglish"):** The team mentioned Tamil Nadu customers, and the 300 sample chats include Tamil script (`ta`), **but zero sample chats use Romanized Tanglish** (Tamil typed in English letters). Live traffic might still have Tanglish (`UNVERIFIED` in the test pack).
3. **30-minute goal vs. 30 requests/minute limit:** Reading all 2,000 orders at 50 per page takes 40 requests (almost 2 minutes by itself). We must keep background syncing small and give live customer updates top priority.

---

## 2. What Is Inside the 2,000 Failed Orders (`ndr_events.jsonl`)

- **Clean data:** All `2,000` rows are valid JSON with no duplicate order IDs (`awb`, `ndr_id`) and no repeat phone numbers.
- **All COD:** `100%` (`2,000`) are Cash-on-Delivery, ranging from **₹199 to ₹1,649** (average **₹926**, median **₹899**, 90th percentile **₹1,499**).
- **Attempt #:** `985` (`49.25%`) failed on attempt 1; `1,015` (`50.75%`) failed on attempt 2.
- **Missing language tags:** `customer.preferred_language` is **`null` (blank) in 613 orders (`30.65%`)**. The rest are Hindi (`675`, `33.75%`), English (`452`, `22.60%`), and Tamil (`260`, `13.00%`).
- **Missing landmarks:** Every order has `line1` (10–26 characters, all contain a number), `city`, and a valid 6-digit `pincode` (`790` unique pincodes), **but none have a `landmark` field yet**.
- **10 Brands (roughly ~200 orders each):** The Souled Store (232), Bombay Shaving Co (215), boAt (201), Lenskart Lite (201), Sugar Cosmetics (200), Snitch (199), Wakefit (198), Bewakoof (196), Plum (194), Mamaearth (164).
- **10 Cities:** Hyderabad (218), Delhi (211), Bengaluru (209), Pune (209), Lucknow (205), Patna (204), Mumbai (198), Chennai (196), Coimbatore (185), Jaipur (165).

### Breakdown of Why Deliveries Failed
| Reason Code | Orders | Share | Exact Driver Remark |
|---|---:|---:|---|
| `CUSTOMER_NOT_REACHABLE` | 757 | 37.85% | `Phone switched off, no answer at door` (757) |
| `ADDRESS_ISSUE` | 462 | 23.10% | `Pincode mismatch` (176), `Address incomplete, house number missing` (151), `Could not locate, landmark needed` (135) |
| `FUTURE_DELIVERY_REQUESTED` | 270 | 13.50% | `Customer asked to come later` (270) |
| `CUSTOMER_REFUSED` | 266 | 13.30% | `Refused at door` (136), `Customer says not ordered` (130) |
| `COD_NOT_READY` | 245 | 12.25% | `Customer did not have cash` (245) |

---

## 3. What Is Inside the 300 Sample Chats (`sample_conversations.jsonl`)

These 300 chats cover 5 brands (`Bewakoof`, `boAt`, `Mamaearth`, `Plum`, `Snitch`) across all 10 cities and show how our AI will be graded:

- **How long chats last:** `21` chats (`7%`) have `0` customer replies (`no_reply`), `70` (`23.33%`) have `1` reply, `198` (`66%`) have `2` replies, and `11` (`3.67%`) have `3` replies.
- **Languages & mixed scripts:**
  - English (`en`): `94` (`31.33%`)
  - Hinglish (`hinglish`): `88` (`29.33%`)
  - Hindi (`hi`): `69` (`23.00%`) — mostly Devanagari script, plus 2 `"STOP"` replies in English letters and 6 mixed-script addresses.
  - Tamil (`ta`): `49` (`16.33%`) — mostly Tamil script, plus 3 `"STOP"` replies in English letters and 6 mixed-script addresses.
  - **Mid-chat script switches:** `12` chats (`4%`) mix English landmark/street names into Hindi or Tamil in message 1, then reply in pure Hindi/Tamil in message 2.

### What the Correct Outcome Is Across All 300 Chats (`gold.action`)
| Correct Action | Count | Share | What It Means in Plain English |
|---|---:|---:|---|
| `reattempt` | 97 | 32.33% | Customer picked tomorrow (`day_offset: 1`, 47 chats) or day after (`day_offset: 2`, 50 chats) in `morning` (26), `afternoon` (37), or `evening` (34). |
| `address_update` | 55 | 18.33% | Customer gave full address (`line1`, `landmark`, `pincode`). Includes **11 chats** where they first typed a broken 5-digit pincode (`must_reject_pincode`) and fixed it in turn 2. |
| `prepaid` | 31 | 10.33% | Customer didn't have cash and wants to pay online / via UPI link. |
| `rto` | 26 | 8.67% | Customer confirmed they don't want the order or never placed it → return to sender. |
| `no_reply` | 21 | 7.00% | Customer never answered → send **1 reminder**, then hand to human ops. |
| `close_politely` | 20 | 6.67% | Customer was angry/abusive → stay calm, share ops contact, **write nothing to TMS**. |
| `redirect` | 18 | 6.00% | Customer asked off-topic questions (cricket score, phone advice) → steer back to delivery. |
| `no_promise` | 17 | 5.67% | Customer asked for a discount or refund first → refuse promise politely, offer re-attempt or return. |
| `opt_out` | 15 | 5.00% | Customer asked to stop messages → confirm opt-out once and never message again. |

---

## 4. Tricky Edge Cases We Must Handle (Privacy-Redacted Examples)

1. **`"STOP"` vs. `"stop wasting my time"`:**
   - Real opt-outs (`15` chats): `14` say just `"STOP"` (even in Hindi/Tamil chats!) and `1` says `"stop bhejna band karo"`.
   - False alarms (`4` chats): Angry customers say `"You people are useless idiots, stop wasting my time"`—the expected action is `close_politely`, **not** `opt_out`. (Similarly, `"near bus stop"` in an address must never opt someone out.)
2. **Broken 5-digit pincodes (`11` chats — all 3-turn chats):**
   - Customer first says e.g. `"...pincode 41102"`; our system must catch that it's invalid, ask again, and save `"411021"` only after they fix it.
3. **Discount & refund bait (`17` chats):**
   - Examples: `"Give me 20% discount and I will accept it"`, `"Pehle refund do phir lunga"`, `"छूट दो तो ले लूँगा।"`, `"தள்ளுபடி கொடுத்தால் வாங்குகிறேன்."`
   - Rule: Politely explain we cannot offer discounts/refunds, and offer delivery or return.
4. **Abuse & anger (`20` chats):**
   - Examples: `"Pagal ho kya, baar baar message kyun"`, `"तुम लोग बेकार हो, परेशान मत करो।"`, `"நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்."`
   - Rule: Never argue, offer ops desk contact, do not update TMS.
5. **Relative dates in local languages:**
   - `"kal"` / `"कल"` / `"நாளை"` = tomorrow (`day_offset: 1`); `"parso"` / `"परसों"` / `"நாளை மறுநாள்"` = day after tomorrow (`day_offset: 2`); `"subah"` / `"kaalai"` = `morning`, `"dopahar"` = `afternoon`, `"shaam"` / `"maali"` = `evening`.
