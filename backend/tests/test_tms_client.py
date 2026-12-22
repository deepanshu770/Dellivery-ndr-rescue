"""Fault-injection tests for TMSClient and write-ahead execute_mutation."""

import asyncio
import random
import uuid
from datetime import UTC, datetime

import httpx
import pytest
import respx
from sqlalchemy import select

from app.core.security import hash_tenant_key
from app.domain.enums import (
    DeliverySlot,
    FailureReason,
    MutationStatus,
    TmsActionType,
    TmsPaymentMode,
    TmsShipmentStatus,
)
from app.integrations.tms.client import TMSClient
from app.integrations.tms.errors import (
    TMSRateLimitError,
    TMSUpstreamError,
    TMSValidationError,
)
from app.integrations.tms.rate_limiter import TenantRateLimiter
from app.models.ledger import ShipmentEvent, TmsMutation
from app.models.shipment import Shipment


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


def _build_test_client(clock: _FakeClock, *, max_mutation_attempts: int = 4) -> TMSClient:
    limiter = TenantRateLimiter(rpm=24, capacity=4.0, clock=clock, sleeper=clock.sleep)
    return TMSClient(
        base_url="https://tms.example.test",
        rate_limiter=limiter,
        max_read_attempts=3,
        max_mutation_attempts=max_mutation_attempts,
        backoff_base_seconds=0.5,
        backoff_max_seconds=4.0,
        sleeper=clock.sleep,
        rng=random.Random(42),
    )


def _make_shipment(tenant_hash: str, awb: str, ndr_id: str = "NDR-001") -> Shipment:
    return Shipment(
        tenant_key_hash=tenant_hash,
        awb=awb,
        ndr_id=ndr_id,
        attempt_no=1,
        failure_reason=FailureReason.CUSTOMER_NOT_REACHABLE,
        cod_amount=799,
        ndr_created_at=datetime.now(UTC),
        brand_name="Wakefit",
        preferred_language="en",
        original_address="12 MG Road, Bengaluru",
        original_pincode="560038",
        customer_name="Test Buyer",
        customer_phone="90000" + "00002",
        raw_ndr_snapshot={"awb": awb, "ndr_id": ndr_id},
    )


async def test_lost_response_read_timeout_reconciles_without_retrying_post(
    db_engine,
    tenant_hash: str,
) -> None:
    _, session_factory = db_engine
    api_key = "dlv_key_timeout_reconcile"
    # Align tenant row hash with api_key by creating shipment under hash_tenant_key(api_key)
    key_hash = hash_tenant_key(api_key)
    awb = f"DLV-{uuid.uuid4().hex[:8]}"

    from app.models.tenant import Tenant

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=key_hash, label="timeout-test"))
            await session.flush()
            shipment = _make_shipment(key_hash, awb, "NDR-TO-1")
            session.add(shipment)
            await session.flush()
            shipment_id = shipment.id

    clock = _FakeClock()
    payload = {"date": "2026-12-23", "slot": "afternoon", "note": "Ring bell"}

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            post_route = mock.post(f"/v1/shipments/{awb}/reattempt").mock(
                side_effect=httpx.ReadTimeout("Read timed out")
            )
            get_route = mock.get(f"/v1/shipments/{awb}").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "awb": awb,
                        "brand": "Wakefit",
                        "status": "REATTEMPT_SCHEDULED",
                        "payment_mode": "COD",
                        "cod_amount": 799,
                        "address": {"line1": "12 MG Road", "city": "Bengaluru", "pincode": "560038"},
                        "next_attempt": {"date": "2026-12-23", "slot": "afternoon"},
                        "opted_out": False,
                        "timeline": [
                            {"event": "REATTEMPT_SCHEDULED", "detail": "2026-12-23 afternoon: Ring bell"}
                        ],
                    },
                )
            )

            async with _build_test_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        s = await session.get(Shipment, shipment_id)
                        assert s is not None
                        res = await client.execute_mutation(
                            session, api_key, s, None, TmsActionType.REATTEMPT, payload
                        )

            assert post_route.call_count == 1
            assert get_route.call_count == 1
            assert res.status == MutationStatus.RECONCILED
            assert res.reconciled is True

            # Short-circuit on already RECONCILED mutation -> 0 extra HTTP calls
            async with session_factory() as session:
                async with session.begin():
                    s = await session.get(Shipment, shipment_id)
                    assert s is not None
                    res_dup = await client.execute_mutation(
                        session, api_key, s, None, TmsActionType.REATTEMPT, payload
                    )
                    assert res_dup.short_circuited is True
                    assert res_dup.status == MutationStatus.RECONCILED
            assert post_route.call_count == 1
            assert get_route.call_count == 1

        async with session_factory() as session:
            mut = (
                await session.execute(
                    select(TmsMutation).where(TmsMutation.idempotency_key == res.idempotency_key)
                )
            ).scalar_one()
            assert mut.status == MutationStatus.RECONCILED
            assert mut.attempts == 1

            s_db = await session.get(Shipment, shipment_id)
            assert s_db is not None
            assert s_db.live_status == TmsShipmentStatus.REATTEMPT_SCHEDULED
            assert s_db.scheduled_slot == DeliverySlot.AFTERNOON

            events = (
                await session.execute(
                    select(ShipmentEvent.event_type)
                    .where(ShipmentEvent.shipment_id == shipment_id)
                    .order_by(ShipmentEvent.id.asc())
                )
            ).scalars().all()
            assert list(events) == ["TMS_WRITE_ATTEMPTED", "TMS_WRITE_RECONCILED"]
    finally:
        from sqlalchemy import delete

        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == key_hash))


async def test_lost_response_500_reconciles_without_retrying_post(db_engine) -> None:
    _, session_factory = db_engine
    api_key = "dlv_key_500_reconcile"
    key_hash = hash_tenant_key(api_key)
    awb = f"DLV-{uuid.uuid4().hex[:8]}"

    from sqlalchemy import delete
    from app.models.tenant import Tenant

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=key_hash, label="500-reconcile"))
            await session.flush()
            shipment = _make_shipment(key_hash, awb, "NDR-500-REC")
            session.add(shipment)
            await session.flush()
            shipment_id = shipment.id

    clock = _FakeClock()
    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            post_route = mock.post(f"/v1/shipments/{awb}/payment-mode").mock(
                return_value=httpx.Response(
                    500, json={"error": {"code": "INTERNAL", "message": "Upstream timeout"}}
                )
            )
            get_route = mock.get(f"/v1/shipments/{awb}").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "awb": awb,
                        "status": "NDR",
                        "payment_mode": "PREPAID_PENDING",
                        "payment_link": f"https://pay.dellivery.example/{awb}",
                        "opted_out": False,
                        "next_attempt": None,
                    },
                )
            )

            async with _build_test_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        s = await session.get(Shipment, shipment_id)
                        assert s is not None
                        res = await client.execute_mutation(
                            session,
                            api_key,
                            s,
                            None,
                            TmsActionType.PAYMENT_MODE,
                            {"mode": "prepaid"},
                        )

            assert post_route.call_count == 1
            assert get_route.call_count == 1
            assert res.status == MutationStatus.RECONCILED
            assert res.reconciled is True

        async with session_factory() as session:
            s_db = await session.get(Shipment, shipment_id)
            assert s_db is not None
            assert s_db.live_payment_mode == TmsPaymentMode.PREPAID_PENDING
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == key_hash))


async def test_true_500_retries_with_identical_idempotency_key_until_200(db_engine) -> None:
    _, session_factory = db_engine
    api_key = "dlv_key_true_500_retry"
    key_hash = hash_tenant_key(api_key)
    awb = f"DLV-{uuid.uuid4().hex[:8]}"

    from sqlalchemy import delete
    from app.models.tenant import Tenant

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=key_hash, label="true-500"))
            await session.flush()
            shipment = _make_shipment(key_hash, awb, "NDR-RETRY-3")
            session.add(shipment)
            await session.flush()
            shipment_id = shipment.id

    clock = _FakeClock()
    seen_idem_keys: list[str] = []

    def _post_handler(request: httpx.Request) -> httpx.Response:
        seen_idem_keys.append(request.headers["Idempotency-Key"])
        if len(seen_idem_keys) < 3:
            return httpx.Response(
                500, json={"error": {"code": "INTERNAL", "message": "Upstream timeout"}}
            )
        return httpx.Response(
            200,
            json={
                "awb": awb,
                "status": "RTO_CONFIRMED",
                "next_attempt": None,
                "address": {"line1": "12 MG Road", "city": "Bengaluru", "pincode": "560038"},
                "payment_mode": "COD",
                "payment_link": None,
                "opted_out": False,
            },
        )

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            mock.post(f"/v1/shipments/{awb}/rto").mock(side_effect=_post_handler)
            # First two 500s trigger GET /v1/shipments/{awb}; remote state is still unmutated NDR
            get_route = mock.get(f"/v1/shipments/{awb}").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "awb": awb,
                        "status": "NDR",
                        "payment_mode": "COD",
                        "opted_out": False,
                        "timeline": [],
                    },
                )
            )

            async with _build_test_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        s = await session.get(Shipment, shipment_id)
                        assert s is not None
                        res = await client.execute_mutation(
                            session,
                            api_key,
                            s,
                            None,
                            TmsActionType.RTO,
                            {"reason": "Customer refused"},
                        )

            assert len(seen_idem_keys) == 3
            assert len(set(seen_idem_keys)) == 1
            assert get_route.call_count == 2
            assert res.status == MutationStatus.CONFIRMED
            assert res.mutation.attempts == 3
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == key_hash))


async def test_payload_edit_generates_new_key_and_short_circuit_skips_http(db_engine) -> None:
    _, session_factory = db_engine
    api_key = "dlv_key_payload_edit"
    key_hash = hash_tenant_key(api_key)
    awb = f"DLV-{uuid.uuid4().hex[:8]}"

    from sqlalchemy import delete
    from app.models.tenant import Tenant

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=key_hash, label="edit-test"))
            await session.flush()
            shipment = _make_shipment(key_hash, awb, "NDR-EDIT")
            session.add(shipment)
            await session.flush()
            shipment_id = shipment.id

    clock = _FakeClock()
    payload_afternoon = {"date": "2026-12-23", "slot": "afternoon", "note": "first"}
    payload_evening = {"date": "2026-12-23", "slot": "evening", "note": "updated"}

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            post_route = mock.post(f"/v1/shipments/{awb}/reattempt").mock(
                side_effect=[
                    httpx.Response(
                        200,
                        json={
                            "awb": awb,
                            "status": "REATTEMPT_SCHEDULED",
                            "next_attempt": {"date": "2026-12-23", "slot": "afternoon"},
                            "payment_mode": "COD",
                            "opted_out": False,
                        },
                    ),
                    httpx.Response(
                        200,
                        json={
                            "awb": awb,
                            "status": "REATTEMPT_SCHEDULED",
                            "next_attempt": {"date": "2026-12-23", "slot": "evening"},
                            "payment_mode": "COD",
                            "opted_out": False,
                        },
                    ),
                ]
            )

            async with _build_test_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        s = await session.get(Shipment, shipment_id)
                        assert s is not None
                        res1 = await client.execute_mutation(
                            session, api_key, s, None, TmsActionType.REATTEMPT, payload_afternoon
                        )
                        # Short-circuit exact duplicate call -> 0 extra HTTP calls
                        res1_dup = await client.execute_mutation(
                            session, api_key, s, None, TmsActionType.REATTEMPT, payload_afternoon
                        )
                        # Changed slot -> fresh Idempotency-Key & fresh POST
                        res2 = await client.execute_mutation(
                            session, api_key, s, None, TmsActionType.REATTEMPT, payload_evening
                        )

            assert post_route.call_count == 2
            assert res1.short_circuited is False
            assert res1_dup.short_circuited is True
            assert res1_dup.idempotency_key == res1.idempotency_key
            assert res2.idempotency_key != res1.idempotency_key
            assert res2.short_circuited is False

        async with session_factory() as session:
            s_db = await session.get(Shipment, shipment_id)
            assert s_db is not None
            assert s_db.scheduled_slot == DeliverySlot.EVENING
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == key_hash))


async def test_429_retry_after_and_terminal_422_fast_fail(db_engine) -> None:
    _, session_factory = db_engine
    api_key = "dlv_key_429_422"
    key_hash = hash_tenant_key(api_key)
    awb = f"DLV-{uuid.uuid4().hex[:8]}"

    from sqlalchemy import delete
    from app.models.tenant import Tenant

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=key_hash, label="429-422-test"))
            await session.flush()
            shipment = _make_shipment(key_hash, awb, "NDR-429")
            session.add(shipment)
            await session.flush()
            shipment_id = shipment.id

    clock = _FakeClock()
    try:
        # 1) 429 with Retry-After backs off and succeeds on retry
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            post_route = mock.post(f"/v1/shipments/{awb}/opt-out").mock(
                side_effect=[
                    httpx.Response(
                        429,
                        headers={"Retry-After": "3"},
                        json={"error": {"code": "RATE_LIMIT", "message": "Too many requests"}},
                    ),
                    httpx.Response(
                        200,
                        headers={"idempotent-replay": "true"},
                        json={
                            "awb": awb,
                            "status": "NDR",
                            "payment_mode": "COD",
                            "opted_out": True,
                            "next_attempt": None,
                        },
                    ),
                ]
            )
            async with _build_test_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        s = await session.get(Shipment, shipment_id)
                        assert s is not None
                        res = await client.execute_mutation(
                            session, api_key, s, None, TmsActionType.OPT_OUT, {}
                        )
            assert post_route.call_count == 2
            assert res.idempotent_replay is True
            assert clock.now >= 3.0

        # 2) Terminal 422s (BAD_DATE, NOT_SERVICEABLE, BAD_SLOT) fail fast in 1 attempt
        for idx, (action, ep, payload, code) in enumerate(
            [
                (
                    TmsActionType.REATTEMPT,
                    f"/v1/shipments/{awb}/reattempt",
                    {"date": "2026-12-27", "slot": "morning", "note": "sunday"},
                    "BAD_DATE",
                ),
                (
                    TmsActionType.REATTEMPT,
                    f"/v1/shipments/{awb}/reattempt",
                    {"date": "2026-12-24", "slot": "midnight", "note": "bad slot"},
                    "BAD_SLOT",
                ),
                (
                    TmsActionType.ADDRESS,
                    f"/v1/shipments/{awb}/address",
                    {"line1": "1 Main St", "landmark": "Gate", "city": "City", "pincode": "999999"},
                    "NOT_SERVICEABLE",
                ),
            ]
        ):
            with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
                route = mock.post(ep).mock(
                    return_value=httpx.Response(
                        422, json={"error": {"code": code, "message": f"Failed {code}"}}
                    )
                )
                async with _build_test_client(clock) as client:
                    async with session_factory() as session:
                        async with session.begin():
                            s = await session.get(Shipment, shipment_id)
                            assert s is not None
                            with pytest.raises(TMSValidationError) as exc_info:
                                await client.execute_mutation(
                                    session, api_key, s, None, action, payload
                                )
                            assert exc_info.value.code == code
                assert route.call_count == 1

            async with session_factory() as session:
                failed_muts = (
                    await session.execute(
                        select(TmsMutation)
                        .where(
                            TmsMutation.shipment_id == shipment_id,
                            TmsMutation.status == MutationStatus.FAILED_TERMINAL,
                        )
                    )
                ).scalars().all()
                assert len(failed_muts) == idx + 1
                assert failed_muts[-1].attempts == 1

        # 3) Address mutation keeps raw line1 out of shipment_events, and 401/409 fail fast
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            mock.post(f"/v1/shipments/{awb}/address").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "awb": awb,
                        "status": "NDR",
                        "next_attempt": None,
                        "address": {
                            "line1": "Flat 42 Secret St",
                            "landmark": "Near Clock Tower",
                            "city": "Bengaluru",
                            "pincode": "560038",
                        },
                        "payment_mode": "COD",
                        "opted_out": False,
                    },
                )
            )
            async with _build_test_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        s = await session.get(Shipment, shipment_id)
                        assert s is not None
                        res_addr = await client.execute_mutation(
                            session,
                            api_key,
                            s,
                            None,
                            TmsActionType.ADDRESS,
                            {
                                "line1": "Flat 42 Secret St",
                                "landmark": "Near Clock Tower",
                                "city": "Bengaluru",
                                "pincode": "560038",
                            },
                        )
                        assert res_addr.status == MutationStatus.CONFIRMED

        async with session_factory() as session:
            evts = (
                await session.execute(
                    select(ShipmentEvent).where(ShipmentEvent.shipment_id == shipment_id)
                )
            ).scalars().all()
            for ev in evts:
                assert "Flat 42 Secret St" not in ev.summary_masked
                assert "Flat 42 Secret St" not in str(ev.metadata_masked)
                assert api_key not in ev.summary_masked
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == key_hash))
