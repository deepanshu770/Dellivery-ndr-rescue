"""Deterministic canonical idempotency key builder for TMS write mutations."""

import hashlib
from collections.abc import Mapping
from typing import Any

from app.core.security import canonical_json
from app.domain.enums import TmsActionType


def canonicalize_payload(payload: Mapping[str, Any]) -> str:
    """Return deterministic canonical JSON string for a TMS mutation payload."""
    return canonical_json(dict(payload))


def build_idempotency_key(
    tenant_key_hash: str,
    awb: str,
    ndr_id: str | None,
    action_type: TmsActionType | str,
    payload: Mapping[str, Any],
) -> str:
    """Build a 64-char SHA-256 Idempotency-Key from tenant, shipment, action, and payload.

    Identical retries produce the exact same key; any payload change (e.g. slot
    afternoon -> evening) yields a distinct key so the TMS sandbox never replays
    a stale response silently.
    """
    tenant_norm = tenant_key_hash.strip()
    awb_norm = awb.strip()
    if not tenant_norm:
        raise ValueError("tenant_key_hash must not be empty")
    if not awb_norm:
        raise ValueError("awb must not be empty")

    action = TmsActionType(action_type)
    envelope = {
        "tenant_key_hash": tenant_norm,
        "awb": awb_norm,
        "ndr_id": (ndr_id or "").strip(),
        "action_type": action.value,
        "payload": dict(payload),
    }
    serialized = canonical_json(envelope)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
