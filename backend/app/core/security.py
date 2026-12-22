"""Hashing, deterministic JSON canonicalization, and PII hygiene helpers."""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

PHONE_PATTERN = re.compile(r"(?<![0-9a-fA-F])(?:\+?91[\s-]?)?[6-9]\d{9}(?![0-9a-fA-F])")
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BEARER_PATTERN = re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{8,}", re.IGNORECASE)
API_KEY_PATTERN = re.compile(r"\b(?:sk|dlv|tms)_[A-Za-z0-9_\-]{12,}\b")

FORBIDDEN_PII_KEYS: frozenset[str] = frozenset(
    {
        "customer_name",
        "customer_phone",
        "phone",
        "mobile",
        "email",
        "raw_address",
        "original_address",
        "line1",
        "street_address",
        "api_key",
        "bearer_token",
        "authorization",
        "raw_value",
        "raw_text",
    }
)


class PiiViolationError(ValueError):
    """Raised when raw PII or credentials are detected in an audit/log boundary."""


def hash_tenant_key(api_key: str) -> str:
    """Return lowercase SHA-256 hex digest of a Bearer API key without storing plaintext."""
    token = api_key.strip()
    if token.lower() == "bearer":
        token = ""
    elif token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise ValueError("API key must not be empty")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _normalize_for_json(value: Any) -> Any:
    """Recursively convert values into deterministic JSON-serializable primitives."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _normalize_for_json(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_normalize_for_json(item) for item in value]
    return value


def canonical_json(data: Any) -> str:
    """Serialize data deterministically with sorted keys and compact separators."""
    normalized = _normalize_for_json(data)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def scrub_pii_text(text: str) -> str:
    """Redact phone numbers, emails, and Bearer/API tokens from arbitrary text."""
    redacted = BEARER_PATTERN.sub("Bearer [REDACTED_TOKEN]", text)
    redacted = API_KEY_PATTERN.sub("[REDACTED_KEY]", redacted)
    redacted = EMAIL_PATTERN.sub("[REDACTED_EMAIL]", redacted)
    redacted = PHONE_PATTERN.sub("[REDACTED_PHONE]", redacted)
    return redacted


def sanitize_log_value(value: Any) -> Any:
    """Recursively sanitize dictionaries/lists for PII-safe structured logging."""
    if isinstance(value, str):
        return scrub_pii_text(value)
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.lower() in FORBIDDEN_PII_KEYS:
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = sanitize_log_value(v)
        return sanitized
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [sanitize_log_value(item) for item in value]
    return value


def _check_text_pii(text: str, location: str) -> None:
    if PHONE_PATTERN.search(text):
        raise PiiViolationError(f"Raw phone number detected in {location}")
    if EMAIL_PATTERN.search(text):
        raise PiiViolationError(f"Raw email/UPI identifier detected in {location}")
    if BEARER_PATTERN.search(text) or API_KEY_PATTERN.search(text):
        raise PiiViolationError(f"Plaintext credential detected in {location}")


def _check_metadata_pii(obj: Any, path: str = "metadata_masked") -> None:
    if isinstance(obj, str):
        _check_text_pii(obj, path)
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            key_str = str(k)
            if key_str.lower() in FORBIDDEN_PII_KEYS:
                raise PiiViolationError(f"Forbidden PII key '{key_str}' detected in {path}")
            _check_metadata_pii(v, f"{path}.{key_str}")
    elif isinstance(obj, Sequence) and not isinstance(obj, (str, bytes, bytearray)):
        for idx, item in enumerate(obj):
            _check_metadata_pii(item, f"{path}[{idx}]")


def assert_pii_free(summary: str, metadata: Mapping[str, Any] | None = None) -> None:
    """Validate that audit event summary and metadata contain no raw PII or keys."""
    _check_text_pii(summary, "summary_masked")
    if metadata is not None:
        _check_metadata_pii(metadata, "metadata_masked")
