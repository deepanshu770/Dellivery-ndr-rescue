"""Incremental, non-destructive NDR poller and single-AWB eval hydrator."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_tenant_key
from app.domain.enums import (
    EventActor,
    FailureReason,
    TmsPaymentMode,
    TmsShipmentStatus,
)
from app.integrations.tms.client import TMSClient
from app.integrations.tms.rate_limiter import Priority
from app.integrations.tms.reconciler import (
    apply_live_shipment_to_model,
    format_address_line,
)
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.repositories.conversation_repo import record_shipment_event


@dataclass(frozen=True)
class NdrSyncResult:
    """Summary of an incremental GET /v1/ndr sync pass."""

    tenant_key_hash: str
    pages_fetched: int
    total_seen: int
    newly_inserted: int
    updated_existing: int
    last_page_fetched: int
    next_page: int | None


def _parse_iso_datetime(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=UTC)
    if isinstance(raw, str) and raw.strip():
        normalized = raw.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return datetime.now(UTC)


def _parse_failure_reason(raw: Any) -> FailureReason:
    candidate = str(raw or "").strip().upper()
    if candidate in {r.value for r in FailureReason}:
        return FailureReason(candidate)
    return FailureReason.CUSTOMER_NOT_REACHABLE


def _parse_initial_payment_mode(raw: Any) -> TmsPaymentMode:
    candidate = str(raw or "").strip().upper()
    if candidate in {m.value for m in TmsPaymentMode}:
        return TmsPaymentMode(candidate)
    return TmsPaymentMode.COD


def _ndr_item_to_row(tenant_hash: str, item: Mapping[str, Any]) -> dict[str, Any]:
    customer = item.get("customer") if isinstance(item.get("customer"), Mapping) else {}
    address = item.get("address") if isinstance(item.get("address"), Mapping) else {}

    awb = str(item["awb"]).strip()
    ndr_id_raw = item.get("ndr_id")
    ndr_id = str(ndr_id_raw).strip() if ndr_id_raw is not None else None
    pref_lang = customer.get("preferred_language")

    return {
        "tenant_key_hash": tenant_hash,
        "awb": awb,
        "ndr_id": ndr_id,
        "attempt_no": int(item.get("attempt_no") or 1),
        "failure_reason": _parse_failure_reason(item.get("reason_code")),
        "cod_amount": int(item.get("cod_amount") or 0),
        "ndr_created_at": _parse_iso_datetime(item.get("attempted_at")),
        "brand_name": str(item.get("brand") or "Unknown").strip(),
        "preferred_language": str(pref_lang).strip() if pref_lang else None,
        "original_address": format_address_line(address) or "",
        "original_pincode": str(address.get("pincode") or "").strip(),
        "customer_name": str(customer.get("name") or "").strip(),
        "customer_phone": str(customer.get("phone") or "").strip(),
        "raw_ndr_snapshot": dict(item),
        "live_status": TmsShipmentStatus.NDR,
        "live_payment_mode": _parse_initial_payment_mode(item.get("payment_mode")),
    }


async def _ensure_tenant(session: AsyncSession, tenant_hash: str) -> Tenant:
    stmt = (
        pg_insert(Tenant)
        .values(tenant_key_hash=tenant_hash)
        .on_conflict_do_nothing(index_elements=[Tenant.tenant_key_hash])
    )
    await session.execute(stmt)
    return (
        await session.execute(select(Tenant).where(Tenant.tenant_key_hash == tenant_hash))
    ).scalar_one()


async def sync_open_ndrs(
    session: AsyncSession,
    tms_client: TMSClient,
    tms_api_key: str,
    *,
    max_pages: int = 5,
    per_page: int = 50,
    start_page: int = 1,
) -> NdrSyncResult:
    """Incrementally sync open NDRs at LOW priority without clobbering live_* fields."""
    tenant_hash = hash_tenant_key(tms_api_key)
    tenant = await _ensure_tenant(session, tenant_hash)

    page = max(1, int(start_page))
    pages_fetched = 0
    total_seen = 0
    newly_inserted = 0
    updated_existing = 0
    last_page_fetched = page
    next_page: int | None = None

    while pages_fetched < max(1, int(max_pages)):
        payload = await tms_client.list_ndrs(
            tms_api_key,
            status="open",
            page=page,
            per_page=per_page,
            priority=Priority.LOW,
        )
        pages_fetched += 1
        last_page_fetched = page

        raw_items = payload.get("data") or []
        deduped: dict[str, dict[str, Any]] = {}
        for item in raw_items:
            if isinstance(item, Mapping) and item.get("awb"):
                row = _ndr_item_to_row(tenant_hash, item)
                deduped[row["awb"]] = row

        rows = list(deduped.values())
        if rows:
            total_seen += len(rows)
            awbs = [r["awb"] for r in rows]
            existing_awbs = set(
                (
                    await session.execute(
                        select(Shipment.awb).where(
                            Shipment.tenant_key_hash == tenant_hash,
                            Shipment.awb.in_(awbs),
                        )
                    )
                )
                .scalars()
                .all()
            )

            now = datetime.now(UTC)
            insert_stmt = pg_insert(Shipment).values(rows)
            # Never overwrite live_* fields from the immutable /v1/ndr snapshot.
            upsert_stmt = insert_stmt.on_conflict_do_update(
                constraint="uq_shipments_tenant_awb",
                set_={
                    "ndr_id": insert_stmt.excluded.ndr_id,
                    "attempt_no": insert_stmt.excluded.attempt_no,
                    "failure_reason": insert_stmt.excluded.failure_reason,
                    "cod_amount": insert_stmt.excluded.cod_amount,
                    "ndr_created_at": insert_stmt.excluded.ndr_created_at,
                    "brand_name": insert_stmt.excluded.brand_name,
                    "preferred_language": insert_stmt.excluded.preferred_language,
                    "original_address": insert_stmt.excluded.original_address,
                    "original_pincode": insert_stmt.excluded.original_pincode,
                    "customer_name": insert_stmt.excluded.customer_name,
                    "customer_phone": insert_stmt.excluded.customer_phone,
                    "raw_ndr_snapshot": insert_stmt.excluded.raw_ndr_snapshot,
                    "updated_at": now,
                },
            ).returning(Shipment.id, Shipment.awb)

            returned = (await session.execute(upsert_stmt)).all()
            rows_by_awb = {r["awb"]: r for r in rows}

            for shipment_id, awb in returned:
                if awb in existing_awbs:
                    updated_existing += 1
                    continue
                newly_inserted += 1
                row = rows_by_awb[awb]
                reason_val = row["failure_reason"].value
                await record_shipment_event(
                    session,
                    tenant_key_hash=tenant_hash,
                    shipment_id=shipment_id,
                    awb=awb,
                    event_type="NDR_INGESTED",
                    actor=EventActor.TMS,
                    summary_masked=(
                        f"Ingested open NDR {row['ndr_id'] or awb} "
                        f"({reason_val}, attempt {row['attempt_no']})"
                    ),
                    metadata_masked={
                        "ndr_id": row["ndr_id"],
                        "failure_reason": reason_val,
                        "attempt_no": row["attempt_no"],
                        "brand_name": row["brand_name"],
                        "cod_amount": row["cod_amount"],
                        "pincode": row["original_pincode"],
                    },
                )

        raw_next = payload.get("next_page")
        next_page = int(raw_next) if raw_next is not None else None
        if next_page is None:
            break
        page = next_page

    tenant.last_ndr_page = last_page_fetched
    tenant.last_synced_at = datetime.now(UTC)
    await session.flush()

    return NdrSyncResult(
        tenant_key_hash=tenant_hash,
        pages_fetched=pages_fetched,
        total_seen=total_seen,
        newly_inserted=newly_inserted,
        updated_existing=updated_existing,
        last_page_fetched=last_page_fetched,
        next_page=next_page,
    )


def _extract_reason_from_timeline(live_resp: Mapping[str, Any]) -> FailureReason:
    timeline = live_resp.get("timeline")
    if isinstance(timeline, list):
        for entry in timeline:
            if isinstance(entry, Mapping) and entry.get("event") == "DELIVERY_FAILED":
                return _parse_failure_reason(entry.get("detail"))
    return FailureReason.CUSTOMER_NOT_REACHABLE


async def hydrate_shipment_for_eval(
    session: AsyncSession,
    tms_client: TMSClient,
    tms_api_key: str,
    awb: str,
) -> Shipment:
    """Hydrate a single AWB with both /v1/ndr?awb=... snapshot and live /v1/shipments/{awb}."""
    tenant_hash = hash_tenant_key(tms_api_key)
    clean_awb = awb.strip()
    await _ensure_tenant(session, tenant_hash)

    ndr_resp, live_resp = await asyncio.gather(
        tms_client.list_ndrs(
            tms_api_key,
            status=None,
            page=1,
            per_page=1,
            awb=clean_awb,
            priority=Priority.HIGH,
        ),
        tms_client.get_shipment(
            tms_api_key,
            clean_awb,
            priority=Priority.HIGH,
        ),
    )

    ndr_items = ndr_resp.get("data") or []
    ndr_item = next(
        (item for item in ndr_items if isinstance(item, Mapping) and str(item.get("awb", "")).strip() == clean_awb),
        ndr_items[0] if ndr_items and isinstance(ndr_items[0], Mapping) else None,
    )

    shipment = (
        await session.execute(
            select(Shipment)
            .where(Shipment.tenant_key_hash == tenant_hash, Shipment.awb == clean_awb)
            .with_for_update()
        )
    ).scalar_one_or_none()

    newly_created = shipment is None

    if ndr_item is not None:
        row = _ndr_item_to_row(tenant_hash, ndr_item)
        if shipment is None:
            shipment = Shipment(**row)
            session.add(shipment)
        else:
            for field_name in (
                "ndr_id",
                "attempt_no",
                "failure_reason",
                "cod_amount",
                "ndr_created_at",
                "brand_name",
                "preferred_language",
                "original_address",
                "original_pincode",
                "customer_name",
                "customer_phone",
                "raw_ndr_snapshot",
            ):
                setattr(shipment, field_name, row[field_name])
    elif shipment is None:
        addr = live_resp.get("address") if isinstance(live_resp.get("address"), Mapping) else {}
        shipment = Shipment(
            tenant_key_hash=tenant_hash,
            awb=clean_awb,
            ndr_id=None,
            attempt_no=1,
            failure_reason=_extract_reason_from_timeline(live_resp),
            cod_amount=int(live_resp.get("cod_amount") or 0),
            ndr_created_at=datetime.now(UTC),
            brand_name=str(live_resp.get("brand") or "Unknown").strip(),
            preferred_language=None,
            original_address=format_address_line(addr) or "",
            original_pincode=str(addr.get("pincode") or "").strip(),
            customer_name="Customer",
            customer_phone="0000000000",
            raw_ndr_snapshot=dict(live_resp),
        )
        session.add(shipment)

    apply_live_shipment_to_model(shipment, live_resp)
    await session.flush()

    if newly_created:
        await record_shipment_event(
            session,
            tenant_key_hash=tenant_hash,
            shipment_id=shipment.id,
            awb=clean_awb,
            event_type="NDR_INGESTED",
            actor=EventActor.TMS,
            summary_masked=(
                f"Hydrated NDR {shipment.ndr_id or clean_awb} "
                f"({shipment.failure_reason.value}, attempt {shipment.attempt_no})"
            ),
            metadata_masked={
                "ndr_id": shipment.ndr_id,
                "failure_reason": shipment.failure_reason.value,
                "attempt_no": shipment.attempt_no,
                "brand_name": shipment.brand_name,
                "cod_amount": shipment.cod_amount,
                "pincode": shipment.original_pincode,
            },
        )
        await session.flush()

    return shipment
