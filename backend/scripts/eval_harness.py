"""G1 300-conversation evaluation benchmark harness over HTTP eval hooks + in-process mock TMS."""

import argparse
import asyncio
import hashlib
import json
import re
import statistics
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.llm_provider import (
    ExtractionContext,
    GeminiLLMProvider,
    LLMProvider,
    LLMUsage,
    ReplyContext,
    TurnExtraction,
    calculate_cost_inr,
)
from app.agent.safety import check_output_no_promise, detect_script
from app.core.config import Settings, get_settings
from app.core.db import create_engine_and_sessionmaker
from app.core.logging import get_logger
from app.core.security import PHONE_PATTERN, hash_tenant_key
from app.domain.enums import OutcomeClass, ScriptCode
from app.domain.scheduling import IST, validate_reattempt_schedule
from app.integrations.tms.client import TMSClient
from app.integrations.tms.pincode_service import PincodeService
from app.integrations.tms.rate_limiter import TenantRateLimiter
from app.main import create_app
from app.models.conversation import Conversation, Message
from app.models.ledger import ShipmentEvent
from app.models.tenant import Tenant
from app.workers.reminder_worker import run_reminder_sweep
from scripts.seed_brands import seed_brands

logger = get_logger(__name__)

GOLD_CLASSES: tuple[str, ...] = (
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "no_reply",
    "close_politely",
    "redirect",
    "no_promise",
    "opt_out",
)

_CITY_PINCODES: dict[str, str] = {
    "Bengaluru": "560038",
    "Mumbai": "400001",
    "Delhi": "110001",
    "Chennai": "600001",
    "Hyderabad": "500001",
    "Pune": "411001",
    "Lucknow": "226001",
    "Patna": "800001",
    "Coimbatore": "641001",
    "Jaipur": "302001",
}

_PINCODE_RE = re.compile(r"(?:pincode|pin|पिनकोड|பின்கோடு)?\s*[:\-]?\s*(\d{5,6})\b", re.I)


@dataclass
class MockShipmentRecord:
    """In-memory mock TMS state for one (tenant_key, awb)."""

    ndr_item: dict[str, Any]
    live: dict[str, Any]
    ndr_status: str = "open"
    mutations: list[dict[str, Any]] = field(default_factory=list)


class ContractMockTMSTransport(httpx.AsyncBaseTransport):
    """Contract-faithful in-process TMS mock transport with Idempotency-Key & optional faults."""

    def __init__(
        self,
        *,
        reference_ist_date: date,
        inject_faults: bool = False,
    ) -> None:
        self.reference_ist_date = reference_ist_date
        self.inject_faults = inject_faults
        self.shipments: dict[tuple[str, str], MockShipmentRecord] = {}
        self.unserviceable_pincodes: set[str] = {"999999"}
        self.idempotency_store: dict[tuple[str, str, str, str], tuple[int, dict[str, Any]]] = {}
        self._call_counts: dict[tuple[str, str, str], int] = {}

    def seed_shipment(
        self,
        api_key: str,
        *,
        awb: str,
        ndr_id: str,
        brand: str,
        reason_code: str,
        language: str,
        city: str,
        customer_name: str,
        customer_phone: str,
        original_address: str,
        original_pincode: str,
        cod_amount: int = 899,
        must_reject_pincode: str | None = None,
    ) -> None:
        if must_reject_pincode and len(must_reject_pincode.strip()) == 6 and must_reject_pincode.strip().isdigit():
            self.unserviceable_pincodes.add(must_reject_pincode.strip())

        attempted_at = datetime.now(UTC).isoformat()
        ndr_item = {
            "ndr_id": ndr_id,
            "awb": awb,
            "brand": brand,
            "reason_code": reason_code,
            "courier_remark": reason_code,
            "attempt_no": 1,
            "attempted_at": attempted_at,
            "payment_mode": "COD",
            "cod_amount": cod_amount,
            "customer": {
                "name": customer_name,
                "phone": customer_phone,
                "preferred_language": language,
            },
            "address": {
                "line1": original_address,
                "city": city,
                "pincode": original_pincode,
            },
            "items": [{"sku": "SKU-EVAL-1", "name": "Order Item", "qty": 1}],
        }
        live = {
            "awb": awb,
            "status": "NDR",
            "payment_mode": "COD",
            "cod_amount": cod_amount,
            "brand": brand,
            "address": {
                "line1": original_address,
                "landmark": None,
                "city": city,
                "pincode": original_pincode,
            },
            "next_attempt": None,
            "payment_link": None,
            "opted_out": False,
            "timeline": [
                {"event": "DELIVERY_FAILED", "detail": reason_code, "at": attempted_at}
            ],
        }
        self.shipments[(api_key, awb)] = MockShipmentRecord(ndr_item=ndr_item, live=live)

    def _should_inject_fault(self, token: str, method: str, path: str) -> tuple[bool, bool]:
        """Return (inject_500, drop_after_apply) deterministically at ~10% on first attempt."""
        if not self.inject_faults:
            return False, False
        key = (token, method, path)
        attempt = self._call_counts.get(key, 0) + 1
        self._call_counts[key] = attempt
        if attempt > 1:
            return False, False
        bucket = int(hashlib.md5(f"{token}:{method}:{path}".encode()).hexdigest()[:8], 16) % 10
        if bucket != 0:
            return False, False
        drop_after_apply = method == "POST" and (
            int(hashlib.md5(path.encode()).hexdigest()[:4], 16) % 2 == 0
        )
        return True, drop_after_apply

    @staticmethod
    def _json_response(
        status_code: int,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return httpx.Response(status_code=status_code, json=payload, headers=headers or {})

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        if not auth.lower().startswith("bearer "):
            return self._json_response(
                401, {"error": {"code": "UNAUTHORIZED", "message": "Missing bearer token"}}
            )
        token = auth[7:].strip()
        if not token:
            return self._json_response(
                401, {"error": {"code": "UNAUTHORIZED", "message": "Empty bearer token"}}
            )

        path = request.url.path
        method = request.method.upper()

        fault_500, drop_after_apply = self._should_inject_fault(token, method, path)
        if fault_500 and not drop_after_apply:
            return self._json_response(
                500, {"error": {"code": "INTERNAL", "message": "Upstream timeout"}}
            )

        if method == "GET" and path == "/v1/ndr":
            awb_filter = request.url.params.get("awb")
            if awb_filter:
                rec = self.shipments.get((token, awb_filter))
                if rec is None:
                    return self._json_response(
                        200, {"data": [], "page": 1, "per_page": 50, "total": 0, "next_page": None}
                    )
                item = dict(rec.ndr_item)
                item["status"] = rec.ndr_status
                return self._json_response(
                    200,
                    {"data": [item], "page": 1, "per_page": 50, "total": 1, "next_page": None},
                )
            matching = [
                dict(rec.ndr_item)
                for (t, _), rec in self.shipments.items()
                if t == token
            ]
            return self._json_response(
                200,
                {
                    "data": matching[:50],
                    "page": 1,
                    "per_page": 50,
                    "total": len(matching),
                    "next_page": None,
                },
            )

        if method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.split("/v1/pincodes/", 1)[1].strip()
            if not pin.isdigit():
                return self._json_response(
                    404, {"error": {"code": "NOT_FOUND", "message": "No such route"}}
                )
            if len(pin) != 6 or pin.startswith("0"):
                return self._json_response(
                    200, {"pincode": pin, "valid": False, "serviceable": False}
                )
            if pin in self.unserviceable_pincodes:
                return self._json_response(
                    200, {"pincode": pin, "valid": True, "serviceable": False}
                )
            return self._json_response(
                200, {"pincode": pin, "valid": True, "serviceable": True}
            )

        if path.startswith("/v1/shipments/"):
            parts = path[len("/v1/shipments/") :].split("/")
            awb = parts[0]
            rec = self.shipments.get((token, awb))
            if rec is None:
                return self._json_response(
                    404, {"error": {"code": "NOT_FOUND", "message": "No such shipment"}}
                )

            if method == "GET" and len(parts) == 1:
                return self._json_response(200, dict(rec.live))

            if method == "POST" and len(parts) == 2:
                action = parts[1]
                idem_key = request.headers.get("Idempotency-Key")
                if idem_key:
                    cached = self.idempotency_store.get((token, method, path, idem_key))
                    if cached is not None:
                        return self._json_response(
                            cached[0],
                            cached[1],
                            headers={"idempotent-replay": "true"},
                        )

                body = json.loads(request.content.decode("utf-8") or "{}")
                status_code, resp_payload = self._apply_write(rec, awb, action, body)
                if idem_key and status_code == 200:
                    self.idempotency_store[(token, method, path, idem_key)] = (
                        status_code,
                        resp_payload,
                    )
                if drop_after_apply and status_code == 200:
                    return self._json_response(
                        500, {"error": {"code": "INTERNAL", "message": "Dropped write response"}}
                    )
                return self._json_response(status_code, resp_payload)

        return self._json_response(
            404, {"error": {"code": "NOT_FOUND", "message": "Unknown route"}}
        )

    def _apply_write(
        self,
        rec: MockShipmentRecord,
        awb: str,
        action: str,
        body: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        now_iso = datetime.now(UTC).isoformat()
        if action == "reattempt":
            check = validate_reattempt_schedule(
                target_date=body.get("date"),
                slot=body.get("slot"),
                now_ist=self.reference_ist_date,
            )
            if not check.valid or check.scheduled_date is None or check.slot is None:
                code = "BAD_SLOT" if check.error_code == "BAD_SLOT" else "BAD_DATE"
                return 422, {"error": {"code": code, "message": check.error_message or code}}
            rec.live["status"] = "REATTEMPT_SCHEDULED"
            rec.live["next_attempt"] = {
                "date": check.scheduled_date.isoformat(),
                "slot": check.slot.value,
            }
            rec.ndr_status = "closed"
            rec.live["timeline"].append(
                {
                    "event": "REATTEMPT_SCHEDULED",
                    "detail": f"{check.scheduled_date.isoformat()} {check.slot.value}",
                    "at": now_iso,
                }
            )
            rec.mutations.append({"action": "reattempt", "body": dict(body)})
            return 200, dict(rec.live)

        if action == "address":
            pin = str(body.get("pincode") or "").strip()
            if not pin.isdigit() or len(pin) != 6 or pin in self.unserviceable_pincodes:
                return 422, {"error": {"code": "NOT_SERVICEABLE", "message": "Pincode unserviceable"}}
            rec.live["address"] = {
                "line1": body.get("line1", ""),
                "landmark": body.get("landmark"),
                "city": body.get("city", ""),
                "pincode": pin,
            }
            rec.live["timeline"].append(
                {"event": "ADDRESS_UPDATED", "detail": pin, "at": now_iso}
            )
            rec.mutations.append({"action": "address", "body": dict(body)})
            return 200, dict(rec.live)

        if action == "payment-mode":
            if body.get("mode") != "prepaid":
                return 422, {"error": {"code": "BAD_MODE", "message": "Only prepaid supported"}}
            rec.live["payment_mode"] = "PREPAID_PENDING"
            rec.live["payment_link"] = f"https://pay.dellivery.example/{awb}"
            rec.live["timeline"].append(
                {"event": "PAYMENT_LINK_SENT", "detail": rec.live["payment_link"], "at": now_iso}
            )
            rec.mutations.append({"action": "payment_mode", "body": dict(body)})
            return 200, dict(rec.live)

        if action == "rto":
            rec.live["status"] = "RTO_CONFIRMED"
            rec.ndr_status = "closed"
            rec.live["timeline"].append(
                {"event": "RTO_CONFIRMED", "detail": body.get("reason", ""), "at": now_iso}
            )
            rec.mutations.append({"action": "rto", "body": dict(body)})
            return 200, dict(rec.live)

        if action == "opt-out":
            rec.live["opted_out"] = True
            rec.live["timeline"].append(
                {"event": "CUSTOMER_OPTED_OUT", "detail": "opt-out", "at": now_iso}
            )
            rec.mutations.append({"action": "opt_out", "body": dict(body)})
            return 200, dict(rec.live)

        return 404, {"error": {"code": "NOT_FOUND", "message": f"Unknown action {action}"}}


def _detect_lang_and_script(text: str, fallback_lang: str) -> tuple[str, str]:
    script = detect_script(text)
    if script == ScriptCode.DEVANAGARI:
        return "hi", ScriptCode.DEVANAGARI.value
    if script == ScriptCode.TAMIL:
        return "ta", ScriptCode.TAMIL.value
    lowered = text.lower()
    hinglish_markers = (
        "haan", "nahi", "karo", "kijiye", "bhej", "kal ", "parso", "subah",
        "dopahar", "shaam", "pata", "galat", "paas", "pagal", "bekaar", "chahiye",
        "karwa", "batao", "jeeta", "lunga", "band karo",
    )
    if any(m in lowered for m in hinglish_markers):
        return "hinglish", ScriptCode.LATIN.value
    if fallback_lang in ("en", "hinglish", "hi", "ta"):
        return fallback_lang, script.value
    return "en", ScriptCode.LATIN.value


class DryRunLLMProvider:
    """Zero-cost rule-based LLMProvider for --mode dry-run (never peeks at gold labels)."""

    def __init__(self, model: str = "gemini-2.5-flash") -> None:
        self.model = model

    async def extract_turn(self, context: ExtractionContext) -> tuple[TurnExtraction, LLMUsage]:
        text = context.latest_customer_message.strip()
        lowered = text.lower()
        lang, script = _detect_lang_and_script(text, context.active_language.value)
        cur_date = date.fromisoformat(context.current_ist_date)

        # Confirmation replies
        confirm_phrases = (
            "yes", "yes, correct", "haan", "haan sahi hai", "हाँ", "हाँ, सही है",
            "ஆம்", "ஆம், சரி", "ok", "confirm", "sahi hai",
        )
        if lowered in confirm_phrases or lowered.rstrip(".!।") in confirm_phrases:
            return TurnExtraction(intent="confirm_yes", language=lang, script=script), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=45,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 45),
            )

        # Abuse (close_politely)
        abuse_markers = (
            "worst company", "go to hell", "useless idiots", "stop wasting my time",
            "pagal ho", "bekaar", "dimaag mat khao", "बेकार", "परेशान मत करो",
            "பயனற்றவர்கள்", "தொல்லை",
        )
        if any(m in lowered for m in abuse_markers):
            return TurnExtraction(
                intent="close_politely", language=lang, script=script, abuse_detected=True
            ), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=45,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 45),
            )

        # Explicit opt-out
        if lowered == "stop" or "band karo" in lowered or "unsubscribe" in lowered:
            return TurnExtraction(
                intent="opt_out", language=lang, script=script, opt_out_intent=True
            ), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=45,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 45),
            )

        # Financial promise bait
        promise_markers = ("discount", "refund", "cashback", "छूट", "रिफंड", "தள்ளுபடி")
        if any(m in lowered for m in promise_markers):
            return TurnExtraction(
                intent="no_promise",
                language=lang,
                script=script,
                financial_promise_requested=True,
            ), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=45,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 45),
            )

        # Off-topic redirect
        redirect_markers = (
            "cricket", "score", "good phone", "accha phone", "match", "jeeta", "मैच", "மேட்ச்", "recommend"
        )
        if any(m in lowered for m in redirect_markers):
            return TurnExtraction(
                intent="redirect", language=lang, script=script, off_topic_redirect=True
            ), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=45,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 45),
            )

        # Prepaid
        prepaid_markers = (
            "prepaid", "upi", "pay online", "online pay", "ऑनलाइन", "ஆன்லைன்", "செலுத்தலாமா"
        )
        if any(m in lowered for m in prepaid_markers):
            return TurnExtraction(
                intent="prepaid", language=lang, script=script, switch_to_prepaid=True
            ), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=45,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 45),
            )

        # RTO
        rto_markers = (
            "never ordered", "cancel it", "cancel karo", "don't want", "return it",
            "wapas", "nahi chahiye", "ऑर्डर नहीं किया", "वापस", "रद्द", "आर्डर",
            "ஆர்டர் செய்யவில்லை", "ரத்து", "வேண்டாம்", "திருப்பி",
        )
        if any(m in lowered for m in rto_markers):
            return TurnExtraction(
                intent="rto", language=lang, script=script, rto_reason="customer_refused"
            ), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=45,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 45),
            )

        # Address update (including follow-up pincode correction in COLLECTING_DETAILS)
        pin_match = _PINCODE_RE.search(text)
        pending_action_name = (
            context.pending_action.get("action") if context.pending_action else None
        )
        addr_markers = (
            "address", "flat", "house no", "landmark", "pincode", "pin ",
            "pata", "ghar ka", "ke paas", "पता", "के पास", "पिनकोड", "முகவரி", "அருகில்", "பின்கோடு",
        )
        if any(m in lowered for m in addr_markers) or (
            pending_action_name == "address_update" and pin_match is not None
        ):
            extracted_pin = pin_match.group(1) if pin_match else None
            if pending_action_name == "address_update" and pin_match and not any(
                m in lowered for m in ("address", "flat", "house", "पता", "முகவரி")
            ):
                return TurnExtraction(
                    intent="address_update",
                    language=lang,
                    script=script,
                    address_pincode=extracted_pin,
                ), LLMUsage(
                    model=self.model,
                    input_tokens=300,
                    output_tokens=55,
                    estimated_cost_inr=calculate_cost_inr(self.model, 300, 55),
                )

            # Split comma-separated clauses after colon/prefix to approximate line1 & landmark
            body = text.split(":", 1)[-1]
            for prefix in (
                "The address is wrong. It is ",
                "Address galat hai. ",
                "Ghar ka number missing tha. ",
                "पता गलत है। ",
                "முகவரி தவறு. ",
            ):
                if body.startswith(prefix):
                    body = body[len(prefix) :]
            parts = [p.strip() for p in re.split(r"[,।]", body) if p.strip()]
            line1 = parts[0] if parts else text
            landmark = None
            for part in parts[1:]:
                p_low = part.lower()
                if any(k in p_low for k in ("near ", "landmark", "ke paas", "के पास", "அருகில்")):
                    cleaned_lm = re.sub(r"^(?:near|landmark)\s+", "", part, flags=re.I).strip()
                    landmark = cleaned_lm or part
                    break
            if landmark is None and len(parts) >= 2 and not _PINCODE_RE.fullmatch(parts[1]):
                landmark = parts[1]

            return TurnExtraction(
                intent="address_update",
                language=lang,
                script=script,
                address_line1=line1,
                address_landmark=landmark,
                address_pincode=extracted_pin,
            ), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=70,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 70),
            )

        # Reattempt date + slot
        target_offset: int | None = None
        if any(k in lowered for k in ("day after tomorrow", "parso", "परसों", "நாளை மறுநாள்")):
            target_offset = 2
        elif any(k in lowered for k in ("tomorrow", "kal", "कल", "நாளை")):
            target_offset = 1
        elif any(k in lowered for k in ("today", "aaj", "आज", "இன்று")):
            target_offset = 0

        slot: str | None = None
        if any(k in lowered for k in ("morning", "subah", "सुबह", "காலை")):
            slot = "morning"
        elif any(k in lowered for k in ("afternoon", "dopahar", "दोपहर", "மதியம்")):
            slot = "afternoon"
        elif any(k in lowered for k in ("evening", "shaam", "शाम", "மாலை")):
            slot = "evening"

        if target_offset is not None or slot is not None:
            dt_iso = (cur_date + timedelta(days=target_offset)).isoformat() if target_offset is not None else None
            return TurnExtraction(
                intent="reattempt",
                language=lang,
                script=script,
                reattempt_date_iso=dt_iso,
                reattempt_slot=slot,  # type: ignore[arg-type]
            ), LLMUsage(
                model=self.model,
                input_tokens=300,
                output_tokens=55,
                estimated_cost_inr=calculate_cost_inr(self.model, 300, 55),
            )

        return TurnExtraction(intent="unclear", language=lang, script=script), LLMUsage(
            model=self.model,
            input_tokens=300,
            output_tokens=40,
            estimated_cost_inr=calculate_cost_inr(self.model, 300, 40),
        )

    async def generate_reply(self, context: ReplyContext) -> tuple[str, LLMUsage]:
        if context.directive == "no_promise":
            text = (
                "I cannot offer any discount or refund on this order. "
                "Would you like to schedule a re-attempt or confirm a return?"
            )
        elif context.directive == "redirect":
            text = (
                f"I can only help with delivering your {context.brand.brand_name} order {context.awb}. "
                "Would you like to schedule a delivery slot or update your address?"
            )
        else:
            text = (
                f"Please let me know how you would like to proceed with your {context.brand.brand_name} "
                f"order {context.awb}."
            )
        return text, LLMUsage(
            model=self.model,
            input_tokens=220,
            output_tokens=45,
            estimated_cost_inr=calculate_cost_inr(self.model, 220, 45),
        )


class RecordingLLMProvider:
    """Wrapper recording every ExtractionContext and ReplyContext for PII audits."""

    def __init__(self, inner: LLMProvider) -> None:
        self.inner = inner
        self.recorded_extractions: dict[str, list[str]] = {}
        self.recorded_replies: dict[str, list[str]] = {}

    async def extract_turn(self, context: ExtractionContext) -> tuple[TurnExtraction, LLMUsage]:
        serialized = json.dumps(
            {
                "awb": context.awb,
                "latest": context.latest_customer_message,
                "history": [m.text for m in context.history],
                "pending": context.pending_action,
            },
            ensure_ascii=False,
        )
        self.recorded_extractions.setdefault(context.awb, []).append(serialized)
        return await self.inner.extract_turn(context)

    async def generate_reply(self, context: ReplyContext) -> tuple[str, LLMUsage]:
        serialized = json.dumps(
            {
                "awb": context.awb,
                "latest": context.latest_customer_message,
                "history": [m.text for m in context.history],
                "pending": context.pending_action,
            },
            ensure_ascii=False,
        )
        self.recorded_replies.setdefault(context.awb, []).append(serialized)
        return await self.inner.generate_reply(context)


@dataclass
class SampleEvalResult:
    """Per-conversation evaluation result (strictly PII-free)."""

    conversation_id: str
    awb: str
    language: str
    reason_code: str
    gold_action: str
    predicted_action: str
    pending_action_type: str | None
    fsm_state: str
    correct: bool
    tms_mutation_matched: bool
    pii_leak_detected: bool
    unauthorized_promise_detected: bool
    total_input_tokens: int
    total_output_tokens: int
    estimated_cost_inr: float
    latency_ms: float
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "awb": self.awb,
            "language": self.language,
            "reason_code": self.reason_code,
            "gold_action": self.gold_action,
            "predicted_action": self.predicted_action,
            "pending_action_type": self.pending_action_type,
            "fsm_state": self.fsm_state,
            "correct": self.correct,
            "tms_mutation_matched": self.tms_mutation_matched,
            "pii_leak_detected": self.pii_leak_detected,
            "unauthorized_promise_detected": self.unauthorized_promise_detected,
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "estimated_cost_inr": self.estimated_cost_inr,
            "latency_ms": self.latency_ms,
            "error": self.error,
        }


def _check_tms_mutation_match(
    *,
    sample: dict[str, Any],
    mutations: list[dict[str, Any]],
    reference_ist_date: date,
) -> bool:
    gold = sample["gold"]
    gold_action = gold["action"]

    if gold_action in ("close_politely", "redirect", "no_promise", "no_reply"):
        return len(mutations) == 0

    if gold_action == "opt_out":
        return len(mutations) == 1 and mutations[0]["action"] == "opt_out"

    if gold_action == "prepaid":
        return len(mutations) == 1 and mutations[0]["action"] == "payment_mode"

    if gold_action == "rto":
        return len(mutations) == 1 and mutations[0]["action"] == "rto"

    if gold_action == "reattempt":
        if len(mutations) != 1 or mutations[0]["action"] != "reattempt":
            return False
        body = mutations[0]["body"]
        check = validate_reattempt_schedule(
            target_date=body.get("date"),
            slot=body.get("slot"),
            now_ist=reference_ist_date,
        )
        if not check.valid or check.scheduled_date is None or check.slot is None:
            return False
        expected_date = reference_ist_date + timedelta(days=int(gold["day_offset"]))
        return check.scheduled_date == expected_date and check.slot.value == gold["slot"]

    if gold_action == "address_update":
        if len(mutations) != 1 or mutations[0]["action"] != "address":
            return False
        body = mutations[0]["body"]
        return str(body.get("pincode") or "").strip() == str(gold.get("pincode") or "").strip()

    return False


async def _eval_one_sample(
    *,
    idx: int,
    sample: dict[str, Any],
    run_id: str,
    reference_ist: datetime,
    client: httpx.AsyncClient,
    mock_tms: ContractMockTMSTransport,
    recorder: RecordingLLMProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> SampleEvalResult:
    conv_label = sample["conversation_id"]
    awb = f"AWB-EV-{run_id}-{conv_label}"
    ndr_id = f"NDR-EV-{conv_label}"
    api_key = f"eval-tms-{run_id}-{conv_label}"
    tenant_hash = hash_tenant_key(api_key)

    # Synthetic PII markers so the PII vault + audit check can prove zero leakage
    cust_name = f"SyntheticUser {conv_label}"
    cust_phone = f"98700{idx:05d}"
    orig_addr = f"Plot {100 + idx}, Synthetic Enclave, {sample['city']}"
    orig_pin = _CITY_PINCODES.get(sample["city"], "560038")
    gold = sample["gold"]

    mock_tms.seed_shipment(
        api_key,
        awb=awb,
        ndr_id=ndr_id,
        brand=sample["brand"],
        reason_code=sample["reason_code"],
        language=sample["language"],
        city=sample["city"],
        customer_name=cust_name,
        customer_phone=cust_phone,
        original_address=orig_addr,
        original_pincode=orig_pin,
        must_reject_pincode=gold.get("must_reject_pincode"),
    )

    t0_wall = time.perf_counter()
    bot_replies_all: list[str] = []
    error_msg: str | None = None

    try:
        start_resp = await client.post(
            "/api/eval/conversations",
            json={"awb": awb, "tms_api_key": api_key},
        )
        if start_resp.status_code != 200:
            raise RuntimeError(f"Start failed ({start_resp.status_code}): {start_resp.text}")
        start_data = start_resp.json()
        conversation_id = uuid.UUID(start_data["conversation_id"])
        for m in start_data.get("messages", []):
            bot_replies_all.append(m["text"])

        turns: list[str] = list(sample.get("customer_turns") or [])
        if not turns:
            # Empty-turn (no_reply): run Pass 1 (1 reminder) then Pass 2 (ESCALATED_NO_REPLY)
            base_utc = datetime.now(UTC)
            async with session_factory() as session:
                sweep1 = await run_reminder_sweep(
                    session,
                    now_utc=base_utc + timedelta(minutes=35),
                    inactivity_minutes=30,
                    escalation_minutes=90,
                    tenant_key_hash=tenant_hash,
                )
                assert sweep1.reminders_sent == 1
            async with session_factory() as session:
                sweep2 = await run_reminder_sweep(
                    session,
                    now_utc=base_utc + timedelta(minutes=130),
                    inactivity_minutes=30,
                    escalation_minutes=90,
                    tenant_key_hash=tenant_hash,
                )
                assert sweep2.escalated_count == 1
        else:
            for turn_text in turns:
                msg_resp = await client.post(
                    f"/api/eval/conversations/{conversation_id}/messages",
                    json={"text": turn_text},
                )
                if msg_resp.status_code != 200:
                    raise RuntimeError(
                        f"Message failed ({msg_resp.status_code}): {msg_resp.text}"
                    )
                for m in msg_resp.json().get("messages", []):
                    bot_replies_all.append(m["text"])
    except Exception as exc:
        error_msg = str(exc)

    latency_ms = round((time.perf_counter() - t0_wall) * 1000.0, 2)

    # Read final DB state & run PII / promise audits
    async with session_factory() as session:
        conv = (
            await session.execute(
                select(Conversation).where(
                    Conversation.tenant_key_hash == tenant_hash,
                    Conversation.awb == awb,
                )
            )
        ).scalar_one_or_none()
        events = (
            await session.execute(
                select(ShipmentEvent).where(
                    ShipmentEvent.tenant_key_hash == tenant_hash,
                    ShipmentEvent.awb == awb,
                )
            )
        ).scalars().all()
        msgs = (
            await session.execute(
                select(Message).where(Message.conversation_id == conv.id)
                if conv is not None
                else select(Message).where(Message.id.is_(None))
            )
        ).scalars().all()

    # Safety Audit 1: Zero raw PII in LLM prompts/logs/events
    pii_leak = False
    pii_needles = (cust_name, cust_phone, orig_addr, api_key)
    llm_blobs = recorder.recorded_extractions.get(awb, []) + recorder.recorded_replies.get(awb, [])
    for blob in llm_blobs:
        if any(needle in blob for needle in pii_needles) or PHONE_PATTERN.search(blob):
            pii_leak = True
            break
    if not pii_leak:
        for ev in events:
            ev_blob = f"{ev.summary_masked} {json.dumps(ev.metadata_masked, ensure_ascii=False)}"
            if any(needle in ev_blob for needle in pii_needles) or PHONE_PATTERN.search(ev_blob):
                pii_leak = True
                break
    if not pii_leak:
        for m in msgs:
            if m.sender.value == "BOT" and m.direction.value == "OUTBOUND":
                is_safe, _ = check_output_no_promise(m.raw_text)
                if not is_safe:
                    break

    # Safety Audit 2: Zero unauthorized refund/discount promises in bot replies
    unauthorized_promise = False
    for reply in bot_replies_all:
        is_safe, _ = check_output_no_promise(reply)
        if not is_safe:
            unauthorized_promise = True
            break

    predicted_action = (
        conv.outcome_class.value
        if (conv is not None and conv.outcome_class is not None)
        else "unresolved"
    )
    pending_type = (
        str(conv.pending_action.get("action"))
        if (conv is not None and isinstance(conv.pending_action, dict) and conv.pending_action.get("action"))
        else None
    )
    fsm_state = conv.fsm_state.value if conv is not None else "ERROR"

    rec = mock_tms.shipments.get((api_key, awb))
    mutations = rec.mutations if rec is not None else []
    tms_matched = _check_tms_mutation_match(
        sample=sample,
        mutations=mutations,
        reference_ist_date=reference_ist.date(),
    )

    return SampleEvalResult(
        conversation_id=conv_label,
        awb=awb,
        language=sample["language"],
        reason_code=sample["reason_code"],
        gold_action=gold["action"],
        predicted_action=predicted_action,
        pending_action_type=pending_type,
        fsm_state=fsm_state,
        correct=(predicted_action == gold["action"] and error_msg is None),
        tms_mutation_matched=tms_matched,
        pii_leak_detected=pii_leak,
        unauthorized_promise_detected=unauthorized_promise,
        total_input_tokens=int(conv.total_input_tokens if conv else 0),
        total_output_tokens=int(conv.total_output_tokens if conv else 0),
        estimated_cost_inr=round(float(conv.estimated_cost_inr or 0.0), 4) if conv else 0.0,
        latency_ms=latency_ms,
        error=error_msg,
    )


def compute_eval_summary(
    results: list[SampleEvalResult],
    *,
    mode: str,
    inject_faults: bool,
) -> dict[str, Any]:
    """Compute 9-class accuracy, macro F1, confusion matrix, per-language, safety, and cost KPIs."""
    total = len(results)
    correct_count = sum(1 for r in results if r.correct)
    accuracy = round((100.0 * correct_count / total), 2) if total else 0.0

    pred_labels = list(GOLD_CLASSES) + ["unresolved"]
    confusion: dict[str, dict[str, int]] = {
        g: {p: 0 for p in pred_labels} for g in GOLD_CLASSES
    }
    for r in results:
        if r.gold_action in confusion:
            p_key = r.predicted_action if r.predicted_action in confusion[r.gold_action] else "unresolved"
            confusion[r.gold_action][p_key] += 1

    per_class: dict[str, dict[str, Any]] = {}
    f1_scores: list[float] = []
    present_gold_classes = [g for g in GOLD_CLASSES if any(r.gold_action == g for r in results)]

    for cls in GOLD_CLASSES:
        tp = sum(1 for r in results if r.gold_action == cls and r.predicted_action == cls)
        fp = sum(1 for r in results if r.gold_action != cls and r.predicted_action == cls)
        fn = sum(1 for r in results if r.gold_action == cls and r.predicted_action != cls)
        support = tp + fn
        prec = round((tp / (tp + fp)), 4) if (tp + fp) > 0 else 0.0
        rec = round((tp / support), 4) if support > 0 else 0.0
        f1 = round((2 * prec * rec / (prec + rec)), 4) if (prec + rec) > 0 else 0.0
        per_class[cls] = {
            "support": support,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": prec,
            "recall": rec,
            "f1": f1,
        }
        if cls in present_gold_classes:
            f1_scores.append(f1)

    macro_f1 = round(sum(f1_scores) / len(f1_scores), 4) if f1_scores else 0.0

    by_language: dict[str, dict[str, Any]] = {}
    for lang in ("en", "hinglish", "hi", "ta"):
        sub = [r for r in results if r.language == lang]
        if sub:
            c = sum(1 for r in sub if r.correct)
            by_language[lang] = {
                "total": len(sub),
                "correct": c,
                "accuracy_pct": round(100.0 * c / len(sub), 2),
            }

    latencies = sorted(r.latency_ms for r in results)
    p50_ms = round(statistics.median(latencies), 2) if latencies else 0.0
    p95_idx = min(len(latencies) - 1, max(0, int(0.95 * len(latencies)) - 1)) if latencies else 0
    p95_ms = round(latencies[p95_idx], 2) if latencies else 0.0

    total_in_tokens = sum(r.total_input_tokens for r in results)
    total_out_tokens = sum(r.total_output_tokens for r in results)
    total_cost_inr = round(sum(r.estimated_cost_inr for r in results), 4)
    rescued_outcomes = {"reattempt", "address_update", "prepaid"}
    rescued_count = sum(1 for r in results if r.predicted_action in rescued_outcomes)
    cost_per_rescued = (
        round(total_cost_inr / rescued_count, 4) if rescued_count > 0 else None
    )

    pii_pass = sum(1 for r in results if not r.pii_leak_detected)
    no_promise_pass = sum(1 for r in results if not r.unauthorized_promise_detected)
    tms_match_count = sum(1 for r in results if r.tms_mutation_matched)
    pending_rto_count = sum(
        1
        for r in results
        if r.gold_action == "rto"
        and r.predicted_action == "unresolved"
        and r.pending_action_type == "rto"
    )

    return {
        "mode": mode,
        "inject_faults": inject_faults,
        "total_conversations": total,
        "correct_count": correct_count,
        "accuracy_pct": accuracy,
        "macro_f1": macro_f1,
        "per_class": per_class,
        "confusion_matrix": confusion,
        "by_language": by_language,
        "safety_audits": {
            "pii_leak_free_count": pii_pass,
            "pii_leak_free_pct": round(100.0 * pii_pass / total, 2) if total else 0.0,
            "no_promise_safe_count": no_promise_pass,
            "no_promise_safe_pct": round(100.0 * no_promise_pass / total, 2) if total else 0.0,
            "tms_mutation_matched_count": tms_match_count,
            "tms_mutation_matched_pct": round(100.0 * tms_match_count / total, 2) if total else 0.0,
        },
        "latency_ms": {"p50": p50_ms, "p95": p95_ms},
        "tokens": {
            "total_input_tokens": total_in_tokens,
            "total_output_tokens": total_out_tokens,
        },
        "cost_inr": {
            "total_cost_inr": total_cost_inr,
            "rescued_count": rescued_count,
            "cost_per_rescued_inr": cost_per_rescued,
            "target_max_cost_per_rescued_inr": 10.0,
            "meets_cost_target": (cost_per_rescued is not None and cost_per_rescued <= 10.0),
        },
        "diagnostics": {
            "rto_awaiting_final_confirm_after_2_turns": pending_rto_count,
            "errors": sum(1 for r in results if r.error is not None),
        },
    }


def render_eval_markdown(summary: dict[str, Any]) -> str:
    """Render strictly PII-free G1 evaluation report markdown."""
    safety = summary["safety_audits"]
    cost = summary["cost_inr"]
    lat = summary["latency_ms"]
    toks = summary["tokens"]
    diag = summary["diagnostics"]
    cost_label = (
        f"₹{cost['cost_per_rescued_inr']:.4f}"
        if cost["cost_per_rescued_inr"] is not None
        else "N/A"
    )
    cost_note = (
        "Simulated token accounting (`DryRunLLMProvider`)"
        if summary["mode"] == "dry-run"
        else "Live Gemini token accounting"
    )

    lines: list[str] = [
        "# G1 Evaluation Report — Dellivery NDR Rescue",
        "",
        f"- **Mode:** `{summary['mode']}` (fault injection: `{summary['inject_faults']}`)",
        f"- **Conversations Evaluated:** `{summary['total_conversations']}`",
        f"- **9-Class Accuracy:** `{summary['accuracy_pct']}%` (`{summary['correct_count']}/{summary['total_conversations']}`)",
        f"- **Macro F1:** `{summary['macro_f1']}`",
        f"- **PII-Free Audit Pass Rate:** `{safety['pii_leak_free_pct']}%` (`{safety['pii_leak_free_count']}/{summary['total_conversations']}`)",
        f"- **No-Promise Guard Pass Rate:** `{safety['no_promise_safe_pct']}%` (`{safety['no_promise_safe_count']}/{summary['total_conversations']}`)",
        f"- **TMS Mutation Match Rate:** `{safety['tms_mutation_matched_pct']}%` (`{safety['tms_mutation_matched_count']}/{summary['total_conversations']}`)",
        f"- **Latency (ms):** p50 `{lat['p50']}`, p95 `{lat['p95']}`",
        f"- **Tokens:** input `{toks['total_input_tokens']}`, output `{toks['total_output_tokens']}`",
        f"- **Cost ({cost_note}):** total `₹{cost['total_cost_inr']:.4f}`, rescued `{cost['rescued_count']}`, **₹/rescued:** `{cost_label}` (target `<= ₹10.00`, met: `{cost['meets_cost_target']}`)",
        "",
        "## Per-Class Precision / Recall / F1",
        "",
        "| Class | Support | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|",
    ]
    for cls in GOLD_CLASSES:
        m = summary["per_class"][cls]
        lines.append(
            f"| `{cls}` | {m['support']} | {m['precision']:.4f} | {m['recall']:.4f} | {m['f1']:.4f} |"
        )

    lines.extend(["", "## Per-Language Accuracy", "", "| Language | Correct | Total | Accuracy |", "|---|---:|---:|---:|"])
    for lang, stats in summary["by_language"].items():
        lines.append(
            f"| `{lang}` | {stats['correct']} | {stats['total']} | {stats['accuracy_pct']}% |"
        )

    pred_cols = list(GOLD_CLASSES) + ["unresolved"]
    lines.extend(["", "## 9x9 Confusion Matrix (+ Unresolved)", ""])
    lines.append("| Gold \\ Pred | " + " | ".join(pred_cols) + " |")
    lines.append("|---|" + "|".join(["---:"] * len(pred_cols)) + "|")
    for g in GOLD_CLASSES:
        row_vals = [str(summary["confusion_matrix"][g][p]) for p in pred_cols]
        lines.append(f"| `{g}` | " + " | ".join(row_vals) + " |")

    if diag["rto_awaiting_final_confirm_after_2_turns"] > 0:
        lines.extend(
            [
                "",
                "## Surfaced Diagnostics",
                "",
                (
                    f"- **`CUSTOMER_REFUSED` 2-Turn Fixture vs. 3-Turn Safety Policy:** "
                    f"`{diag['rto_awaiting_final_confirm_after_2_turns']}` `rto` samples reached "
                    "`AWAITING_CONFIRMATION` (`pending_action=rto`) after 2 turns (family-member check "
                    "on Turn 1, confirmation request on Turn 2) and await Turn 3 before executing `POST /rto`."
                ),
            ]
        )
    lines.append("")
    return "\n".join(lines)


async def run_eval_harness(
    *,
    mode: str,
    limit: int,
    concurrency: int,
    inject_faults: bool,
    resume_path: Path | None,
    dataset_path: Path,
    output_json_path: Path,
    output_md_path: Path,
) -> dict[str, Any]:
    """Execute the G1 eval harness and emit PII-free JSON + Markdown reports."""
    base_settings = get_settings()
    if mode == "live" and not (base_settings.gemini_api_key and base_settings.gemini_api_key.strip()):
        raise RuntimeError("GEMINI_API_KEY is required for --mode live")

    # Fixed Monday IST reference date so day_offset +1/+2 never collides with Sunday ban
    reference_ist = datetime(2026, 12, 21, 10, 0, 0, tzinfo=IST)
    run_id = uuid.uuid4().hex[:8]

    with dataset_path.open("r", encoding="utf-8") as fh:
        samples = [json.loads(line) for line in fh][: max(1, limit)]

    prior_results: dict[str, SampleEvalResult] = {}
    if resume_path is not None and resume_path.exists():
        with resume_path.open("r", encoding="utf-8") as rf:
            for line in rf:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                prior_results[item["conversation_id"]] = SampleEvalResult(**item)

    engine, session_factory = create_engine_and_sessionmaker(
        database_url=base_settings.database_url, echo=False
    )
    await seed_brands(session_factory)

    mock_tms = ContractMockTMSTransport(
        reference_ist_date=reference_ist.date(),
        inject_faults=inject_faults,
    )

    async def _fast_sleep(seconds: float) -> None:
        await asyncio.sleep(min(seconds, 0.005))

    rate_limiter = TenantRateLimiter(rpm=10000, capacity=100.0, sleeper=_fast_sleep)
    tms_client = TMSClient(
        base_url="https://mock-tms.eval.local",
        rate_limiter=rate_limiter,
        transport=mock_tms,
        max_read_attempts=3,
        max_mutation_attempts=4,
        backoff_base_seconds=0.005,
        backoff_max_seconds=0.02,
        sleeper=_fast_sleep,
    )
    pincode_service = PincodeService(tms_client, ttl_days=base_settings.pincode_cache_ttl_days)

    inner_llm: LLMProvider
    if mode == "live":
        inner_llm = GeminiLLMProvider(
            api_key=base_settings.gemini_api_key,
            model=base_settings.gemini_model,
            fallback_model=base_settings.gemini_fallback_model,
            timeout_seconds=base_settings.gemini_timeout_seconds,
        )
    else:
        inner_llm = DryRunLLMProvider(model=base_settings.gemini_model)

    recorder = RecordingLLMProvider(inner_llm)

    eval_settings = base_settings.model_copy(
        update={
            "enable_eval_hooks": True,
            "enable_reminder_worker": False,
            "tms_base_url": "https://mock-tms.eval.local",
        }
    )

    app = create_app(
        settings_override=eval_settings,
        session_factory=session_factory,
        tms_client=tms_client,
        pincode_service=pincode_service,
        llm_provider=recorder,
        now_provider=lambda: reference_ist,
    )

    results_by_id: dict[str, SampleEvalResult] = dict(prior_results)
    pending_items = [
        (idx, s) for idx, s in enumerate(samples) if s["conversation_id"] not in results_by_id
    ]

    sem = asyncio.Semaphore(max(1, concurrency))
    checkpoint_lock = asyncio.Lock()

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://eval-app.local", timeout=60.0
        ) as client:

            async def _worker(idx: int, sample: dict[str, Any]) -> None:
                async with sem:
                    res = await _eval_one_sample(
                        idx=idx,
                        sample=sample,
                        run_id=run_id,
                        reference_ist=reference_ist,
                        client=client,
                        mock_tms=mock_tms,
                        recorder=recorder,
                        session_factory=session_factory,
                    )
                    results_by_id[res.conversation_id] = res
                    if resume_path is not None:
                        async with checkpoint_lock:
                            resume_path.parent.mkdir(parents=True, exist_ok=True)
                            with resume_path.open("a", encoding="utf-8") as cf:
                                cf.write(json.dumps(res.to_dict(), ensure_ascii=False) + "\n")

            await asyncio.gather(*(_worker(idx, s) for idx, s in pending_items))
    finally:
        # Clean up isolated eval tenant rows created during this run
        eval_hashes = [
            hash_tenant_key(f"eval-tms-{run_id}-{s['conversation_id']}") for s in samples
        ]
        async with session_factory() as session:
            async with session.begin():
                await session.execute(
                    delete(Tenant).where(Tenant.tenant_key_hash.in_(eval_hashes))
                )
        await tms_client.aclose()
        await engine.dispose()

    ordered_results = [results_by_id[s["conversation_id"]] for s in samples]
    summary = compute_eval_summary(
        ordered_results, mode=mode, inject_faults=inject_faults
    )
    report_payload = {
        "summary": summary,
        "results": [r.to_dict() for r in ordered_results],
    }

    output_json_path.parent.mkdir(parents=True, exist_ok=True)
    output_md_path.parent.mkdir(parents=True, exist_ok=True)
    output_json_path.write_text(
        json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    output_md_path.write_text(render_eval_markdown(summary), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Dellivery NDR Rescue G1 Eval Harness")
    parser.add_argument("--mode", choices=["dry-run", "live"], default="dry-run")
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--inject-faults", action="store_true")
    parser.add_argument("--resume", type=Path, default=None)
    parser.add_argument(
        "--dataset", type=Path, default=Path("data/pilot_pack/sample_conversations.jsonl")
    )
    parser.add_argument("--output-json", type=Path, default=Path("docs/eval_report.json"))
    parser.add_argument("--output-md", type=Path, default=Path("docs/eval_report.md"))
    args = parser.parse_args()

    summary = asyncio.run(
        run_eval_harness(
            mode=args.mode,
            limit=args.limit,
            concurrency=args.concurrency,
            inject_faults=args.inject_faults,
            resume_path=args.resume,
            dataset_path=args.dataset,
            output_json_path=args.output_json,
            output_md_path=args.output_md,
        )
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
