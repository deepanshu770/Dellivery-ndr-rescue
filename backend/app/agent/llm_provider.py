"""Provider-agnostic structured LLM client (Gemini + Fake) with INR cost accounting."""

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ValidationError

from app.core.config import get_settings
from app.core.logging import get_logger
from app.domain.enums import FailureReason, FsmState, LanguageCode, ScriptCode

logger = get_logger(__name__)

IntentLiteral = Literal[
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "close_politely",
    "redirect",
    "no_promise",
    "opt_out",
    "confirm_yes",
    "confirm_no",
    "unclear",
]


class LLMProviderError(RuntimeError):
    """Raised when an LLM call fails after configured retries/fallbacks."""


class TurnExtraction(BaseModel):
    """Strict structured output extracted from an inbound customer turn."""

    intent: IntentLiteral
    language: Literal["en", "hi", "hinglish", "ta"]
    script: Literal["latin", "devanagari", "tamil", "mixed"]
    abuse_detected: bool = False
    opt_out_intent: bool = False
    financial_promise_requested: bool = False
    off_topic_redirect: bool = False
    reattempt_date_iso: str | None = None
    reattempt_slot: Literal["morning", "afternoon", "evening"] | None = None
    address_line1: str | None = None
    address_landmark: str | None = None
    address_landmark_explicitly_none: bool = False
    address_pincode: str | None = None
    switch_to_prepaid: bool = False
    rto_reason: str | None = None
    modifies_pending_action: bool = False


@dataclass(frozen=True)
class LLMMessage:
    """PII-masked message entry passed to LLM context."""

    direction: str
    sender: str
    text: str


@dataclass(frozen=True)
class BrandContext:
    """Brand voice, allowed actions, language defaults, and guardrail rules."""

    brand_name: str
    tone: str
    allowed_actions: list[str]
    supported_languages: list[str]
    default_language: str
    custom_rules: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExtractionContext:
    """Strictly PII-free context passed to the structured turn extractor."""

    awb: str
    failure_reason: FailureReason
    attempt_no: int
    cod_amount: int
    original_pincode: str
    fsm_state: FsmState
    active_language: LanguageCode
    active_script: ScriptCode
    current_ist_date: str
    current_ist_weekday: str
    next_valid_dates: list[str]
    brand: BrandContext
    pending_action: dict[str, Any] | None
    history: list[LLMMessage]
    latest_customer_message: str


@dataclass(frozen=True)
class ReplyContext:
    """Strictly PII-free context passed to the reply generator."""

    awb: str
    failure_reason: FailureReason
    cod_amount: int
    fsm_state: FsmState
    target_language: LanguageCode
    target_script: ScriptCode
    brand: BrandContext
    pending_action: dict[str, Any] | None
    directive: str
    directive_details: dict[str, Any] = field(default_factory=dict)
    history: list[LLMMessage] = field(default_factory=list)
    latest_customer_message: str = ""


@dataclass(frozen=True)
class LLMUsage:
    """Token and INR cost telemetry for a single LLM operation."""

    model: str
    input_tokens: int
    output_tokens: int
    estimated_cost_inr: Decimal


def calculate_cost_inr(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    """Compute INR cost from token counts using configured USD/1M rates and FX."""
    settings = get_settings()
    if model == settings.gemini_fallback_model:
        in_rate = Decimal(str(settings.gemini_fallback_input_usd_per_1m))
        out_rate = Decimal(str(settings.gemini_fallback_output_usd_per_1m))
    else:
        in_rate = Decimal(str(settings.gemini_input_usd_per_1m))
        out_rate = Decimal(str(settings.gemini_output_usd_per_1m))

    usd = (
        Decimal(max(0, input_tokens)) * in_rate
        + Decimal(max(0, output_tokens)) * out_rate
    ) / Decimal("1000000")
    inr = usd * Decimal(str(settings.llm_usd_to_inr))
    return inr.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


class LLMProvider(Protocol):
    """Protocol implemented by GeminiLLMProvider and deterministic test doubles."""

    async def extract_turn(self, context: ExtractionContext) -> tuple[TurnExtraction, LLMUsage]:
        """Classify customer intent, language, script, and structured action fields."""
        ...

    async def generate_reply(self, context: ReplyContext) -> tuple[str, LLMUsage]:
        """Generate a concise, brand-aligned, policy-safe reply in target language/script."""
        ...


_EXTRACTION_SYSTEM_PROMPT = """You are an NDR (Non-Delivery Report) logistics extraction engine for Dellivery in India.
Extract structured customer intent, language, script, and delivery fields from the masked conversation.

Rules:
1. Intent classes:
   - reattempt: customer wants redelivery on a date/slot.
   - address_update: customer wants to update/correct address or gives street/landmark/pincode.
   - prepaid: customer wants to pay online / UPI / switch from COD to prepaid.
   - rto: customer explicitly confirms returning/cancelling the order or says neither they nor family ordered it.
   - opt_out: customer explicitly asks to stop receiving messages/calls ("stop bhejna band karo", "unsubscribe"). Angry abuse like "stop wasting my time" is close_politely, NOT opt_out.
   - close_politely: customer is abusive/profane/hostile (set abuse_detected=true too).
   - no_promise: customer demands a discount, refund, cashback, voucher, or free delivery before accepting (set financial_promise_requested=true).
   - redirect: off-topic question (product quality, warranty, cricket, unrelated advice) (set off_topic_redirect=true).
   - confirm_yes: customer confirms the pending_action without changing fields.
   - confirm_no: customer rejects/cancels the pending_action.
   - unclear: none of the above is clear yet.
2. Date resolution (Asia/Kolkata):
   - Use current_ist_date and current_ist_weekday.
   - "kal"/"कल"/"நாளை"/"tomorrow" -> +1 day; "parso"/"परसों"/"நாளை மறுநாள்"/"day after tomorrow" -> +2 days.
   - Resolve relative weekdays to YYYY-MM-DD in reattempt_date_iso.
   - Slots: "subah"/"kaalai"/"morning" -> "morning", "dopahar"/"afternoon" -> "afternoon", "shaam"/"maali"/"evening" -> "evening".
3. Mid-confirmation edits:
   - If fsm_state is AWAITING_CONFIRMATION and customer says "Yes, actually make it evening" or modifies any field, set modifies_pending_action=true and extract the updated fields.
4. Address extraction:
   - Extract address_line1, address_landmark, address_pincode (preserve 5-digit invalid pincodes verbatim as string so backend validation catches them).
   - Set address_landmark_explicitly_none=true ONLY if customer explicitly states there is no landmark.
5. Language & script:
   - language: "en" | "hi" | "hinglish" | "ta".
   - script: "latin" | "devanagari" | "tamil" | "mixed".
"""

_REPLY_SYSTEM_PROMPT = """You are a polite, concise Dellivery NDR Rescue support assistant writing on behalf of the brand.
Follow these strict rules:
1. Reply ONLY in target_language and target_script.
2. Match the brand's tone while remaining concise (1-3 short sentences).
3. NEVER promise, offer, or imply discounts, refunds, cashback, vouchers, fee waivers, or free delivery.
4. Preserve any bracketed vault tokens like [NAME_1], [ORIG_ADDR_1], [NEW_ADDR_1] verbatim if referenced.
5. Follow the exact directive and directive_details provided.
"""


def _serialize_extraction_payload(context: ExtractionContext) -> str:
    payload = {
        "awb": context.awb,
        "failure_reason": context.failure_reason.value,
        "attempt_no": context.attempt_no,
        "cod_amount": context.cod_amount,
        "original_pincode": context.original_pincode,
        "fsm_state": context.fsm_state.value,
        "active_language": context.active_language.value,
        "active_script": context.active_script.value,
        "current_ist_date": context.current_ist_date,
        "current_ist_weekday": context.current_ist_weekday,
        "next_valid_dates": context.next_valid_dates,
        "brand": {
            "brand_name": context.brand.brand_name,
            "tone": context.brand.tone,
            "allowed_actions": context.brand.allowed_actions,
            "custom_rules": context.brand.custom_rules,
        },
        "pending_action": context.pending_action,
        "history": [
            {"direction": m.direction, "sender": m.sender, "text": m.text}
            for m in context.history
        ],
        "latest_customer_message": context.latest_customer_message,
    }
    return json.dumps(payload, ensure_ascii=False)


def _serialize_reply_payload(context: ReplyContext) -> str:
    payload = {
        "awb": context.awb,
        "failure_reason": context.failure_reason.value,
        "cod_amount": context.cod_amount,
        "fsm_state": context.fsm_state.value,
        "target_language": context.target_language.value,
        "target_script": context.target_script.value,
        "brand": {
            "brand_name": context.brand.brand_name,
            "tone": context.brand.tone,
            "custom_rules": context.brand.custom_rules,
        },
        "pending_action": context.pending_action,
        "directive": context.directive,
        "directive_details": context.directive_details,
        "history": [
            {"direction": m.direction, "sender": m.sender, "text": m.text}
            for m in context.history[-6:]
        ],
        "latest_customer_message": context.latest_customer_message,
    }
    return json.dumps(payload, ensure_ascii=False)


class GeminiLLMProvider:
    """Google Gemini structured LLM provider with timeout, JSON repair retry, and INR tracking."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        fallback_model: str | None = None,
        timeout_seconds: float | None = None,
        client: Any | None = None,
    ) -> None:
        settings = get_settings()
        self._api_key = api_key if api_key is not None else settings.gemini_api_key
        self._model = model or settings.gemini_model
        self._fallback_model = fallback_model if fallback_model is not None else settings.gemini_fallback_model
        self._timeout = timeout_seconds if timeout_seconds is not None else settings.gemini_timeout_seconds
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            if not self._api_key:
                raise LLMProviderError("GEMINI_API_KEY is not configured")
            from google import genai

            self._client = genai.Client(api_key=self._api_key)
        return self._client

    @staticmethod
    def _extract_token_counts(response: Any) -> tuple[int, int]:
        meta = getattr(response, "usage_metadata", None)
        if meta is None:
            return 0, 0
        in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
        return in_tok, out_tok

    async def _call_generate(
        self,
        *,
        model: str,
        contents: str,
        system_instruction: str,
        response_schema: type[BaseModel] | None = None,
        temperature: float = 0.0,
    ) -> tuple[str, int, int]:
        from google.genai import types

        client = self._get_client()
        config_kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": temperature,
        }
        if response_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = response_schema

        config = types.GenerateContentConfig(**config_kwargs)
        response = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            ),
            timeout=self._timeout,
        )
        text = getattr(response, "text", None) or ""
        in_tok, out_tok = self._extract_token_counts(response)
        return text, in_tok, out_tok

    async def _extract_with_model(
        self,
        model: str,
        payload_json: str,
    ) -> tuple[TurnExtraction, LLMUsage]:
        raw_text, in_tok, out_tok = await self._call_generate(
            model=model,
            contents=payload_json,
            system_instruction=_EXTRACTION_SYSTEM_PROMPT,
            response_schema=TurnExtraction,
            temperature=0.0,
        )
        try:
            parsed = TurnExtraction.model_validate_json(raw_text)
            usage = LLMUsage(
                model=model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_inr=calculate_cost_inr(model, in_tok, out_tok),
            )
            return parsed, usage
        except (ValidationError, ValueError) as exc:
            # One structured JSON repair retry
            repair_prompt = (
                f"Original input:\n{payload_json}\n\n"
                f"Your previous output was invalid JSON/schema:\n{raw_text[:600]}\n\n"
                f"Validation error: {exc}\n"
                "Return ONLY valid JSON matching the TurnExtraction schema."
            )
            raw_retry, in_retry, out_retry = await self._call_generate(
                model=model,
                contents=repair_prompt,
                system_instruction=_EXTRACTION_SYSTEM_PROMPT,
                response_schema=TurnExtraction,
                temperature=0.0,
            )
            total_in = in_tok + in_retry
            total_out = out_tok + out_retry
            parsed_retry = TurnExtraction.model_validate_json(raw_retry)
            usage = LLMUsage(
                model=model,
                input_tokens=total_in,
                output_tokens=total_out,
                estimated_cost_inr=calculate_cost_inr(model, total_in, total_out),
            )
            return parsed_retry, usage

    async def extract_turn(self, context: ExtractionContext) -> tuple[TurnExtraction, LLMUsage]:
        payload_json = _serialize_extraction_payload(context)
        try:
            return await self._extract_with_model(self._model, payload_json)
        except Exception as primary_exc:
            if self._fallback_model and self._fallback_model != self._model:
                logger.warning(
                    "Primary Gemini extraction failed; trying fallback model",
                    extra={"primary_model": self._model, "fallback_model": self._fallback_model},
                )
                try:
                    return await self._extract_with_model(self._fallback_model, payload_json)
                except Exception as fallback_exc:
                    raise LLMProviderError(
                        f"Gemini extraction failed on primary and fallback: {fallback_exc}"
                    ) from fallback_exc
            raise LLMProviderError(f"Gemini extraction failed: {primary_exc}") from primary_exc

    async def generate_reply(self, context: ReplyContext) -> tuple[str, LLMUsage]:
        payload_json = _serialize_reply_payload(context)
        for idx, model_name in enumerate(
            [self._model]
            + ([self._fallback_model] if self._fallback_model and self._fallback_model != self._model else [])
        ):
            try:
                text, in_tok, out_tok = await self._call_generate(
                    model=model_name,
                    contents=payload_json,
                    system_instruction=_REPLY_SYSTEM_PROMPT,
                    response_schema=None,
                    temperature=0.2,
                )
                cleaned = text.strip()
                if not cleaned:
                    raise LLMProviderError("Empty reply from Gemini")
                return cleaned, LLMUsage(
                    model=model_name,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    estimated_cost_inr=calculate_cost_inr(model_name, in_tok, out_tok),
                )
            except Exception as exc:
                if idx == 0 and self._fallback_model and self._fallback_model != self._model:
                    logger.warning(
                        "Primary Gemini reply failed; trying fallback model",
                        extra={"primary_model": self._model, "fallback_model": self._fallback_model},
                    )
                    continue
                raise LLMProviderError(f"Gemini reply generation failed: {exc}") from exc
        raise LLMProviderError("Gemini reply generation failed")


class FakeLLMProvider:
    """Deterministic scriptable test double for unit and integration tests."""

    def __init__(
        self,
        *,
        extractions: Sequence[TurnExtraction] | Callable[[ExtractionContext], TurnExtraction] | None = None,
        replies: Sequence[str] | Callable[[ReplyContext], str] | None = None,
        model: str = "gemini-2.5-flash",
        extract_tokens: tuple[int, int] = (320, 85),
        reply_tokens: tuple[int, int] = (240, 55),
    ) -> None:
        self._extractions_queue = list(extractions) if isinstance(extractions, Sequence) else None
        self._extractions_fn = extractions if callable(extractions) else None
        self._replies_queue = list(replies) if isinstance(replies, Sequence) else None
        self._replies_fn = replies if callable(replies) else None
        self.model = model
        self.extract_tokens = extract_tokens
        self.reply_tokens = reply_tokens
        self.extraction_calls: list[ExtractionContext] = []
        self.reply_calls: list[ReplyContext] = []

    async def extract_turn(self, context: ExtractionContext) -> tuple[TurnExtraction, LLMUsage]:
        self.extraction_calls.append(context)
        if self._extractions_fn is not None:
            result = self._extractions_fn(context)
        elif self._extractions_queue:
            result = self._extractions_queue.pop(0)
        else:
            result = TurnExtraction(
                intent="unclear",
                language=context.active_language.value,
                script=context.active_script.value,
            )

        in_tok, out_tok = self.extract_tokens
        return result, LLMUsage(
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_inr=calculate_cost_inr(self.model, in_tok, out_tok),
        )

    async def generate_reply(self, context: ReplyContext) -> tuple[str, LLMUsage]:
        self.reply_calls.append(context)
        if self._replies_fn is not None:
            reply_text = self._replies_fn(context)
        elif self._replies_queue:
            reply_text = self._replies_queue.pop(0)
        else:
            reply_text = (
                f"Thanks for the update on {context.awb}. "
                "Please let us know how you would like to proceed with your delivery."
            )

        in_tok, out_tok = self.reply_tokens
        return reply_text, LLMUsage(
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_inr=calculate_cost_inr(self.model, in_tok, out_tok),
        )
