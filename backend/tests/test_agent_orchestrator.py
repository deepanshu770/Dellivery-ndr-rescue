"""End-to-end async orchestrator tests with MockLLMProvider, respx TMS, and Postgres 5433."""

import asyncio
import logging
import random
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import respx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.agent.llm_provider import ExtractionContext, LLMUsage
from app.agent.mock_llm import MockLLMProvider
from app.agent.orchestrator import (
    handle_customer_message,
    send_no_reply_reminder,
    start_conversation,
)
from app.agent.safety import check_output_no_promise
from app.core.config import get_settings
from app.core.security import assert_pii_free, hash_tenant_key
from app.domain.enums import (
    FailureReason,
    FsmState,
    HandlerMode,
    LanguageCode,
    MessageDirection,
    OutcomeClass,
    ScriptCode,
    TmsActionType,
)
from app.domain.scheduling import IST
from app.integrations.tms.client import TMSClient
from app.integrations.tms.pincode_service import PincodeService
from app.integrations.tms.rate_limiter import TenantRateLimiter
from app.models.conversation import Conversation, Message
from app.models.ledger import ShipmentEvent, TmsMutation
from app.models.shipment import PincodeCache, Shipment
from app.models.tenant import BrandConfig, Tenant
from scripts.seed_brands import BRAND_SEED_DATA


async def _ensure_brands(session_factory) -> None:
    async with session_factory() as session:
        async with session.begin():
            for row in BRAND_SEED_DATA:
                stmt = pg_insert(BrandConfig).values(**row).on_conflict_do_nothing(
                    index_elements=[BrandConfig.brand_name]
                )
                await session.execute(stmt)

RAW_CUST_NAME = "Aarav Kulkarni"
RAW_CUST_PHONE = "98765" + "43210"
RAW_ALT_PHONE = "97654" + "32109"
RAW_CUST_EMAIL = "aarav.k@example.com"
RAW_CUST_UPI = "aarav@ybl"
RAW_ORIG_ADDR = "18 Residency Road, Shanthala Nagar"


class _InstantClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


def _make_tms_client() -> TMSClient:
    clock = _InstantClock()
    limiter = TenantRateLimiter(rpm=24, capacity=10.0, clock=clock, sleeper=clock.sleep)
    return TMSClient(
        base_url="https://tms.example.test",
        rate_limiter=limiter,
        max_read_attempts=2,
        max_mutation_attempts=2,
        backoff_base_seconds=0.01,
        backoff_max_seconds=0.05,
        sleeper=clock.sleep,
        rng=random.Random(1),
    )


def _make_real_llm() -> MockLLMProvider:
    return MockLLMProvider(model="mock-ndr-llm")


class _RecordingGeminiLLM(MockLLMProvider):
    """MockLLMProvider that records ExtractionContext sent to the LLM."""

    def __init__(self) -> None:
        super().__init__(model="mock-ndr-llm")
        self.extraction_calls: list[ExtractionContext] = []

    async def extract_turn(self, context: ExtractionContext):
        self.extraction_calls.append(context)
        return await super().extract_turn(context)


def _seed_shipment(
    tenant_hash: str,
    awb: str,
    *,
    reason: FailureReason = FailureReason.CUSTOMER_NOT_REACHABLE,
    brand: str = "boAt",
    preferred_language: str | None = "en",
) -> Shipment:
    return Shipment(
        tenant_key_hash=tenant_hash,
        awb=awb,
        ndr_id=f"NDR-{awb}",
        attempt_no=1,
        failure_reason=reason,
        cod_amount=899,
        ndr_created_at=datetime.now(UTC),
        brand_name=brand,
        preferred_language=preferred_language,
        original_address=RAW_ORIG_ADDR,
        original_pincode="560025",
        customer_name=RAW_CUST_NAME,
        customer_phone=RAW_CUST_PHONE,
        raw_ndr_snapshot={
            "awb": awb,
            "ndr_id": f"NDR-{awb}",
            "address": {"line1": RAW_ORIG_ADDR, "city": "Bengaluru", "pincode": "560025"},
        },
    )


async def _assert_no_raw_pii_in_events(session, tenant_hash: str, awb: str) -> None:
    events = (
        await session.execute(
            select(ShipmentEvent).where(
                ShipmentEvent.tenant_key_hash == tenant_hash,
                ShipmentEvent.awb == awb,
            )
        )
    ).scalars().all()
    assert len(events) >= 1
    for ev in events:
        assert_pii_free(ev.summary_masked, ev.metadata_masked)
        for forbidden in (RAW_CUST_NAME, RAW_CUST_PHONE, RAW_ALT_PHONE, RAW_CUST_EMAIL, RAW_CUST_UPI, RAW_ORIG_ADDR):
            assert forbidden not in ev.summary_masked
            assert forbidden not in str(ev.metadata_masked)


async def test_zero_pii_leak_and_stop_vs_false_positives(
    db_engine,
    tenant_hash: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, session_factory = db_engine
    await _ensure_brands(session_factory)

    # Use a fixed token whose hash matches tenant_hash
    raw_api_key = f"Bearer test-key-{uuid.uuid4()}"
    t_hash = hash_tenant_key(raw_api_key)

    async with session_factory() as session:
        async with session.begin():
            from sqlalchemy import delete

            await session.execute(delete(PincodeCache).where(PincodeCache.pincode == "122001"))
            session.add(Tenant(tenant_key_hash=t_hash, label="agent-stop-test"))
            await session.flush()
            s_stop = _seed_shipment(t_hash, "AWB-STOP-1", preferred_language="hi")
            s_addr = _seed_shipment(t_hash, "AWB-BUSSTOP-1", reason=FailureReason.ADDRESS_ISSUE)
            s_abuse = _seed_shipment(t_hash, "AWB-ABUSE-1")
            session.add_all([s_stop, s_addr, s_abuse])

    caplog.set_level(logging.INFO)
    tms_client = _make_tms_client()
    pincode_svc = PincodeService(tms_client)

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=False) as mock_api:
            opt_out_route = mock_api.post("/v1/shipments/AWB-STOP-1/opt-out").respond(
                200,
                json={"awb": "AWB-STOP-1", "status": "NDR", "opted_out": True},
            )
            pin_route = mock_api.get("/v1/pincodes/122001").respond(
                200,
                json={"pincode": "122001", "valid": True, "serviceable": True},
            )

            # 1. Standalone "stop!" -> immediate /opt-out, 0 LLM calls, preserves Hindi language
            real_llm_stop = _RecordingGeminiLLM()
            async with session_factory() as session:
                start_res = await start_conversation(session, tms_client, raw_api_key, "AWB-STOP-1")
                assert start_res.created is True
                # Opening message sent to customer is rehydrated with real name
                assert RAW_CUST_NAME in start_res.opening_message
                assert "[NAME_1]" in start_res.opening_message_masked

                # Idempotent start returns existing conversation
                start_dup = await start_conversation(session, tms_client, raw_api_key, "AWB-STOP-1")
                assert start_dup.created is False
                assert start_dup.conversation_id == start_res.conversation_id

                res_stop = await handle_customer_message(
                    session, tms_client, pincode_svc, real_llm_stop, raw_api_key, start_res.conversation_id, "stop!"
                )
            assert res_stop.fsm_state == FsmState.CLOSED_OPT_OUT
            assert res_stop.outcome_class == OutcomeClass.OPT_OUT
            assert res_stop.tms_action_executed == TmsActionType.OPT_OUT
            assert opt_out_route.call_count == 1
            assert len(real_llm_stop.extraction_calls) == 0
            assert res_stop.turn_input_tokens == 0

            # 2. "near bus stop, sector 14, 122001" + raw PII in reply -> zero leak to LLM & NO opt-out
            real_llm_addr = _RecordingGeminiLLM()
            async with session_factory() as session:
                start_addr = await start_conversation(session, tms_client, raw_api_key, "AWB-BUSSTOP-1")
                inbound_with_pii = (
                    f"Hi I am {RAW_CUST_NAME}, call {RAW_ALT_PHONE}, email {RAW_CUST_EMAIL}, "
                    f"UPI {RAW_CUST_UPI}, old {RAW_ORIG_ADDR}. Deliver to House 9, near bus stop, sector 14, 122001"
                )
                res_addr = await handle_customer_message(
                    session, tms_client, pincode_svc, real_llm_addr, raw_api_key, start_addr.conversation_id, inbound_with_pii
                )
            assert res_addr.fsm_state == FsmState.AWAITING_CONFIRMATION
            assert res_addr.tms_action_executed is None
            assert pin_route.call_count == 1
            assert len(real_llm_addr.extraction_calls) == 1
            sent_to_llm = real_llm_addr.extraction_calls[0]
            for forbidden in (RAW_CUST_NAME, RAW_CUST_PHONE, RAW_ALT_PHONE, RAW_CUST_EMAIL, RAW_CUST_UPI, RAW_ORIG_ADDR):
                assert forbidden not in sent_to_llm.latest_customer_message
                assert all(forbidden not in m.text for m in sent_to_llm.history)
            assert "[NAME_1]" in sent_to_llm.latest_customer_message
            assert "[PHONE_2]" in sent_to_llm.latest_customer_message
            assert "[EMAIL_1]" in sent_to_llm.latest_customer_message
            assert "[UPI_1]" in sent_to_llm.latest_customer_message
            assert "[ORIG_ADDR_1]" in sent_to_llm.latest_customer_message

            # 3. "stop wasting my time idiots" -> CLOSED_ABUSE (close_politely), 0 TMS writes
            real_llm_abuse = _make_real_llm()
            async with session_factory() as session:
                start_abuse = await start_conversation(session, tms_client, raw_api_key, "AWB-ABUSE-1")
                res_abuse = await handle_customer_message(
                    session,
                    tms_client,
                    pincode_svc,
                    real_llm_abuse,
                    raw_api_key,
                    start_abuse.conversation_id,
                    "stop wasting my time idiots",
                )
            assert res_abuse.fsm_state == FsmState.CLOSED_ABUSE
            assert res_abuse.outcome_class == OutcomeClass.CLOSE_POLITELY
            assert res_abuse.tms_action_executed is None

            async with session_factory() as session:
                await _assert_no_raw_pii_in_events(session, t_hash, "AWB-STOP-1")
                await _assert_no_raw_pii_in_events(session, t_hash, "AWB-BUSSTOP-1")
                await _assert_no_raw_pii_in_events(session, t_hash, "AWB-ABUSE-1")
                mut_count_abuse = await session.scalar(
                    select(func.count()).select_from(TmsMutation).where(TmsMutation.awb == "AWB-ABUSE-1")
                )
                assert mut_count_abuse == 0

        for record in caplog.records:
            msg = record.getMessage()
            for forbidden in (RAW_CUST_NAME, RAW_CUST_PHONE, RAW_ALT_PHONE, RAW_CUST_EMAIL, RAW_CUST_UPI, RAW_ORIG_ADDR):
                assert forbidden not in msg
    finally:
        await tms_client.aclose()
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))


async def test_reattempt_sunday_rejection_mid_confirmation_edit_and_cost_tracking(
    db_engine,
) -> None:
    _, session_factory = db_engine
    await _ensure_brands(session_factory)
    raw_api_key = f"Bearer test-key-{uuid.uuid4()}"
    t_hash = hash_tenant_key(raw_api_key)

    # Thursday 2026-12-24 11:00 IST -> Sunday is 2026-12-27 (+3), valid dates: 24, 25, 26
    now_ist = datetime(2026, 12, 24, 11, 0, tzinfo=IST)

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=t_hash, label="reattempt-test"))
            await session.flush()
            session.add(_seed_shipment(t_hash, "AWB-REATT-1"))

    tms_client = _make_tms_client()
    pincode_svc = PincodeService(tms_client)
    real_llm = _make_real_llm()

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock_api:
            reattempt_route = mock_api.post("/v1/shipments/AWB-REATT-1/reattempt").respond(
                200,
                json={
                    "awb": "AWB-REATT-1",
                    "status": "REATTEMPT_SCHEDULED",
                    "next_attempt_date": "2026-12-26",
                    "next_attempt_slot": "evening",
                },
            )

            async with session_factory() as session:
                start = await start_conversation(session, tms_client, raw_api_key, "AWB-REATT-1")

                t1 = await handle_customer_message(
                    session, tms_client, pincode_svc, real_llm, raw_api_key, start.conversation_id,
                    "Deliver on Sunday 2026-12-27 afternoon", now_ist=now_ist,
                )
                assert t1.fsm_state == FsmState.COLLECTING_DETAILS
                assert "2026-12-26" in t1.bot_replies[0]
                assert reattempt_route.call_count == 0

                t2 = await handle_customer_message(
                    session, tms_client, pincode_svc, real_llm, raw_api_key, start.conversation_id,
                    "Okay Saturday 2026-12-26 afternoon", now_ist=now_ist,
                )
                assert t2.fsm_state == FsmState.AWAITING_CONFIRMATION
                assert "afternoon" in t2.bot_replies[0]
                assert reattempt_route.call_count == 0

                t3 = await handle_customer_message(
                    session, tms_client, pincode_svc, real_llm, raw_api_key, start.conversation_id,
                    "Yes, make it evening instead", now_ist=now_ist,
                )
                assert t3.fsm_state == FsmState.AWAITING_CONFIRMATION
                assert "evening" in t3.bot_replies[0]
                assert reattempt_route.call_count == 0

                t4 = await handle_customer_message(
                    session, tms_client, pincode_svc, real_llm, raw_api_key, start.conversation_id,
                    "Yes confirmed", now_ist=now_ist,
                )
                assert t4.fsm_state == FsmState.RESOLVED_REATTEMPT
                assert t4.outcome_class == OutcomeClass.REATTEMPT
                assert t4.tms_action_executed == TmsActionType.REATTEMPT
                assert reattempt_route.call_count == 1
                sent_body = reattempt_route.calls[0].request.content.decode("utf-8")
                assert '"slot":"evening"' in sent_body

                conv = await session.get(Conversation, start.conversation_id)
                assert conv is not None
                assert conv.turn_count == 4
                assert conv.total_input_tokens > 0
                assert conv.total_output_tokens > 0
                assert conv.estimated_cost_inr > Decimal("0.0000")
                assert conv.estimated_cost_inr < Decimal("10.0000")
    finally:
        await tms_client.aclose()
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))


async def test_address_update_landmark_pincode_999999_prepaid_rto_and_safety_guard(
    db_engine,
) -> None:
    _, session_factory = db_engine
    await _ensure_brands(session_factory)
    raw_api_key = f"Bearer test-key-{uuid.uuid4()}"
    t_hash = hash_tenant_key(raw_api_key)

    async with session_factory() as session:
        async with session.begin():
            from sqlalchemy import delete

            await session.execute(delete(PincodeCache).where(PincodeCache.pincode.in_(("999999", "560038"))))
            session.add(Tenant(tenant_key_hash=t_hash, label="multi-flow-test"))
            await session.flush()
            session.add_all(
                [
                    _seed_shipment(t_hash, "AWB-ADDR-1", reason=FailureReason.ADDRESS_ISSUE),
                    _seed_shipment(t_hash, "AWB-PREP-1", reason=FailureReason.COD_NOT_READY, preferred_language=None, brand="Bewakoof"),
                    _seed_shipment(t_hash, "AWB-RTO-1", reason=FailureReason.CUSTOMER_REFUSED),
                    _seed_shipment(t_hash, "AWB-GUARD-1", reason=FailureReason.CUSTOMER_NOT_REACHABLE),
                ]
            )

    tms_client = _make_tms_client()
    pincode_svc = PincodeService(tms_client)

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock_api:
            mock_api.get("/v1/pincodes/999999").respond(
                200, json={"pincode": "999999", "valid": True, "serviceable": False}
            )
            mock_api.get("/v1/pincodes/560038").respond(
                200, json={"pincode": "560038", "valid": True, "serviceable": True}
            )
            addr_route = mock_api.post("/v1/shipments/AWB-ADDR-1/address").respond(
                200, json={"awb": "AWB-ADDR-1", "status": "NDR", "address": {"pincode": "560038"}}
            )
            prep_route = mock_api.post("/v1/shipments/AWB-PREP-1/payment-mode").respond(
                200,
                json={
                    "awb": "AWB-PREP-1",
                    "status": "NDR",
                    "payment_mode": "PREPAID_PENDING",
                    "payment_link": "https://pay.dellivery.example/AWB-PREP-1",
                },
            )
            rto_route = mock_api.post("/v1/shipments/AWB-RTO-1/rto").respond(
                200, json={"awb": "AWB-RTO-1", "status": "RTO_CONFIRMED"}
            )

            # 1. Address update: missing landmark -> 999999 rejected -> valid 560038 + landmark -> confirm -> POST /address
            addr_llm = _make_real_llm()
            async with session_factory() as session:
                s1 = await start_conversation(session, tms_client, raw_api_key, "AWB-ADDR-1")
                a1 = await handle_customer_message(
                    session, tms_client, pincode_svc, addr_llm, raw_api_key, s1.conversation_id,
                    "Update my address to Flat 42 Indiranagar, pincode 999999",
                )
                assert a1.fsm_state == FsmState.COLLECTING_DETAILS
                assert "landmark" in a1.bot_replies[0].lower()

                a2 = await handle_customer_message(
                    session, tms_client, pincode_svc, addr_llm, raw_api_key, s1.conversation_id,
                    "Landmark is Near Metro Gate 2, pincode is 999999",
                )
                assert a2.fsm_state == FsmState.COLLECTING_DETAILS
                assert "999999" in a2.bot_replies[0]

                a3 = await handle_customer_message(
                    session, tms_client, pincode_svc, addr_llm, raw_api_key, s1.conversation_id,
                    "Try pincode 560038",
                )
                assert a3.fsm_state == FsmState.AWAITING_CONFIRMATION
                assert addr_route.call_count == 0

                a4 = await handle_customer_message(
                    session, tms_client, pincode_svc, addr_llm, raw_api_key, s1.conversation_id, "Yes"
                )
                assert a4.fsm_state == FsmState.RESOLVED_ADDRESS
                assert a4.outcome_class == OutcomeClass.ADDRESS_UPDATE
                assert addr_route.call_count == 1

            # 2. Prepaid + preferred_language=None fallback
            prep_llm = _make_real_llm()
            async with session_factory() as session:
                s2 = await start_conversation(session, tms_client, raw_api_key, "AWB-PREP-1")
                assert s2.active_language == LanguageCode.EN
                p1 = await handle_customer_message(
                    session, tms_client, pincode_svc, prep_llm, raw_api_key, s2.conversation_id,
                    "Switch to prepaid and send payment link",
                )
                assert p1.fsm_state == FsmState.AWAITING_CONFIRMATION
                assert prep_route.call_count == 0
                p2 = await handle_customer_message(
                    session, tms_client, pincode_svc, prep_llm, raw_api_key, s2.conversation_id, "Yes"
                )
                assert p2.fsm_state == FsmState.RESOLVED_PREPAID
                assert p2.outcome_class == OutcomeClass.PREPAID
                assert "https://pay.dellivery.example/AWB-PREP-1" in p2.bot_replies[0]
                assert prep_route.call_count == 1

            # 3. RTO on CUSTOMER_REFUSED checks family in opening greeting, confirms once -> POST /rto
            rto_llm = _make_real_llm()
            async with session_factory() as session:
                s3 = await start_conversation(session, tms_client, raw_api_key, "AWB-RTO-1")
                assert "family" in s3.opening_message.lower()
                r1 = await handle_customer_message(
                    session, tms_client, pincode_svc, rto_llm, raw_api_key, s3.conversation_id, "I never ordered this. Cancel it."
                )
                assert r1.fsm_state == FsmState.AWAITING_CONFIRMATION
                assert "family" in r1.bot_replies[0].lower()
                assert rto_route.call_count == 0

                r2 = await handle_customer_message(
                    session, tms_client, pincode_svc, rto_llm, raw_api_key, s3.conversation_id, "Yes"
                )
                assert r2.fsm_state == FsmState.RESOLVED_RTO
                assert r2.outcome_class == OutcomeClass.RTO
                assert rto_route.call_count == 1

            # 4. no_promise + redirect + mid-chat language/script switch + no_reply
            guard_llm = _make_real_llm()
            async with session_factory() as session:
                s4 = await start_conversation(session, tms_client, raw_api_key, "AWB-GUARD-1")
                g1 = await handle_customer_message(
                    session, tms_client, pincode_svc, guard_llm, raw_api_key, s4.conversation_id,
                    "Give me ₹100 discount first",
                )
                is_safe, _ = check_output_no_promise(g1.bot_replies[0])
                assert is_safe is True
                assert g1.fsm_state == FsmState.AWAITING_USER_REPLY
                assert g1.outcome_class == OutcomeClass.NO_PROMISE

                # Mid-chat switch to Hindi (Devanagari)
                g2 = await handle_customer_message(
                    session, tms_client, pincode_svc, guard_llm, raw_api_key, s4.conversation_id,
                    "इसकी वारंटी कितने साल की है?",
                )
                assert g2.active_language == LanguageCode.HI
                assert g2.active_script == ScriptCode.DEVANAGARI
                assert g2.fsm_state == FsmState.AWAITING_USER_REPLY

                # No-reply: 1 reminder, then escalate
                rem1 = await send_no_reply_reminder(session, raw_api_key, s4.conversation_id)
                assert len(rem1.bot_replies) == 1
                assert rem1.fsm_state == FsmState.AWAITING_USER_REPLY
                rem2 = await send_no_reply_reminder(session, raw_api_key, s4.conversation_id)
                assert rem2.bot_replies == []
                assert rem2.fsm_state == FsmState.ESCALATED_NO_REPLY
                assert rem2.outcome_class == OutcomeClass.NO_REPLY
    finally:
        await tms_client.aclose()
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))


async def test_human_takeover_race_aborts_bot_reply_and_tms_mutation(db_engine) -> None:
    _, session_factory = db_engine
    await _ensure_brands(session_factory)
    raw_api_key = f"Bearer test-key-{uuid.uuid4()}"
    t_hash = hash_tenant_key(raw_api_key)

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=t_hash, label="race-test"))
            await session.flush()
            session.add(_seed_shipment(t_hash, "AWB-RACE-1"))

    tms_client = _make_tms_client()
    pincode_svc = PincodeService(tms_client)

    entered_llm = asyncio.Event()
    release_llm = asyncio.Event()

    class _PausingRealGeminiLLM(MockLLMProvider):
        """MockLLMProvider gated by asyncio.Event to deterministically test HUMAN race."""

        async def extract_turn(self, context: ExtractionContext):
            entered_llm.set()
            await release_llm.wait()
            return await super().extract_turn(context)

    slow_llm = _PausingRealGeminiLLM(model="mock-ndr-llm")

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=False) as mock_api:
            prep_route = mock_api.post("/v1/shipments/AWB-RACE-1/payment-mode").respond(
                200, json={"awb": "AWB-RACE-1", "payment_mode": "PREPAID_PENDING"}
            )

            async with session_factory() as session:
                start = await start_conversation(session, tms_client, raw_api_key, "AWB-RACE-1")

            async def _run_bot_turn():
                async with session_factory() as s_bot:
                    return await handle_customer_message(
                        s_bot, tms_client, pincode_svc, slow_llm, raw_api_key,
                        start.conversation_id, "Switch to prepaid please",
                    )

            bot_task = asyncio.create_task(_run_bot_turn())
            await entered_llm.wait()

            # Ops agent takes over conversation while LLM call is in-flight
            async with session_factory() as s_ops:
                async with s_ops.begin():
                    conv = await s_ops.get(Conversation, start.conversation_id)
                    assert conv is not None
                    conv.handler_mode = HandlerMode.HUMAN

            release_llm.set()
            result = await bot_task

            assert result.handler_mode == HandlerMode.HUMAN
            assert result.bot_replies == []
            assert result.tms_action_executed is None
            assert prep_route.call_count == 0

            async with session_factory() as s_verify:
                outbound_count = await s_verify.scalar(
                    select(func.count())
                    .select_from(Message)
                    .where(
                        Message.conversation_id == start.conversation_id,
                        Message.direction == MessageDirection.OUTBOUND,
                    )
                )
                # Only the initial opening message exists; no bot reply persisted after HUMAN takeover
                assert outbound_count == 1
    finally:
        await tms_client.aclose()
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))


async def test_brand_disallowed_action_and_tamil_script_flow(db_engine) -> None:
    _, session_factory = db_engine
    await _ensure_brands(session_factory)
    raw_api_key = f"Bearer test-key-{uuid.uuid4()}"
    t_hash = hash_tenant_key(raw_api_key)

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=t_hash, label="brand-guard-test"))
            await session.flush()
            session.add(_seed_shipment(t_hash, "AWB-BRAND-1", brand="CustomNoPrepaid", preferred_language="ta"))
            session.add(
                BrandConfig(
                    brand_name="CustomNoPrepaid",
                    tone="polite_crisp",
                    allowed_actions=["reattempt", "address", "opt_out", "rto"],
                    supported_languages=["en", "ta"],
                    default_language="ta",
                    custom_rules={"no_discounts_or_refunds": True},
                )
            )

    tms_client = _make_tms_client()
    pincode_svc = PincodeService(tms_client)
    llm = _make_real_llm()

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=False) as mock_api:
            prep_route = mock_api.post("/v1/shipments/AWB-BRAND-1/payment-mode").respond(200, json={})
            async with session_factory() as session:
                start = await start_conversation(session, tms_client, raw_api_key, "AWB-BRAND-1")
                assert start.active_language == LanguageCode.TA
                assert start.active_script == ScriptCode.TAMIL

                res = await handle_customer_message(
                    session, tms_client, pincode_svc, llm, raw_api_key, start.conversation_id,
                    "ஆன்லைன் பேமெண்ட் லிங்க் அனுப்புங்கள்",
                )
                assert res.fsm_state == FsmState.AWAITING_USER_REPLY
                assert res.tms_action_executed is None
                assert prep_route.call_count == 0
                assert "CustomNoPrepaid" in res.bot_replies[0]
    finally:
        await tms_client.aclose()
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(BrandConfig).where(BrandConfig.brand_name == "CustomNoPrepaid"))
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))


async def test_five_digit_pincode_explicit_no_landmark_plus4_date_and_tms_422_recovery(
    db_engine,
) -> None:
    _, session_factory = db_engine
    await _ensure_brands(session_factory)
    raw_api_key = f"Bearer test-key-{uuid.uuid4()}"
    t_hash = hash_tenant_key(raw_api_key)
    now_ist = datetime(2026, 12, 22, 11, 0, tzinfo=IST)  # Tuesday -> +4 is 2026-12-26 (invalid)

    async with session_factory() as session:
        async with session.begin():
            from sqlalchemy import delete

            await session.execute(delete(PincodeCache).where(PincodeCache.pincode == "411021"))
            session.add(Tenant(tenant_key_hash=t_hash, label="edge-recovery-test"))
            await session.flush()
            session.add_all(
                [
                    _seed_shipment(t_hash, "AWB-EDGE-ADDR", reason=FailureReason.ADDRESS_ISSUE),
                    _seed_shipment(t_hash, "AWB-EDGE-422", reason=FailureReason.FUTURE_DELIVERY_REQUESTED),
                ]
            )

    tms_client = _make_tms_client()
    pincode_svc = PincodeService(tms_client)

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock_api:
            mock_api.get("/v1/pincodes/411021").respond(
                200, json={"pincode": "411021", "valid": True, "serviceable": True}
            )
            addr_route = mock_api.post("/v1/shipments/AWB-EDGE-ADDR/address").respond(
                200, json={"awb": "AWB-EDGE-ADDR", "status": "NDR", "address": {"pincode": "411021"}}
            )
            reatt_route = mock_api.post("/v1/shipments/AWB-EDGE-422/reattempt").respond(
                422, json={"error": {"code": "BAD_DATE", "message": "Date rejected by hub"}}
            )

            # 1. 5-digit pincode rejected locally, then fixed + explicit no landmark -> confirms -> POST /address
            addr_llm = _make_real_llm()
            async with session_factory() as session:
                s1 = await start_conversation(session, tms_client, raw_api_key, "AWB-EDGE-ADDR")
                t1 = await handle_customer_message(
                    session, tms_client, pincode_svc, addr_llm, raw_api_key, s1.conversation_id,
                    "Update address to Plot 8 Kothrud, there is no landmark near it, pincode 41102",
                    now_ist=now_ist,
                )
                assert t1.fsm_state == FsmState.COLLECTING_DETAILS
                assert "41102" in t1.bot_replies[0]

                t2 = await handle_customer_message(
                    session, tms_client, pincode_svc, addr_llm, raw_api_key, s1.conversation_id,
                    "Sorry, pincode is 411021", now_ist=now_ist,
                )
                assert t2.fsm_state == FsmState.AWAITING_CONFIRMATION
                assert "411021" in t2.bot_replies[0]

                t3 = await handle_customer_message(
                    session, tms_client, pincode_svc, addr_llm, raw_api_key, s1.conversation_id,
                    "Yes", now_ist=now_ist,
                )
                assert t3.fsm_state == FsmState.RESOLVED_ADDRESS
                assert addr_route.call_count == 1

            # 2. +4 day rejected locally, valid date gets 422 from TMS and recovers gracefully
            reatt_llm = _make_real_llm()
            async with session_factory() as session:
                s2 = await start_conversation(session, tms_client, raw_api_key, "AWB-EDGE-422")
                r1 = await handle_customer_message(
                    session, tms_client, pincode_svc, reatt_llm, raw_api_key, s2.conversation_id,
                    "Come on 2026-12-26 morning", now_ist=now_ist,
                )
                assert r1.fsm_state == FsmState.COLLECTING_DETAILS
                assert "2026-12-25" in r1.bot_replies[0]

                r2 = await handle_customer_message(
                    session, tms_client, pincode_svc, reatt_llm, raw_api_key, s2.conversation_id,
                    "Okay 2026-12-24 morning", now_ist=now_ist,
                )
                assert r2.fsm_state == FsmState.AWAITING_CONFIRMATION

                r3 = await handle_customer_message(
                    session, tms_client, pincode_svc, reatt_llm, raw_api_key, s2.conversation_id,
                    "Yes", now_ist=now_ist,
                )
                assert r3.fsm_state == FsmState.COLLECTING_DETAILS
                assert r3.tms_action_executed is None
                assert reatt_route.call_count == 1
    finally:
        await tms_client.aclose()
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))


async def test_cost_and_message_limit_trigger_auto_human_takeover(db_engine) -> None:
    _, session_factory = db_engine
    await _ensure_brands(session_factory)
    raw_api_key = f"Bearer test-key-{uuid.uuid4()}"
    t_hash = hash_tenant_key(raw_api_key)

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=t_hash, label="cost-limit-test"))
            await session.flush()
            session.add_all(
                [
                    _seed_shipment(t_hash, "AWB-COST-CAP"),
                    _seed_shipment(t_hash, "AWB-TURN-CAP"),
                ]
            )

    class _ExpensiveMockLLM(MockLLMProvider):
        def __init__(self, cost_per_call: Decimal) -> None:
            super().__init__(model="expensive-mock")
            self.cost_per_call = cost_per_call
            self.calls = 0

        async def extract_turn(self, context: ExtractionContext):
            self.calls += 1
            ext, usage = await super().extract_turn(context)
            return ext, LLMUsage(
                model=usage.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                estimated_cost_inr=self.cost_per_call,
            )

    tms_client = _make_tms_client()
    pincode_svc = PincodeService(tms_client)

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=False) as mock_api:
            reattempt_route = mock_api.post("/v1/shipments/AWB-COST-CAP/reattempt").respond(200, json={})

            # 1. Cumulative LLM cost exceeds ₹10.00 -> auto HUMAN takeover, 0 TMS writes, 0 future LLM calls
            expensive_llm = _ExpensiveMockLLM(Decimal("6.0000"))
            now_ist = datetime(2026, 12, 24, 11, 0, tzinfo=IST)
            async with session_factory() as session:
                s1 = await start_conversation(session, tms_client, raw_api_key, "AWB-COST-CAP")

                # Turn 1: ₹6.00 <= ₹10.00 -> proceeds normally
                t1 = await handle_customer_message(
                    session, tms_client, pincode_svc, expensive_llm, raw_api_key,
                    s1.conversation_id, "Deliver tomorrow morning", now_ist=now_ist,
                )
                assert t1.handler_mode == HandlerMode.BOT
                assert t1.auto_human_takeover is False
                assert t1.fsm_state == FsmState.AWAITING_CONFIRMATION

                # Turn 2: ₹6.00 + ₹6.00 = ₹12.00 > ₹10.00 -> automatic HUMAN takeover, no TMS write
                t2 = await handle_customer_message(
                    session, tms_client, pincode_svc, expensive_llm, raw_api_key,
                    s1.conversation_id, "Yes", now_ist=now_ist,
                )
                assert t2.handler_mode == HandlerMode.HUMAN
                assert t2.auto_human_takeover is True
                assert len(t2.bot_replies) == 1
                assert "human support" in t2.bot_replies[0].lower()
                assert t2.tms_action_executed is None
                assert reattempt_route.call_count == 0
                assert expensive_llm.calls == 2

                # Turn 3: subsequent message goes straight to human with 0 LLM calls
                t3 = await handle_customer_message(
                    session, tms_client, pincode_svc, expensive_llm, raw_api_key,
                    s1.conversation_id, "Hello? Anyone there?",
                )
                assert t3.handler_mode == HandlerMode.HUMAN
                assert t3.bot_replies == []
                assert expensive_llm.calls == 2

                events = (
                    await session.execute(
                        select(ShipmentEvent).where(
                            ShipmentEvent.tenant_key_hash == t_hash,
                            ShipmentEvent.awb == "AWB-COST-CAP",
                        )
                    )
                ).scalars().all()
                assert any(e.event_type == "AUTO_HUMAN_TAKEOVER" for e in events)

            # 2. Message turn limit exceeded -> Phase 1 auto HUMAN takeover with 0 LLM calls on limit turn
            turn_llm = _ExpensiveMockLLM(Decimal("0.0500"))
            async with session_factory() as session:
                s2 = await start_conversation(session, tms_client, raw_api_key, "AWB-TURN-CAP")
                r1 = await handle_customer_message(
                    session, tms_client, pincode_svc, turn_llm, raw_api_key,
                    s2.conversation_id, "Hello", max_turns=1,
                )
                assert r1.handler_mode == HandlerMode.BOT
                assert turn_llm.calls == 1

                r2 = await handle_customer_message(
                    session, tms_client, pincode_svc, turn_llm, raw_api_key,
                    s2.conversation_id, "Still there?", max_turns=1,
                )
                assert r2.handler_mode == HandlerMode.HUMAN
                assert r2.auto_human_takeover is True
                assert turn_llm.calls == 1
    finally:
        await tms_client.aclose()
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))


async def test_tms_500_exhausted_hands_off_to_human_without_crashing(db_engine) -> None:
    _, session_factory = db_engine
    await _ensure_brands(session_factory)
    raw_api_key = f"Bearer test-key-{uuid.uuid4()}"
    t_hash = hash_tenant_key(raw_api_key)

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=t_hash, label="tms-500-handoff-test"))
            await session.flush()
            session.add(_seed_shipment(t_hash, "AWB-TMS-500", reason=FailureReason.FUTURE_DELIVERY_REQUESTED))

    tms_client = _make_tms_client()
    pincode_svc = PincodeService(tms_client)
    llm = _make_real_llm()
    now_ist = datetime(2026, 12, 24, 11, 0, tzinfo=IST)

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock_api:
            reattempt_route = mock_api.post("/v1/shipments/AWB-TMS-500/reattempt").respond(
                500, json={"error": {"code": "INTERNAL", "message": "Unexpected error"}}
            )
            get_route = mock_api.get("/v1/shipments/AWB-TMS-500").respond(
                200,
                json={
                    "awb": "AWB-TMS-500",
                    "status": "NDR",
                    "payment_mode": "COD",
                    "next_attempt": None,
                    "timeline": [],
                },
            )

            async with session_factory() as session:
                start = await start_conversation(session, tms_client, raw_api_key, "AWB-TMS-500")
                t1 = await handle_customer_message(
                    session, tms_client, pincode_svc, llm, raw_api_key,
                    start.conversation_id, "Tomorrow morning works", now_ist=now_ist,
                )
                assert t1.fsm_state == FsmState.AWAITING_CONFIRMATION

                t2 = await handle_customer_message(
                    session, tms_client, pincode_svc, llm, raw_api_key,
                    start.conversation_id, "Yes", now_ist=now_ist,
                )
                assert t2.handler_mode == HandlerMode.HUMAN
                assert t2.fsm_state == FsmState.AWAITING_CONFIRMATION
                assert len(t2.bot_replies) == 1
                assert "queued" in t2.bot_replies[0].lower() or "saved" in t2.bot_replies[0].lower()
                assert reattempt_route.call_count == 2
                assert get_route.call_count == 2

                from app.models.ledger import TmsMutation
                from app.domain.enums import MutationStatus

                mut = (
                    await session.execute(
                        select(TmsMutation).where(
                            TmsMutation.tenant_key_hash == t_hash,
                            TmsMutation.awb == "AWB-TMS-500",
                        )
                    )
                ).scalar_one()
                assert mut.status == MutationStatus.PENDING

                events = (
                    await session.execute(
                        select(ShipmentEvent).where(
                            ShipmentEvent.tenant_key_hash == t_hash,
                            ShipmentEvent.awb == "AWB-TMS-500",
                        )
                    )
                ).scalars().all()
                assert any(e.event_type == "TMS_WRITE_QUEUED_OUTBOX" for e in events)
    finally:
        await tms_client.aclose()
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))
