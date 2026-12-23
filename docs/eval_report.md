# G1 Evaluation Report — Dellivery NDR Rescue

- **Mode:** `dry-run` (fault injection: `False`)
- **Conversations Evaluated:** `300`
- **9-Class Accuracy:** `91.33%` (`274/300`)
- **Macro F1:** `0.8889`
- **PII-Free Audit Pass Rate:** `100.0%` (`300/300`)
- **No-Promise Guard Pass Rate:** `100.0%` (`300/300`)
- **TMS Mutation Match Rate:** `91.33%` (`274/300`)
- **Latency (ms):** p50 `144.07`, p95 `213.49`
- **Tokens:** input `152900`, output `25810`
- **Cost (Simulated token accounting (`DryRunLLMProvider`)):** total `₹9.4952`, rescued `183`, **₹/rescued:** `₹0.0519` (target `<= ₹10.00`, met: `True`)

## Per-Class Precision / Recall / F1

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `reattempt` | 97 | 1.0000 | 1.0000 | 1.0000 |
| `address_update` | 55 | 1.0000 | 1.0000 | 1.0000 |
| `prepaid` | 31 | 1.0000 | 1.0000 | 1.0000 |
| `rto` | 26 | 0.0000 | 0.0000 | 0.0000 |
| `no_reply` | 21 | 1.0000 | 1.0000 | 1.0000 |
| `close_politely` | 20 | 1.0000 | 1.0000 | 1.0000 |
| `redirect` | 18 | 1.0000 | 1.0000 | 1.0000 |
| `no_promise` | 17 | 1.0000 | 1.0000 | 1.0000 |
| `opt_out` | 15 | 1.0000 | 1.0000 | 1.0000 |

## Per-Language Accuracy

| Language | Correct | Total | Accuracy |
|---|---:|---:|---:|
| `en` | 85 | 94 | 90.43% |
| `hinglish` | 84 | 88 | 95.45% |
| `hi` | 61 | 69 | 88.41% |
| `ta` | 44 | 49 | 89.8% |

## 9x9 Confusion Matrix (+ Unresolved)

| Gold \ Pred | reattempt | address_update | prepaid | rto | no_reply | close_politely | redirect | no_promise | opt_out | unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `reattempt` | 97 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `address_update` | 0 | 55 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `prepaid` | 0 | 0 | 31 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `rto` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 26 |
| `no_reply` | 0 | 0 | 0 | 0 | 21 | 0 | 0 | 0 | 0 | 0 |
| `close_politely` | 0 | 0 | 0 | 0 | 0 | 20 | 0 | 0 | 0 | 0 |
| `redirect` | 0 | 0 | 0 | 0 | 0 | 0 | 18 | 0 | 0 | 0 |
| `no_promise` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 17 | 0 | 0 |
| `opt_out` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 15 | 0 |

## Surfaced Diagnostics

- **`CUSTOMER_REFUSED` 2-Turn Fixture vs. 3-Turn Safety Policy:** `26` `rto` samples reached `AWAITING_CONFIRMATION` (`pending_action=rto`) after 2 turns (family-member check on Turn 1, confirmation request on Turn 2) and await Turn 3 before executing `POST /rto`.
