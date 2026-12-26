"""Tests for TMS circuit breaker, async outbox drain worker, max retries, and requeue."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import delete, select

from app.agent.mock_llm import MockLLMProvider
from app.agent.orchestrator import handle_customer_message, start_conversation
from app.core.config import get_settings
from app.core.key_vault import TenantKeyVault
from app.core.security import hash_tenant_key
from app.domain.enums import (
    FailureReason,
    FsmState,
    HandlerMode,
    LanguageCode,
    MutationStatus,
    OutcomeClass,
    TmsActionType,
)
from app.domain.scheduling import IST, next_valid_dates
from app.integrations.tms.circuit_breaker import CircuitState, TMSCircuitBreaker
from app.integrations.tms.client import TMSClient
from app.integrations.tms.errors import TMSCircuitOpenError
from app.integrations.tms.pincode_service import PincodeService
from app.integrations.tms.rate_limiter import TenantRateLimiter
from app.main import create_app
from app.models.conversation import Conversation, Message
from app.models.ledger import ShipmentEvent, TmsMutation
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.workers.outbox_worker import OUTBOX_DEAD_LETTER_PREFIX, run_outbox_sweep
from scripts.seed_brands import seed_brands


class _FakeMonoClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


async def _no_sleep(_: float) -> None:
    return None


def test_circuit_breaker_open_half_open_probe_and_recovery() -> None:
    clock = _FakeMonoClock(100.0)
    cb = TMSCircuitBreaker(
        failure_threshold=3,
        cooldown_seconds=30.0,
        max_cooldown_seconds=120.0,
        clock=clock,
    )

    assert cb.state == CircuitState.CLOSED
    assert cb.before_call() is True

    cb.record_upstream_failure()
    cb.record_upstream_failure()
    assert cb.state == CircuitState.CLOSED

    # 3rd failure trips circuit OPEN
    cb.record_upstream_failure()
    assert cb.state == CircuitState.OPEN
    with pytest.raises(TMSCircuitOpenError):
        cb.before_call()

    # After 30s cooldown -> HALF_OPEN allows strictly 1 probe
    clock.advance(30.0)
    assert cb.state == CircuitState.HALF_OPEN
    assert cb.before_call() is True
    with pytest.raises(TMSCircuitOpenError):
        cb.before_call()

    # Probe fails -> OPEN with doubled cooldown (60s)
    cb.record_upstream_failure()
    assert cb.state == CircuitState.OPEN
    assert cb.current_cooldown_seconds == 60.0
    clock.advance(59.0)
    assert cb.state == CircuitState.OPEN
    clock.advance(1.0)
    assert cb.state == CircuitState.HALF_OPEN

    # Probe succeeds -> CLOSED
    assert cb.before_call() is True
    cb.record_success()
    assert cb.state == CircuitState.CLOSED
    assert cb.consecutive_failures == 0


async def test_outbox_backoff_circuit_breaker_recovery_and_max_retry_requeue(db_engine) -> None:
    _, session_factory = db_engine
    await seed_brands(session_factory)

    raw_key = f"tms_outbox_{uuid.uuid4().hex}"
    t_hash = hash_tenant_key(raw_key)
    awb_recover = f"AWB-OB-REC-{uuid.uuid4().hex[:6]}"
    awb_dead = f"AWB-OB-DLQ-{uuid.uuid4().hex[:6]}"
    now_ist = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
    target_date = next_valid_dates(now_ist.date())[1].isoformat()

    settings = get_settings().model_copy(
        update={
            "tms_base_url": "https://tms.example.test",
            "tms_max_mutation_attempts": 2,
            "tms_circuit_failure_threshold": 2,
            "tms_circuit_cooldown_seconds": 30.0,
            "outbox_backoff_base_seconds": 10.0,
            "outbox_backoff_max_seconds": 60.0,
            "outbox_max_attempts": 3,
            "key_encryption_secret": "outbox-unit-test-secret-32chars!",
        }
    )
    vault = TenantKeyVault(settings=settings)
    clock = _FakeMonoClock(1000.0)
    cb = TMSCircuitBreaker(
        failure_threshold=2,
        cooldown_seconds=30.0,
        max_cooldown_seconds=120.0,
        clock=clock,
    )
    tms_client = TMSClient(
        base_url="https://tms.example.test",
        rate_limiter=TenantRateLimiter(rpm=120, capacity=20.0, sleeper=_no_sleep),
        max_read_attempts=1,
        max_mutation_attempts=2,
        backoff_base_seconds=0.001,
        backoff_max_seconds=0.002,
        sleeper=_no_sleep,
        circuit_breaker=cb,
    )
    pincode_svc = PincodeService(tms_client)
    llm = MockLLMProvider(model="mock-ndr-llm")

    async with session_factory() as session:
        async with session.begin():
            await vault.store_key(session, raw_key, persist=True, label="outbox-test")
            for idx, awb in enumerate((awb_recover, awb_dead), start=1):
                session.add(
                    Shipment(
                        tenant_key_hash=t_hash,
                        awb=awb,
                        ndr_id=f"NDR-{awb}",
                        attempt_no=1,
                        failure_reason=FailureReason.FUTURE_DELIVERY_REQUESTED,
                        cod_amount=799,
                        ndr_created_at=datetime.now(UTC),
                        brand_name="boAt",
                        preferred_language=LanguageCode.EN.value,
                        original_address=f"{idx} Residency Road",
                        original_pincode="560038",
                        customer_name="Outbox Customer",
                        customer_phone=f"98111000{idx:02d}",
                        raw_ndr_snapshot={"address": {"city": "Bengaluru"}},
                    )
                )

    try:
        # 1. Queue awb_recover while TMS returns 500 -> immediate polite queued reply + PENDING outbox row
        with respx.mock(base_url="https://tms.example.test", assert_all_called=False) as mock_api:
            mock_api.get(f"/v1/shipments/{awb_recover}").respond(
                200, json={"awb": awb_recover, "status": "NDR", "payment_mode": "COD", "next_attempt": None, "timeline": []}
            )
            mock_api.post(f"/v1/shipments/{awb_recover}/reattempt").respond(
                500, json={"error": {"code": "INTERNAL", "message": "Down"}}
            )

            async with session_factory() as session:
                s1 = await start_conversation(session, tms_client, raw_key, awb_recover)
                await handle_customer_message(
                    session, tms_client, pincode_svc, llm, raw_key,
                    s1.conversation_id, "Tomorrow morning works", now_ist=now_ist,
                )
                r2 = await handle_customer_message(
                    session, tms_client, pincode_svc, llm, raw_key,
                    s1.conversation_id, "Yes", now_ist=now_ist,
                )
                assert "queued" in r2.bot_replies[0].lower()
                assert cb.is_open is True  # 2 consecutive 500s tripped circuit breaker

        # 2. Sweep while circuit is OPEN -> 0 HTTP calls, skips immediately
        async with session_factory() as session:
            sweep_open = await run_outbox_sweep(
                session, tms_client=tms_client, key_vault=vault, settings=settings,
                now_utc=datetime.now(UTC) + timedelta(seconds=20),
            )
            assert sweep_open.circuit_open is True
            assert sweep_open.claimed == 0

        # 3. Advance clock past 30s cooldown -> HALF_OPEN probe, too early for backoff -> skipped_backoff
        clock.advance(31.0)
        assert cb.state == CircuitState.HALF_OPEN
        async with session_factory() as session:
            sweep_backoff = await run_outbox_sweep(
                session, tms_client=tms_client, key_vault=vault, settings=settings,
                now_utc=datetime.now(UTC) + timedelta(seconds=1),
            )
            assert sweep_backoff.skipped_backoff == 1
            assert sweep_backoff.confirmed == 0

        # 4. TMS recovers (200 OK) & backoff elapses -> drains PENDING row and resolves conversation
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock_api:
            mock_api.get(f"/v1/shipments/{awb_recover}").respond(
                200, json={"awb": awb_recover, "status": "NDR", "payment_mode": "COD", "next_attempt": None, "timeline": []}
            )
            post_ok = mock_api.post(f"/v1/shipments/{awb_recover}/reattempt").respond(
                200,
                json={
                    "awb": awb_recover,
                    "status": "REATTEMPT_SCHEDULED",
                    "payment_mode": "COD",
                    "next_attempt": {"date": target_date, "slot": "morning"},
                    "timeline": [],
                },
            )
            async with session_factory() as session:
                sweep_ok = await run_outbox_sweep(
                    session, tms_client=tms_client, key_vault=vault, settings=settings,
                    now_utc=datetime.now(UTC) + timedelta(minutes=2),
                )
                assert sweep_ok.confirmed == 1
                assert post_ok.call_count == 1
                assert cb.state == CircuitState.CLOSED

                conv = await session.get(Conversation, s1.conversation_id)
                assert conv is not None
                assert conv.fsm_state == FsmState.RESOLVED_REATTEMPT
                assert conv.outcome_class == OutcomeClass.REATTEMPT

                mut = (
                    await session.execute(select(TmsMutation).where(TmsMutation.awb == awb_recover))
                ).scalar_one()
                assert mut.status == MutationStatus.CONFIRMED

        # 5. Prolonged outage hits outbox_max_attempts (3) -> parks as FAILED_TERMINAL & stops looping,
        #    then POST /api/ops/outbox/requeue safely restores it when TMS returns.
        cb.record_success()
        with respx.mock(base_url="https://tms.example.test", assert_all_called=False) as mock_api:
            mock_api.get(f"/v1/shipments/{awb_dead}").respond(
                200, json={"awb": awb_dead, "status": "NDR", "payment_mode": "COD", "next_attempt": None, "timeline": []}
            )
            mock_api.post(f"/v1/shipments/{awb_dead}/reattempt").respond(
                500, json={"error": {"code": "INTERNAL", "message": "Still down"}}
            )

            async with session_factory() as session:
                s2 = await start_conversation(session, tms_client, raw_key, awb_dead)
                await handle_customer_message(
                    session, tms_client, pincode_svc, llm, raw_key,
                    s2.conversation_id, "Tomorrow morning works", now_ist=now_ist,
                )
                await handle_customer_message(
                    session, tms_client, pincode_svc, llm, raw_key,
                    s2.conversation_id, "Yes", now_ist=now_ist,
                )

            # Force attempts=2 -> 3rd attempt in outbox hits max_attempts=3 -> dead-lettered!
            clock.advance(60.0)
            async with session_factory() as session:
                async with session.begin():
                    mut_dead = (
                        await session.execute(select(TmsMutation).where(TmsMutation.awb == awb_dead))
                    ).scalar_one()
                    mut_dead.attempts = 2
                sweep_dlq = await run_outbox_sweep(
                    session, tms_client=tms_client, key_vault=vault, settings=settings,
                    now_utc=datetime.now(UTC) + timedelta(minutes=10),
                )
                assert sweep_dlq.dead_lettered == 1

                mut_after = (
                    await session.execute(select(TmsMutation).where(TmsMutation.awb == awb_dead))
                ).scalar_one()
                assert mut_after.status == MutationStatus.FAILED_TERMINAL
                assert (mut_after.last_error or "").startswith(OUTBOX_DEAD_LETTER_PREFIX)

                conv_dead = await session.get(Conversation, s2.conversation_id)
                assert conv_dead is not None
                assert conv_dead.fsm_state == FsmState.ESCALATED_HUMAN
                assert conv_dead.handler_mode == HandlerMode.HUMAN

        # 6. Ops requeue endpoint brings dead-lettered row back to PENDING with attempts=0
        app = create_app(
            settings_override=settings,
            session_factory=session_factory,
            tms_client=tms_client,
            key_vault=vault,
            llm_provider=llm,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            req = await http.post(
                "/api/ops/outbox/requeue",
                headers={"Authorization": f"Bearer {raw_key}"},
            )
            assert req.status_code == 200
            assert req.json()["requeued_count"] == 1
            assert req.json()["circuit_state"] == "CLOSED"

        async with session_factory() as session:
            mut_requeued = (
                await session.execute(select(TmsMutation).where(TmsMutation.awb == awb_dead))
            ).scalar_one()
            assert mut_requeued.status == MutationStatus.PENDING
            assert mut_requeued.attempts == 0
    finally:
        await tms_client.aclose()
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))
