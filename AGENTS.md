# AGENTS.md — Dellivery NDR Rescue Engineering Rules

These rules apply automatically to every Antigravity CLI session in this repository.

## 1. Graphify Graph Context (Zero-LLM AST Mode)
- **Start of every session:** When `graphify-out/graph.json` exists, read `docs/sessions/INDEX.md` and `graphify-out/GRAPH_REPORT.md` first.
- Use targeted graph queries instead of scanning or reading whole directories:
  - `graphify query "<question>" --budget 1500`
  - `graphify affected "<symbol>" --depth 2`
  - `graphify path "<A>" "<B>"`
  - Only open the specific files and line ranges the graph points to.
- **End of every session:** After all code/schema edits are complete, refresh the graph locally with zero LLM tokens:
  - First build: `graphify extract . --code-only && graphify cluster-only .`
  - Subsequent sessions: `graphify update . && graphify cluster-only .`
- Keep `data/pilot_pack/`, `.env*`, `.venv/`, `__pycache__/`, `node_modules/`, `.git/`, and `graphify-out/` excluded via `.graphifyignore`, and keep `graphify-out/` in `.gitignore`.

## 2. Compact Per-Session Memory Log (`docs/sessions/`)
- Maintain `docs/sessions/INDEX.md` as a 1-line-per-session table (`Session | Focus | Key Files | Status | Doc`).
- At the end of **every** session, write `docs/sessions/<NN>-<slug>.md` (**strictly <= 120 lines**, zero raw PII, zero API keys) using these exact section headings:
  - `## Goal & Status`
  - `## Key Decisions & Quirks Handled`
  - `## Files Created / Modified` (path + 1-line role)
  - `## Schemas, Exports & Commands` (exact table names, key functions, test/migration commands)
  - `## Verification Results` (exact pass/fail counts)
  - `## Next Session Handoff` (exact entry points & open risks)

## 3. Domain, Multi-Tenant & PII Hygiene
- **Zero Contract Guessing:** Match verified TMS enums, error codes, and dataset rules in `docs/tms_contract.md` and `docs/dataset_analysis.md` verbatim.
- **PII & Audit Hygiene:** `shipment_events`, `docs/sessions/`, `AGENTS.md`, tests, and logs must NEVER contain raw phone numbers, customer names, emails, unmasked street addresses, or plaintext API keys. Raw PII lives only in `shipments` (local snapshot), `messages.raw_text`, and `pii_vault.raw_value`.
- **Multi-Tenant Isolation:** Scope all shipment, conversation, sync, mutation, and event records by `tenant_key_hash` (SHA-256 of the Bearer token); never store plaintext API keys in PostgreSQL.
- **TMS Idempotency:** Never retry a TMS write without an `Idempotency-Key` derived deterministically from `(tenant_key_hash, awb, ndr_id, action_type, canonical_payload)`.
