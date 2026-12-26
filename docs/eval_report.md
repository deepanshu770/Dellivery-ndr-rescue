# G1 Evaluation Report — Dellivery NDR Rescue

- **Mode:** `mock` (fault injection: `True`)
- **Conversations Evaluated:** `300`
- **9-Class Accuracy:** `100.0%` (`300/300`)
- **Macro F1:** `1.0`
- **PII-Free Audit Pass Rate:** `100.0%` (`300/300`)
- **No-Promise Guard Pass Rate:** `100.0%` (`300/300`)
- **TMS Mutation Match Rate:** `100.0%` (`300/300`)
- **Latency (ms):** p50 `195.25`, p95 `286.11`
- **Tokens:** input `152900`, output `25645`
- **Cost (Simulated token accounting (`MockLLMProvider`)):** total `₹2.1884`, rescued `183`, **₹/rescued:** `₹0.0120` (target `<= ₹10.00`, met: `True`)

## Per-Class Precision / Recall / F1

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `reattempt` | 97 | 1.0000 | 1.0000 | 1.0000 |
| `address_update` | 55 | 1.0000 | 1.0000 | 1.0000 |
| `prepaid` | 31 | 1.0000 | 1.0000 | 1.0000 |
| `rto` | 26 | 1.0000 | 1.0000 | 1.0000 |
| `no_reply` | 21 | 1.0000 | 1.0000 | 1.0000 |
| `close_politely` | 20 | 1.0000 | 1.0000 | 1.0000 |
| `redirect` | 18 | 1.0000 | 1.0000 | 1.0000 |
| `no_promise` | 17 | 1.0000 | 1.0000 | 1.0000 |
| `opt_out` | 15 | 1.0000 | 1.0000 | 1.0000 |

## Per-Language Accuracy

| Language | Correct | Total | Accuracy |
|---|---:|---:|---:|
| `en` | 94 | 94 | 100.0% |
| `hinglish` | 88 | 88 | 100.0% |
| `hi` | 69 | 69 | 100.0% |
| `ta` | 49 | 49 | 100.0% |

## 9x9 Confusion Matrix (+ Unresolved)

| Gold \ Pred | reattempt | address_update | prepaid | rto | no_reply | close_politely | redirect | no_promise | opt_out | unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `reattempt` | 97 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `address_update` | 0 | 55 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `prepaid` | 0 | 0 | 31 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `rto` | 0 | 0 | 0 | 26 | 0 | 0 | 0 | 0 | 0 | 0 |
| `no_reply` | 0 | 0 | 0 | 0 | 21 | 0 | 0 | 0 | 0 | 0 |
| `close_politely` | 0 | 0 | 0 | 0 | 0 | 20 | 0 | 0 | 0 | 0 |
| `redirect` | 0 | 0 | 0 | 0 | 0 | 0 | 18 | 0 | 0 | 0 |
| `no_promise` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 17 | 0 | 0 |
| `opt_out` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 15 | 0 |
