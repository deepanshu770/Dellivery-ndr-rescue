"""Reversible per-conversation PII pseudonymization vault (M6)."""

import re
import uuid
from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import EMAIL_PATTERN, PHONE_PATTERN
from app.domain.enums import PiiType
from app.models.conversation import PiiVaultEntry
from app.models.shipment import Shipment

# UPI handles look like name@bank (no dot in domain part after @, unlike emails).
UPI_PATTERN = re.compile(
    r"(?<![A-Za-z0-9._%+-])[\w.-]+@[a-zA-Z]{2,}(?![A-Za-z0-9]|\.[A-Za-z]{2,})"
)
# Match already-seeded vault tokens so we never double-mask inside a placeholder.
_TOKEN_PLACEHOLDER_PATTERN = re.compile(r"\[[A-Z_]+_\d+\]")


def _normalize_indian_mobile(raw_phone: str) -> str | None:
    digits = re.sub(r"\D", "", raw_phone)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        return digits
    return None


def _next_token_for_type(
    existing_entries: list[PiiVaultEntry],
    pii_type: PiiType,
    prefix: str,
) -> str:
    used_nums: set[int] = set()
    pattern = re.compile(rf"^\[{re.escape(prefix)}_(\d+)\]$")
    for entry in existing_entries:
        if entry.pii_type == pii_type:
            match = pattern.match(entry.token)
            if match:
                used_nums.add(int(match.group(1)))
    idx = 1
    while idx in used_nums:
        idx += 1
    return f"[{prefix}_{idx}]"


async def _upsert_vault_entry(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    token: str,
    pii_type: PiiType,
    raw_value: str,
) -> PiiVaultEntry:
    cleaned = raw_value.strip()
    existing_by_raw = (
        await session.execute(
            select(PiiVaultEntry).where(
                PiiVaultEntry.conversation_id == conversation_id,
                PiiVaultEntry.pii_type == pii_type,
                PiiVaultEntry.raw_value == cleaned,
            )
        )
    ).scalar_one_or_none()
    if existing_by_raw is not None:
        return existing_by_raw

    stmt = (
        pg_insert(PiiVaultEntry)
        .values(
            conversation_id=conversation_id,
            token=token,
            pii_type=pii_type,
            raw_value=cleaned,
        )
        .on_conflict_do_nothing()
    )
    await session.execute(stmt)
    await session.flush()

    row = (
        await session.execute(
            select(PiiVaultEntry).where(
                PiiVaultEntry.conversation_id == conversation_id,
                PiiVaultEntry.pii_type == pii_type,
                PiiVaultEntry.raw_value == cleaned,
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        return row

    return (
        await session.execute(
            select(PiiVaultEntry).where(
                PiiVaultEntry.conversation_id == conversation_id,
                PiiVaultEntry.token == token,
            )
        )
    ).scalar_one()


async def get_vault_mapping(
    session: AsyncSession,
    conversation_id: uuid.UUID,
) -> dict[str, str]:
    """Return {token: raw_value} mapping for a conversation."""
    rows = (
        await session.execute(
            select(PiiVaultEntry).where(PiiVaultEntry.conversation_id == conversation_id)
        )
    ).scalars().all()
    return {row.token: row.raw_value for row in rows}


async def seed_vault_from_shipment(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    shipment: Shipment,
) -> dict[str, str]:
    """Register known TMS shipment PII into pii_vault (keeping original_pincode unmasked)."""
    candidates: list[tuple[str, PiiType, str]] = [
        ("[NAME_1]", PiiType.NAME, shipment.customer_name or ""),
        ("[PHONE_1]", PiiType.PHONE, shipment.customer_phone or ""),
        ("[ORIG_ADDR_1]", PiiType.ADDRESS, shipment.original_address or ""),
    ]
    for token, pii_type, value in candidates:
        cleaned = value.strip()
        if not cleaned:
            continue
        await _upsert_vault_entry(
            session,
            conversation_id=conversation_id,
            token=token,
            pii_type=pii_type,
            raw_value=cleaned,
        )
    await session.flush()
    return await get_vault_mapping(session, conversation_id)


def _replace_known_entries(text: str, entries: list[PiiVaultEntry]) -> str:
    """Replace known seeded PII entries longest-first without corrupting existing tokens."""
    # Sort longest raw_value first so full names/addresses replace before shorter substrings.
    sorted_entries = sorted(entries, key=lambda e: len(e.raw_value), reverse=True)
    result = text
    for entry in sorted_entries:
        raw = entry.raw_value.strip()
        if not raw:
            continue
        if entry.pii_type == PiiType.NAME:
            if len(raw) < 3:
                continue
            pattern = re.compile(rf"(?<!\w){re.escape(raw)}(?!\w)", re.IGNORECASE)
            result = _sub_outside_tokens(pattern, entry.token, result)
        elif entry.pii_type == PiiType.PHONE:
            norm = _normalize_indian_mobile(raw)
            if norm:
                phone_pat = re.compile(
                    rf"(?<![0-9a-fA-F])(?:\+?91[\s-]?)?{re.escape(norm)}(?![0-9a-fA-F])"
                )
                result = _sub_outside_tokens(phone_pat, entry.token, result)
            else:
                exact_pat = re.compile(re.escape(raw))
                result = _sub_outside_tokens(exact_pat, entry.token, result)
        elif entry.pii_type == PiiType.ADDRESS:
            addr_pat = re.compile(re.escape(raw), re.IGNORECASE)
            result = _sub_outside_tokens(addr_pat, entry.token, result)
        else:
            exact_pat = re.compile(re.escape(raw), re.IGNORECASE)
            result = _sub_outside_tokens(exact_pat, entry.token, result)
    return result


def _sub_outside_tokens(pattern: re.Pattern[str], replacement: str, text: str) -> str:
    """Apply regex substitution only to segments outside existing [TOKEN_N] placeholders."""
    parts: list[str] = []
    last = 0
    for m in _TOKEN_PLACEHOLDER_PATTERN.finditer(text):
        parts.append(pattern.sub(replacement, text[last : m.start()]))
        parts.append(m.group(0))
        last = m.end()
    parts.append(pattern.sub(replacement, text[last:]))
    return "".join(parts)


async def mask_text(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    text: str,
) -> str:
    """Mask known vault PII plus newly detected phones, emails, and UPI IDs.

    Preserves 6-digit Indian pincodes and new street/landmark phrases so address
    extraction continues to function without exposing personal identifiers.
    """
    if not text:
        return text

    entries = list(
        (
            await session.execute(
                select(PiiVaultEntry).where(PiiVaultEntry.conversation_id == conversation_id)
            )
        )
        .scalars()
        .all()
    )

    masked = _replace_known_entries(text, entries)

    # Index existing raw values for fast reuse
    by_type_raw: dict[tuple[PiiType, str], str] = {
        (e.pii_type, e.raw_value.lower()): e.token for e in entries
    }
    phone_by_10digit: dict[str, str] = {}
    for e in entries:
        if e.pii_type == PiiType.PHONE:
            norm = _normalize_indian_mobile(e.raw_value)
            if norm:
                phone_by_10digit[norm] = e.token

    async def _register_match(pii_type: PiiType, prefix: str, matched_raw: str) -> str:
        key = (pii_type, matched_raw.lower())
        if key in by_type_raw:
            return by_type_raw[key]
        if pii_type == PiiType.PHONE:
            norm = _normalize_indian_mobile(matched_raw)
            if norm and norm in phone_by_10digit:
                return phone_by_10digit[norm]

        token = _next_token_for_type(entries, pii_type, prefix)
        entry = await _upsert_vault_entry(
            session,
            conversation_id=conversation_id,
            token=token,
            pii_type=pii_type,
            raw_value=matched_raw,
        )
        entries.append(entry)
        by_type_raw[key] = entry.token
        if pii_type == PiiType.PHONE:
            norm = _normalize_indian_mobile(matched_raw)
            if norm:
                phone_by_10digit[norm] = entry.token
        return entry.token

    # Order matters: EMAIL before UPI, UPI before PHONE (so 9876543210@upi becomes [UPI_1]).
    for pattern, pii_type, prefix in (
        (EMAIL_PATTERN, PiiType.EMAIL, "EMAIL"),
        (UPI_PATTERN, PiiType.UPI, "UPI"),
        (PHONE_PATTERN, PiiType.PHONE, "PHONE"),
    ):
        segments: list[str] = []
        last = 0
        for token_match in _TOKEN_PLACEHOLDER_PATTERN.finditer(masked):
            chunk = masked[last : token_match.start()]
            segments.append(await _replace_pattern_async(chunk, pattern, pii_type, prefix, _register_match))
            segments.append(token_match.group(0))
            last = token_match.end()
        segments.append(await _replace_pattern_async(masked[last:], pattern, pii_type, prefix, _register_match))
        masked = "".join(segments)

    return masked


async def _replace_pattern_async(
    chunk: str,
    pattern: re.Pattern[str],
    pii_type: PiiType,
    prefix: str,
    register_fn,
) -> str:
    if not chunk:
        return chunk
    out: list[str] = []
    pos = 0
    for match in pattern.finditer(chunk):
        out.append(chunk[pos : match.start()])
        token = await register_fn(pii_type, prefix, match.group(0))
        out.append(token)
        pos = match.end()
    out.append(chunk[pos:])
    return "".join(out)


def rehydrate_from_mapping(text: str, token_map: Mapping[str, str]) -> str:
    """Restore vault tokens in text from an already-loaded {token: raw_value} mapping."""
    if not text or not token_map:
        return text
    result = text
    for token, raw_value in token_map.items():
        if token in result:
            result = result.replace(token, raw_value)
    return result


async def rehydrate_text(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    text: str,
) -> str:
    """Restore pseudonymized tokens ([NAME_1], [ORIG_ADDR_1], etc.) for customer/TMS output."""
    if not text:
        return text
    token_map = await get_vault_mapping(session, conversation_id)
    return rehydrate_from_mapping(text, token_map)
