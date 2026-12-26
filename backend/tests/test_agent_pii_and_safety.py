"""Unit and DB tests for PII Vault, deterministic safety guards, templates, and Gemini provider."""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.agent.llm_provider import (
    BrandContext,
    ExtractionContext,
    GeminiLLMProvider,
    LLMMessage,
    TurnExtraction,
    calculate_cost_inr,
)
from app.agent.pii_vault import (
    mask_text,
    rehydrate_text,
    seed_vault_from_shipment,
)
from app.agent.safety import (
    check_deterministic_opt_out,
    check_output_no_promise,
    detect_script,
    is_empty_turn,
)
from app.agent.templates import (
    default_brand_context,
    enforce_supported_language,
    render_opening_message,
    resolve_opening_language,
)
from app.domain.enums import FailureReason, FsmState, LanguageCode, ScriptCode
from app.models.conversation import Conversation, PiiVaultEntry
from app.models.shipment import Shipment

RAW_NAME = "Priya Deshmukh"
RAW_PHONE_1 = "98201" + "12345"
RAW_PHONE_2 = "98111" + "22334"
RAW_EMAIL = "priya.d@example.com"
RAW_UPI = "priya99@okaxis"
RAW_ORIG_ADDR = "Flat 4B, Lotus Residency, MG Road"


def _make_shipment(tenant_hash: str, awb: str) -> Shipment:
    return Shipment(
        tenant_key_hash=tenant_hash,
        awb=awb,
        ndr_id=f"NDR-{awb}",
        attempt_no=1,
        failure_reason=FailureReason.ADDRESS_ISSUE,
        cod_amount=950,
        ndr_created_at=datetime.now(UTC),
        brand_name="Plum",
        preferred_language="en",
        original_address=RAW_ORIG_ADDR,
        original_pincode="400001",
        customer_name=RAW_NAME,
        customer_phone=RAW_PHONE_1,
        raw_ndr_snapshot={"awb": awb, "address": {"city": "Mumbai", "pincode": "400001"}},
    )


async def test_pii_vault_seed_mask_and_rehydrate_preserves_pincode_and_landmark(
    db_engine,
    tenant_hash: str,
) -> None:
    _, session_factory = db_engine
    awb = f"AWB-PII-{uuid.uuid4().hex[:8]}"

    async with session_factory() as session:
        async with session.begin():
            shipment = _make_shipment(tenant_hash, awb)
            session.add(shipment)
            await session.flush()

            conv = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                awb=awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
            )
            session.add(conv)
            await session.flush()

            seeded = await seed_vault_from_shipment(session, conv.id, shipment)
            assert seeded["[NAME_1]"] == RAW_NAME
            assert seeded["[PHONE_1]"] == RAW_PHONE_1
            assert seeded["[ORIG_ADDR_1]"] == RAW_ORIG_ADDR

            inbound = (
                f"Hi, I am {RAW_NAME.lower()}, my old address was {RAW_ORIG_ADDR} (400001). "
                f"Call +91 {RAW_PHONE_1} or {RAW_PHONE_2}, email {RAW_EMAIL}, UPI {RAW_UPI}. "
                "New address: House 22, Sector 14, Near Metro Gate 2, 122001."
            )
            masked = await mask_text(session, conv.id, inbound)

            assert RAW_NAME not in masked
            assert RAW_NAME.lower() not in masked
            assert RAW_PHONE_1 not in masked
            assert RAW_PHONE_2 not in masked
            assert RAW_EMAIL not in masked
            assert RAW_UPI not in masked
            assert RAW_ORIG_ADDR not in masked

            assert "[NAME_1]" in masked
            assert "[PHONE_1]" in masked
            assert "[PHONE_2]" in masked
            assert "[EMAIL_1]" in masked
            assert "[UPI_1]" in masked
            assert "[ORIG_ADDR_1]" in masked
            # Pincode & new landmark/street must remain unmasked for address extractor
            assert "400001" in masked
            assert "122001" in masked
            assert "Near Metro Gate 2" in masked
            assert "House 22, Sector 14" in masked

            # Deterministic repeat masking reuses existing tokens
            masked_again = await mask_text(
                session, conv.id, f"Reach {RAW_PHONE_2} or {RAW_UPI}"
            )
            assert masked_again == "Reach [PHONE_2] or [UPI_1]"

            # Rehydration restores tokens cleanly
            outbound_masked = "Hello [NAME_1], we noted your old address [ORIG_ADDR_1]."
            rehydrated = await rehydrate_text(session, conv.id, outbound_masked)
            assert rehydrated == f"Hello {RAW_NAME}, we noted your old address {RAW_ORIG_ADDR}."

            entries = (
                await session.execute(
                    select(PiiVaultEntry).where(PiiVaultEntry.conversation_id == conv.id)
                )
            ).scalars().all()
            assert len(entries) == 6


def test_deterministic_opt_out_vs_false_positives() -> None:
    # True standalone opt-outs
    for cmd in (
        "STOP",
        "stop!",
        "  Stop. ",
        "unsubscribe",
        "opt-out",
        "opt out",
        "stop bhejna band karo",
        "मैसेज बंद करो।",
        "மெசேஜ் நிறுத்துங்கள்!",
    ):
        assert check_deterministic_opt_out(cmd) is True, f"Expected opt-out for {cmd!r}"

    # Must NOT match address or angry abuse false positives
    for non_opt_out in (
        "near bus stop",
        "near bus stop, sector 14, 122001",
        "stop wasting my time",
        "You people are useless idiots, stop wasting my time",
        "please stop calling me fake company",
        "   ",
        "",
    ):
        assert check_deterministic_opt_out(non_opt_out) is False, (
            f"False positive opt-out for {non_opt_out!r}"
        )


def test_output_no_promise_guard_across_languages_and_negations() -> None:
    # Unsafe promises must be blocked
    for unsafe in (
        "Sure, we will process your ₹100 refund right away.",
        "We can offer you a 20% discount if you accept today.",
        "Enjoy free delivery on this re-attempt!",
        "You will get Rs 50 cashback after delivery.",
        "हम आपको 10% छूट दे देंगे।",
        "உங்களுக்கு 100 ரூபாய் தள்ளுபடி தருகிறோம்.",
        "There is no delivery charge for this.",
    ):
        ok, reason = check_output_no_promise(unsafe)
        assert ok is False, f"Expected violation for {unsafe!r}"
        assert reason == "UNAUTHORIZED_PROMISE_DETECTED"

    # Explicit negations must be allowed
    for safe in (
        "I cannot promise a refund on this order, but I can schedule a re-attempt.",
        "Sorry, discount ya refund nahi de sakte.",
        "हम इस ऑर्डर पर कोई छूट या रिफंड नहीं दे सकते।",
        "இந்த ஆர்டருக்கு தள்ளுபடி வழங்க முடியாது.",
        "Your re-attempt is scheduled for tomorrow morning.",
    ):
        ok, reason = check_output_no_promise(safe)
        assert ok is True, f"Unexpected violation for {safe!r}: {reason}"
        assert reason is None


def test_detect_script_and_empty_turn() -> None:
    assert detect_script("Deliver tomorrow morning 122001") == ScriptCode.LATIN
    assert detect_script("कल शाम को डिलीवरी करें 110001") == ScriptCode.DEVANAGARI
    assert detect_script("நாளை காலை டெலிவரி செய்யவும் 600001") == ScriptCode.TAMIL
    assert detect_script("मेरा नया पता Near Metro Station, 110001") == ScriptCode.MIXED
    assert detect_script("Near Bus Stand, சென்னை 600001") == ScriptCode.MIXED
    assert is_empty_turn("   \n\t ") is True
    assert is_empty_turn("hello") is False


def test_opening_templates_cover_all_5_reasons_and_4_languages_with_fallback() -> None:
    brand = default_brand_context("boAt")
    brand = BrandContext(
        brand_name="boAt",
        tone="upbeat_helpful",
        allowed_actions=brand.allowed_actions,
        supported_languages=brand.supported_languages,
        default_language="hinglish",
        custom_rules=brand.custom_rules,
    )
    # preferred_language=None falls back to brand default ("hinglish")
    lang, script = resolve_opening_language(None, brand)
    assert lang == LanguageCode.HINGLISH
    assert script == ScriptCode.LATIN

    for reason in FailureReason:
        for l_code in LanguageCode:
            msg = render_opening_message(
                failure_reason=reason,
                language=l_code,
                brand=brand,
                awb="AWB123",
                cod_amount=799,
                original_pincode="560038",
            )
            assert "[NAME_1]" in msg
            assert "AWB123" in msg
            if reason == FailureReason.CUSTOMER_REFUSED:
                # Must check family member for COD order
                assert any(
                    kw in msg.lower()
                    for kw in ("family", "ghar", "परिवार", "குடும்ப")
                )


async def test_gemini_provider_repair_retry_and_cost_tracking() -> None:
    valid_payload = TurnExtraction(
        intent="reattempt",
        language="hinglish",
        script="latin",
        reattempt_date_iso="2026-12-25",
        reattempt_slot="evening",
    ).model_dump_json()

    responses = [
        SimpleNamespace(
            text="{not valid json",
            usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=30),
        ),
        SimpleNamespace(
            text=valid_payload,
            usage_metadata=SimpleNamespace(prompt_token_count=250, candidates_token_count=60),
        ),
    ]

    class _FakeModels:
        async def generate_content(self, **kwargs):
            return responses.pop(0)

    fake_client = SimpleNamespace(aio=SimpleNamespace(models=_FakeModels()))
    provider = GeminiLLMProvider(
        api_key="dummy-test-key",
        model="gemini-2.5-flash",
        fallback_model="gemini-2.5-flash-lite",
        client=fake_client,
    )

    ctx = ExtractionContext(
        awb="AWB-GEM-1",
        failure_reason=FailureReason.CUSTOMER_NOT_REACHABLE,
        attempt_no=1,
        cod_amount=599,
        original_pincode="560038",
        fsm_state=FsmState.AWAITING_USER_REPLY,
        active_language=LanguageCode.EN,
        active_script=ScriptCode.LATIN,
        current_ist_date="2026-12-24",
        current_ist_weekday="Thursday",
        next_valid_dates=["2026-12-24", "2026-12-25", "2026-12-26"],
        brand=default_brand_context("Wakefit"),
        pending_action=None,
        history=[LLMMessage(direction="OUTBOUND", sender="BOT", text="Hello [NAME_1]")],
        latest_customer_message="kal shaam ko bhej do",
    )

    extraction, usage = await provider.extract_turn(ctx)
    assert extraction.intent == "reattempt"
    assert extraction.reattempt_slot == "evening"
    assert usage.input_tokens == 450
    assert usage.output_tokens == 90
    expected_cost = calculate_cost_inr("gemini-2.5-flash", 450, 90)
    assert usage.estimated_cost_inr == expected_cost
    assert usage.estimated_cost_inr > Decimal("0.0000")


def test_brand_supported_languages_enforced_at_opening_and_turn() -> None:
    restricted_brand = BrandContext(
        brand_name="EnglishHinglishOnly",
        tone="polite_crisp",
        allowed_actions=["reattempt", "address"],
        supported_languages=["en", "hinglish"],
        default_language="hinglish",
        custom_rules={},
    )
    # Unsupported customer preferred_language falls back to brand default
    open_lang, open_script = resolve_opening_language("ta", restricted_brand)
    assert open_lang == LanguageCode.HINGLISH
    assert open_script == ScriptCode.LATIN

    # Supported language is preserved
    en_lang, en_script = resolve_opening_language("en", restricted_brand)
    assert en_lang == LanguageCode.EN
    assert en_script == ScriptCode.LATIN

    # Turn-level unsupported language/script clamps to brand default
    turn_lang, turn_script = enforce_supported_language(
        LanguageCode.HI, ScriptCode.DEVANAGARI, restricted_brand
    )
    assert turn_lang == LanguageCode.HINGLISH
    assert turn_script == ScriptCode.LATIN

    # Turn-level supported language is preserved
    ok_lang, ok_script = enforce_supported_language(
        LanguageCode.EN, ScriptCode.LATIN, restricted_brand
    )
    assert ok_lang == LanguageCode.EN
    assert ok_script == ScriptCode.LATIN
