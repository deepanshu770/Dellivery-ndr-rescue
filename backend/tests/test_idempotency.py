"""Unit tests for canonical idempotency key builder and tenant key hashing."""

from datetime import date

import pytest

from app.core.security import PiiViolationError, assert_pii_free, hash_tenant_key
from app.domain.enums import TmsActionType
from app.domain.idempotency import build_idempotency_key, canonicalize_payload


def test_hash_tenant_key_normalizes_bearer_prefix() -> None:
    raw = "dlv_sandbox_test_token_12345"
    h1 = hash_tenant_key(raw)
    h2 = hash_tenant_key(f"Bearer {raw}")
    h3 = hash_tenant_key(f"  bearer   {raw}  ")
    assert len(h1) == 64
    assert h1 == h2 == h3
    assert raw not in h1


def test_hash_tenant_key_rejects_empty() -> None:
    for invalid in ("", "   ", "Bearer", "Bearer   "):
        with pytest.raises(ValueError):
            hash_tenant_key(invalid)


def test_idempotency_key_identical_retries_match_regardless_of_key_order() -> None:
    t_hash = hash_tenant_key("secret-tenant-token")
    k1 = build_idempotency_key(
        t_hash,
        "AWB1001",
        "NDR-1001",
        TmsActionType.REATTEMPT,
        {"date": date(2026, 12, 23), "slot": "afternoon", "note": "Call on gate"},
    )
    k2 = build_idempotency_key(
        t_hash,
        "AWB1001",
        "NDR-1001",
        "reattempt",
        {"note": "Call on gate", "slot": "afternoon", "date": "2026-12-23"},
    )
    assert len(k1) == 64
    assert k1 == k2


def test_idempotency_key_diverges_on_payload_edit() -> None:
    t_hash = hash_tenant_key("secret-tenant-token")
    k_afternoon = build_idempotency_key(
        t_hash,
        "AWB1001",
        "NDR-1001",
        TmsActionType.REATTEMPT,
        {"date": "2026-12-23", "slot": "afternoon", "note": ""},
    )
    k_evening = build_idempotency_key(
        t_hash,
        "AWB1001",
        "NDR-1001",
        TmsActionType.REATTEMPT,
        {"date": "2026-12-23", "slot": "evening", "note": ""},
    )
    assert k_afternoon != k_evening


def test_idempotency_key_diverges_across_tenants_awb_ndr_and_action() -> None:
    t1 = hash_tenant_key("tenant-one")
    t2 = hash_tenant_key("tenant-two")
    base = build_idempotency_key(t1, "AWB1", "NDR1", TmsActionType.RTO, {"reason": "refused"})
    assert base != build_idempotency_key(t2, "AWB1", "NDR1", TmsActionType.RTO, {"reason": "refused"})
    assert base != build_idempotency_key(t1, "AWB2", "NDR1", TmsActionType.RTO, {"reason": "refused"})
    assert base != build_idempotency_key(t1, "AWB1", "NDR2", TmsActionType.RTO, {"reason": "refused"})
    assert base != build_idempotency_key(
        t1, "AWB1", "NDR1", TmsActionType.OPT_OUT, {"reason": "refused"}
    )


def test_canonicalize_payload_is_deterministic() -> None:
    c1 = canonicalize_payload({"b": 2, "a": {"d": 4, "c": 3}})
    c2 = canonicalize_payload({"a": {"c": 3, "d": 4}, "b": 2})
    assert c1 == c2 == '{"a":{"c":3,"d":4},"b":2}'


def test_phone_pattern_hex_boundary_ignores_sha256_and_catches_real_mobile() -> None:
    # 64-char SHA-256 hex digest containing 10 consecutive [6-9]\d{9} digits
    digest = "a1b2c3d49876543210e5f6" + "0" * 42
    assert len(digest) == 64
    assert_pii_free(f"Idempotency key {digest}", {"idempotency_key": digest})

    # Real Indian mobile numbers (plain and +91 prefixed) must still fail
    with pytest.raises(PiiViolationError):
        assert_pii_free("Call " + "98765" + "43210")

    with pytest.raises(PiiViolationError):
        assert_pii_free("Reach at +91 98765" + "43210")
