"""Pure remote-state comparator for lost-response reconciliation and live model sync."""

from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any

from app.domain.enums import (
    DeliverySlot,
    TmsActionType,
    TmsPaymentMode,
    TmsShipmentStatus,
)
from app.models.shipment import Shipment


def _norm_text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).lower()


def _has_timeline_event(
    live_shipment_json: Mapping[str, Any],
    event_name: str,
    detail_prefix: str | None = None,
) -> bool:
    timeline = live_shipment_json.get("timeline")
    if not isinstance(timeline, list):
        return False
    target_prefix = _norm_text(detail_prefix) if detail_prefix is not None else None
    for entry in timeline:
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("event", "")).strip().upper() != event_name:
            continue
        if target_prefix is None:
            return True
        if _norm_text(entry.get("detail")).startswith(target_prefix):
            return True
    return False


def is_mutation_reflected(
    action_type: TmsActionType | str,
    canonical_payload: Mapping[str, Any],
    live_shipment_json: Mapping[str, Any],
) -> bool:
    """Return True if live GET /v1/shipments/{awb} already reflects the intended write."""
    action = TmsActionType(action_type)

    if action == TmsActionType.REATTEMPT:
        target_date = str(canonical_payload.get("date", "")).strip()
        target_slot = str(canonical_payload.get("slot", "")).strip().lower()
        if not target_date or not target_slot:
            return False

        next_attempt = live_shipment_json.get("next_attempt")
        if isinstance(next_attempt, Mapping):
            live_date = str(next_attempt.get("date", "")).strip()
            live_slot = str(next_attempt.get("slot", "")).strip().lower()
            if live_date == target_date and live_slot == target_slot:
                return True

        return _has_timeline_event(
            live_shipment_json,
            "REATTEMPT_SCHEDULED",
            detail_prefix=f"{target_date} {target_slot}",
        )

    if action == TmsActionType.ADDRESS:
        live_addr = live_shipment_json.get("address")
        if not isinstance(live_addr, Mapping):
            return False

        target_line1 = _norm_text(canonical_payload.get("line1"))
        target_city = _norm_text(canonical_payload.get("city"))
        target_pin = str(canonical_payload.get("pincode", "")).strip()
        target_landmark = _norm_text(canonical_payload.get("landmark"))

        if not (target_line1 and target_city and target_pin):
            return False

        matches_core = (
            _norm_text(live_addr.get("line1")) == target_line1
            and _norm_text(live_addr.get("city")) == target_city
            and str(live_addr.get("pincode", "")).strip() == target_pin
        )
        if not matches_core:
            return False
        if target_landmark:
            return _norm_text(live_addr.get("landmark")) == target_landmark
        return True

    if action == TmsActionType.PAYMENT_MODE:
        target_mode = str(canonical_payload.get("mode", "")).strip().lower()
        if target_mode != "prepaid":
            return False
        live_mode = str(live_shipment_json.get("payment_mode", "")).strip().upper()
        return live_mode in {"PREPAID_PENDING", "PREPAID", "PAID"}

    if action == TmsActionType.OPT_OUT:
        if live_shipment_json.get("opted_out") is True:
            return True
        return _has_timeline_event(live_shipment_json, "CUSTOMER_OPTED_OUT")

    if action == TmsActionType.RTO:
        live_status = str(live_shipment_json.get("status", "")).strip().upper()
        if live_status == TmsShipmentStatus.RTO_CONFIRMED.value:
            return True
        return _has_timeline_event(live_shipment_json, "RTO_CONFIRMED")

    return False


def format_address_line(address_obj: Mapping[str, Any] | None) -> str | None:
    """Format TMS address object into a single display/snapshot string."""
    if not isinstance(address_obj, Mapping):
        return None
    line1 = str(address_obj.get("line1") or "").strip()
    city = str(address_obj.get("city") or "").strip()
    if line1 and city:
        return f"{line1}, {city}"
    return line1 or city or None


def apply_live_shipment_to_model(
    shipment: Shipment,
    live_shipment_json: Mapping[str, Any],
    *,
    synced_at: datetime | None = None,
) -> None:
    """Update Shipment.live_* columns from a live TMS shipment payload."""
    raw_status = str(live_shipment_json.get("status", "")).strip().upper()
    if raw_status in {s.value for s in TmsShipmentStatus}:
        shipment.live_status = TmsShipmentStatus(raw_status)

    raw_payment = str(live_shipment_json.get("payment_mode", "")).strip().upper()
    if raw_payment in {m.value for m in TmsPaymentMode}:
        shipment.live_payment_mode = TmsPaymentMode(raw_payment)

    address = live_shipment_json.get("address")
    if isinstance(address, Mapping):
        formatted = format_address_line(address)
        if formatted is not None:
            shipment.live_address = formatted
        landmark = address.get("landmark")
        if landmark is not None:
            shipment.live_landmark = str(landmark)
        pincode = address.get("pincode")
        if pincode is not None:
            shipment.live_pincode = str(pincode)

    next_attempt = live_shipment_json.get("next_attempt")
    if isinstance(next_attempt, Mapping):
        raw_date = next_attempt.get("date")
        raw_slot = next_attempt.get("slot")
        if raw_date:
            shipment.scheduled_date = date.fromisoformat(str(raw_date).strip())
        if raw_slot and str(raw_slot).strip().lower() in {s.value for s in DeliverySlot}:
            shipment.scheduled_slot = DeliverySlot(str(raw_slot).strip().lower())
    elif "next_attempt" in live_shipment_json and next_attempt is None:
        shipment.scheduled_date = None
        shipment.scheduled_slot = None

    if "opted_out" in live_shipment_json:
        shipment.is_opted_out = bool(live_shipment_json.get("opted_out"))

    shipment.live_synced_at = synced_at or datetime.now(UTC)
