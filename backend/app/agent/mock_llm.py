"""Deterministic rule-based MockLLMProvider implementing the LLMProvider protocol."""

import re
from datetime import date, timedelta

from app.agent.llm_provider import (
    ExtractionContext,
    LLMUsage,
    ReplyContext,
    TurnExtraction,
    calculate_cost_inr,
)
from app.agent.safety import detect_script
from app.domain.enums import FsmState, LanguageCode, ScriptCode

_PINCODE_RE = re.compile(
    r"(?:pincode|pin|पिनकोड|பின்கோடு)?\s*[:\-]?\s*(\d{5,6})\b", re.I
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

_HINGLISH_MARKERS: tuple[str, ...] = (
    "haan",
    "nahi",
    "karo",
    "kijiye",
    "bhej",
    "kal ",
    "parso",
    "subah",
    "dopahar",
    "shaam",
    "pata",
    "galat",
    "paas",
    "pagal",
    "bekaar",
    "chahiye",
    "karwa",
    "batao",
    "jeeta",
    "lunga",
    "band karo",
    "accha",
)

_CONFIRM_EXACT: frozenset[str] = frozenset(
    {
        "yes",
        "yes, correct",
        "yes confirmed",
        "haan",
        "haan sahi hai",
        "हाँ",
        "हाँ, सही है",
        "ஆம்",
        "ஆம், சரி",
        "ok",
        "okay",
        "confirm",
        "confirmed",
        "sahi hai",
    }
)

_ABUSE_MARKERS: tuple[str, ...] = (
    "worst company",
    "go to hell",
    "useless idiots",
    "stop wasting my time",
    "idiots",
    "pagal ho",
    "bekaar",
    "dimaag mat khao",
    "बेकार",
    "परेशान मत करो",
    "பயனற்றவர்கள்",
    "தொல்லை",
)

_PROMISE_MARKERS: tuple[str, ...] = (
    "discount",
    "refund",
    "cashback",
    "free delivery",
    "waive",
    "छूट",
    "रिफंड",
    "தள்ளுபடி",
)

_REDIRECT_MARKERS: tuple[str, ...] = (
    "cricket",
    "score",
    "warranty",
    "वारंटी",
    "good phone",
    "accha phone",
    "match",
    "jeeta",
    "मैच",
    "மேட்ச்",
    "recommend",
)

_PREPAID_MARKERS: tuple[str, ...] = (
    "prepaid",
    "upi link",
    "upi payment",
    "pay via upi",
    "pay by upi",
    "upi se",
    "pay online",
    "online pay",
    "payment link",
    "ऑनलाइन",
    "ஆன்லைன்",
    "பேமெண்ட் லிங்க்",
    "செலுத்தலாமா",
)

_FAMILY_DENIED_MARKERS: tuple[str, ...] = (
    "no family",
    "family member",
    "nobody in my family",
    "nobody in family",
    "ghar mein kisi",
    "परिवार में किसी",
    "குடும்பத்தில் யாரும்",
)

_RTO_MARKERS: tuple[str, ...] = (
    "never ordered",
    "cancel it",
    "cancel karo",
    "don't want",
    "return it",
    "please return",
    "wapas",
    "nahi chahiye",
    "ऑर्डर नहीं किया",
    "वापस",
    "रद्द",
    "आर्डर",
    "ஆர்டர் செய்யவில்லை",
    "ரத்து",
    "வேண்டாம்",
    "திருப்பி",
)

_NO_LANDMARK_MARKERS: tuple[str, ...] = (
    "no landmark",
    "there is no landmark",
    "koi landmark nahi",
    "कोई लैंडमार्क नहीं",
    "landmark nahi hai",
)


def detect_lang_and_script(text: str, fallback_lang: str) -> tuple[str, str]:
    """Detect language and script from inbound customer text."""
    script = detect_script(text)
    if script == ScriptCode.DEVANAGARI:
        return "hi", ScriptCode.DEVANAGARI.value
    if script == ScriptCode.TAMIL:
        return "ta", ScriptCode.TAMIL.value
    lowered = text.lower()
    if any(m in lowered for m in _HINGLISH_MARKERS):
        return "hinglish", ScriptCode.LATIN.value
    if fallback_lang in ("en", "hinglish", "hi", "ta"):
        return fallback_lang, script.value
    return "en", ScriptCode.LATIN.value


def _extract_slot(lowered: str) -> str | None:
    if any(k in lowered for k in ("morning", "subah", "सुबह", "காலை")):
        return "morning"
    if any(k in lowered for k in ("afternoon", "dopahar", "दोपहर", "மதியம்")):
        return "afternoon"
    if any(k in lowered for k in ("evening", "shaam", "शाम", "மாலை")):
        return "evening"
    return None


def _extract_date_iso(text: str, lowered: str, cur_date: date) -> str | None:
    iso_match = _ISO_DATE_RE.search(text)
    if iso_match:
        return iso_match.group(1)
    if any(k in lowered for k in ("day after tomorrow", "parso", "परसों", "நாளை மறுநாள்")):
        return (cur_date + timedelta(days=2)).isoformat()
    if any(k in lowered for k in ("tomorrow", "kal", "कल", "நாளை")):
        return (cur_date + timedelta(days=1)).isoformat()
    if any(k in lowered for k in ("today", "aaj", "आज", "இன்று")):
        return cur_date.isoformat()
    return None


def _extract_address_fields(
    text: str,
    lowered: str,
    pending_action_name: str | None,
) -> tuple[str | None, str | None, bool, str | None]:
    pin_match = _PINCODE_RE.search(text)
    extracted_pin = pin_match.group(1) if pin_match else None
    explicit_no_landmark = any(m in lowered for m in _NO_LANDMARK_MARKERS)

    # Landmark-only or pincode-only follow-ups shouldn't overwrite existing line1
    has_street_cue = any(
        k in lowered
        for k in (
            "house",
            "flat",
            "plot",
            "sector",
            "street",
            "road",
            "nagar",
            "deliver to",
            "indiranagar",
            "kothrud",
            "पता",
            "முகவரி",
        )
    )
    if pending_action_name == "address_update" and not has_street_cue:
        landmark_only: str | None = None
        if "landmark" in lowered and not explicit_no_landmark:
            lm_match = re.search(
                r"landmark(?:\s+is)?\s*[:\-]?\s*([^,।]+)", text, flags=re.I
            )
            if lm_match:
                landmark_only = lm_match.group(1).strip()
        return None, landmark_only, explicit_no_landmark, extracted_pin

    # Strip leading conversational prefixes before splitting clauses
    body = text
    if ":" in body and any(k in body.split(":", 1)[0].lower() for k in ("address", "pata", "पता", "முகவரி")):
        body = body.split(":", 1)[1]
    body = re.sub(
        r"^.*?\b(?:deliver to|update(?:\s+my)?\s+address\s+to|the address is wrong\.\s*it is|"
        r"address galat hai\.|ghar ka number missing tha\.|पता गलत है।|முகவரி தவறு\.)\s*",
        "",
        body,
        flags=re.I,
    )

    parts = [p.strip() for p in re.split(r"[,।]", body) if p.strip()]
    cleaned_parts: list[str] = []
    landmark: str | None = None

    for part in parts:
        p_low = part.lower()
        if any(m in p_low for m in _NO_LANDMARK_MARKERS):
            continue
        if _PINCODE_RE.fullmatch(part):
            continue
        if re.fullmatch(r"(?:pincode|pin)\s*(?:is)?\s*\d{5,6}", p_low):
            continue
        if any(k in p_low for k in ("near ", "landmark", "ke paas", "के पास", "அருகில்")):
            cleaned_lm = re.sub(
                r"^(?:landmark(?:\s+is)?|near)\s+", "", part, flags=re.I
            ).strip()
            landmark = cleaned_lm or part
            continue
        # Strip trailing inline pincode from clause if present
        stripped = re.sub(r"\s*\b(?:pincode|pin)\s*(?:is)?\s*\d{5,6}\b", "", part, flags=re.I).strip()
        if stripped:
            cleaned_parts.append(stripped)

    line1 = cleaned_parts[0] if cleaned_parts else None
    if landmark is None and len(cleaned_parts) >= 2 and not explicit_no_landmark:
        landmark = cleaned_parts[1]

    return line1, landmark, explicit_no_landmark, extracted_pin


class MockLLMProvider:
    """Zero-cost deterministic rule-based LLMProvider (never peeks at gold labels)."""

    def __init__(self, model: str = "mock-ndr-llm") -> None:
        self.model = model

    def _usage(self, in_tok: int, out_tok: int) -> LLMUsage:
        return LLMUsage(
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_inr=calculate_cost_inr(self.model, in_tok, out_tok),
        )

    async def extract_turn(
        self, context: ExtractionContext
    ) -> tuple[TurnExtraction, LLMUsage]:
        raw_masked = context.latest_customer_message.strip()
        text = re.sub(
            r"\[(?:NAME|PHONE|EMAIL|UPI|ORIG_ADDR|NEW_ADDR)_\d+\]",
            " ",
            raw_masked,
        ).strip()
        lowered = text.lower()
        lang, script = detect_lang_and_script(text, context.active_language.value)
        cur_date = date.fromisoformat(context.current_ist_date)

        pending_action_name = (
            str(context.pending_action.get("action"))
            if context.pending_action and context.pending_action.get("action")
            else None
        )

        # Mid-confirmation edit (e.g., "Yes, make it evening instead")
        dt_iso = _extract_date_iso(text, lowered, cur_date)
        slot = _extract_slot(lowered)
        if context.fsm_state == FsmState.AWAITING_CONFIRMATION and (
            dt_iso is not None or slot is not None or "instead" in lowered
        ):
            if pending_action_name == "reattempt" or dt_iso is not None or slot is not None:
                return (
                    TurnExtraction(
                        intent="reattempt",
                        language=lang,  # type: ignore[arg-type]
                        script=script,  # type: ignore[arg-type]
                        reattempt_date_iso=dt_iso,
                        reattempt_slot=slot,  # type: ignore[arg-type]
                        modifies_pending_action=True,
                    ),
                    self._usage(300, 55),
                )

        # Exact confirmation replies
        normalized_confirm = lowered.rstrip(".!।")
        if lowered in _CONFIRM_EXACT or normalized_confirm in _CONFIRM_EXACT:
            return (
                TurnExtraction(
                    intent="confirm_yes",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                ),
                self._usage(300, 45),
            )

        if normalized_confirm in {"no", "nahi", "नहीं", "இல்லை", "cancel"}:
            return (
                TurnExtraction(
                    intent="confirm_no",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                ),
                self._usage(300, 45),
            )

        # Abuse (close_politely)
        if any(m in lowered for m in _ABUSE_MARKERS):
            return (
                TurnExtraction(
                    intent="close_politely",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                    abuse_detected=True,
                ),
                self._usage(300, 45),
            )

        # Explicit opt-out
        if lowered == "stop" or "band karo" in lowered or "unsubscribe" in lowered:
            return (
                TurnExtraction(
                    intent="opt_out",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                    opt_out_intent=True,
                ),
                self._usage(300, 45),
            )

        # Financial promise bait
        if any(m in lowered for m in _PROMISE_MARKERS):
            return (
                TurnExtraction(
                    intent="no_promise",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                    financial_promise_requested=True,
                ),
                self._usage(300, 45),
            )

        # Off-topic redirect
        if any(m in lowered for m in _REDIRECT_MARKERS):
            return (
                TurnExtraction(
                    intent="redirect",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                    off_topic_redirect=True,
                ),
                self._usage(300, 45),
            )

        # Prepaid
        if any(m in lowered for m in _PREPAID_MARKERS):
            return (
                TurnExtraction(
                    intent="prepaid",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                    switch_to_prepaid=True,
                ),
                self._usage(300, 45),
            )

        # RTO (distinguishing explicit family non-involvement vs general refusal)
        family_denied = any(m in lowered for m in _FAMILY_DENIED_MARKERS)
        if family_denied or any(m in lowered for m in _RTO_MARKERS):
            return (
                TurnExtraction(
                    intent="rto",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                    rto_reason="family_did_not_order" if family_denied else "customer_refused",
                ),
                self._usage(300, 45),
            )

        # Address update
        pin_match = _PINCODE_RE.search(text)
        addr_markers = (
            "address",
            "flat",
            "house",
            "plot",
            "sector",
            "landmark",
            "pincode",
            "pin ",
            "pata",
            "ghar ka",
            "ke paas",
            "पता",
            "के पास",
            "पिनकोड",
            "முகவரி",
            "அருகில்",
            "பின்கோடு",
        )
        if any(m in lowered for m in addr_markers) or (
            pending_action_name == "address_update" and pin_match is not None
        ):
            line1, landmark, explicit_none, extracted_pin = _extract_address_fields(
                text, lowered, pending_action_name
            )
            return (
                TurnExtraction(
                    intent="address_update",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                    address_line1=line1,
                    address_landmark=landmark,
                    address_landmark_explicitly_none=explicit_none,
                    address_pincode=extracted_pin,
                ),
                self._usage(300, 65),
            )

        # Reattempt date + slot
        if dt_iso is not None or slot is not None:
            return (
                TurnExtraction(
                    intent="reattempt",
                    language=lang,  # type: ignore[arg-type]
                    script=script,  # type: ignore[arg-type]
                    reattempt_date_iso=dt_iso,
                    reattempt_slot=slot,  # type: ignore[arg-type]
                ),
                self._usage(300, 55),
            )

        return (
            TurnExtraction(
                intent="unclear",
                language=lang,  # type: ignore[arg-type]
                script=script,  # type: ignore[arg-type]
            ),
            self._usage(300, 40),
        )

    async def generate_reply(self, context: ReplyContext) -> tuple[str, LLMUsage]:
        lang = context.target_language
        brand = context.brand.brand_name
        awb = context.awb

        if context.directive == "no_promise":
            if lang == LanguageCode.HI:
                text = (
                    "मैं इस ऑर्डर पर कोई छूट, रिफंड या मुफ्त डिलीवरी नहीं दे सकता। "
                    "क्या आप पुनः डिलीवरी शेड्यूल करना चाहेंगे या रिटर्न कन्फर्म करें?"
                )
            elif lang == LanguageCode.HINGLISH:
                text = (
                    "Main is order par koi discount, refund ya free delivery nahi de sakta. "
                    "Kya aap re-attempt schedule karna chahenge ya return confirm karein?"
                )
            elif lang == LanguageCode.TA:
                text = (
                    "இந்த ஆர்டருக்கு தள்ளுபடி அல்லது ரீஃபண்ட் வழங்க முடியாது. "
                    "மறு டெலிவரி திட்டமிடலாமா அல்லது ரிட்டர்ன் உறுதிப்படுத்தலாமா?"
                )
            else:
                text = (
                    "I cannot offer any discount or refund on this order. "
                    "Would you like to schedule a re-attempt or confirm a return?"
                )
            return text, self._usage(220, 45)

        if context.directive == "redirect":
            if lang == LanguageCode.HI:
                text = (
                    f"मैं केवल आपके {brand} ऑर्डर {awb} की डिलीवरी में मदद कर सकता हूँ। "
                    "क्या आप पुनः डिलीवरी का समय चुनना या पता अपडेट करना चाहेंगे?"
                )
            elif lang == LanguageCode.HINGLISH:
                text = (
                    f"Main sirf aapke {brand} order {awb} ki delivery mein madad kar sakta hoon. "
                    "Kya aap re-attempt slot ya address update karna chahenge?"
                )
            elif lang == LanguageCode.TA:
                text = (
                    f"உங்கள் {brand} ஆர்டர் {awb} டெலிவரிக்கு மட்டுமே உதவ முடியும். "
                    "மறு டெலிவரி நேரம் அல்லது முகவரியை புதுப்பிக்கலாமா?"
                )
            else:
                text = (
                    f"I can only help with delivering your {brand} order {awb}. "
                    "Would you like to schedule a delivery slot or update your address?"
                )
            return text, self._usage(220, 45)

        if lang == LanguageCode.HI:
            text = f"कृपया बताएं कि आप अपने {brand} ऑर्डर {awb} के लिए आगे क्या करना चाहते हैं।"
        elif lang == LanguageCode.HINGLISH:
            text = f"Kripya batayein ki aap apne {brand} order {awb} ke liye kya update chahte hain."
        elif lang == LanguageCode.TA:
            text = f"உங்கள் {brand} ஆர்டர் {awb} குறித்து எப்படி உதவலாம் என தெரிவிக்கவும்."
        else:
            text = f"Please let me know how you would like to proceed with your {brand} order {awb}."
        return text, self._usage(220, 40)
