"""Tests for PincodeService cache, NDR incremental sync, and live sandbox smoke check."""

import asyncio
import os
import random
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import delete, func, select

from app.core.security import hash_tenant_key
from app.domain.enums import (
    DeliverySlot,
    TmsPaymentMode,
    TmsShipmentStatus,
)
from app.integrations.tms.client import TMSClient
from app.integrations.tms.ndr_sync import hydrate_shipment_for_eval, sync_open_ndrs
from app.integrations.tms.pincode_service import PincodeService
from app.integrations.tms.rate_limiter import TenantRateLimiter
from app.models.ledger import ShipmentEvent
from app.models.shipment import PincodeCache, Shipment
from app.models.tenant import Tenant


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


def _build_client(clock: _FakeClock) -> TMSClient:
    limiter = TenantRateLimiter(rpm=24, capacity=4.0, clock=clock, sleeper=clock.sleep)
    return TMSClient(
        base_url="https://tms.example.test",
        rate_limiter=limiter,
        sleeper=clock.sleep,
        rng=random.Random(7),
    )


def _sample_ndr(awb: str, ndr_id: str, reason: str = "ADDRESS_ISSUE") -> dict:
    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": "Plum",
        "reason_code": reason,
        "courier_remark": "House locked",
        "attempt_no": 1,
        "attempted_at": "2026-12-20T10:00:00.000Z",
        "payment_mode": "COD",
        "cod_amount": 549,
        "customer": {
            "name": "Sample Customer",
            "phone": "90000" + "00003",
            "preferred_language": "en",
        },
        "address": {
            "line1": "22 Park Street",
            "city": "Kolkata",
            "pincode": "700016",
        },
        "items": [{"sku": "SKU1", "name": "Cream", "qty": 1}],
    }


async def test_pincode_service_local_invalid_999999_trap_and_ttl_cache(db_engine) -> None:
    _, session_factory = db_engine
    api_key = "dlv_key_pincode_test"
    clock = _FakeClock()

    # Clean up test pincodes if left over
    test_pins = ["560038", "999999", "560001"]
    async with session_factory() as session:
        async with session.begin():
            await session.execute(delete(PincodeCache).where(PincodeCache.pincode.in_(test_pins)))

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=False) as mock:
            route_560038 = mock.get("/v1/pincodes/560038").mock(
                return_value=httpx.Response(
                    200, json={"pincode": "560038", "valid": True, "serviceable": True}
                )
            )
            route_999999 = mock.get("/v1/pincodes/999999").mock(
                return_value=httpx.Response(
                    200, json={"pincode": "999999", "valid": True, "serviceable": False}
                )
            )
            route_404 = mock.get("/v1/pincodes/abc").mock(
                return_value=httpx.Response(
                    404, json={"error": {"code": "NOT_FOUND", "message": "No such route"}}
                )
            )

            async with _build_client(clock) as client:
                svc = PincodeService(client, ttl_days=7)

                async with session_factory() as session:
                    async with session.begin():
                        # 1) Invalid format -> 0 TMS calls
                        for bad in ("40002", "abc", "012345", "1234567"):
                            res_bad = await svc.check_pincode(session, api_key, bad)
                            assert res_bad.valid is False
                            assert res_bad.serviceable is False
                            assert res_bad.is_serviceable is False
                            assert res_bad.source == "local_invalid"
                        assert route_404.call_count == 0

                        # 2) 999999 trap: valid=True, serviceable=False -> is_serviceable=False
                        res_999 = await svc.check_pincode(session, api_key, "999999")
                        assert res_999.valid is True
                        assert res_999.serviceable is False
                        assert res_999.is_serviceable is False
                        assert res_999.source == "remote"
                        assert route_999999.call_count == 1

                        # 3) 560038 remote then cached (0 extra TMS calls)
                        res_ok1 = await svc.check_pincode(session, api_key, "560038")
                        assert res_ok1.is_serviceable is True
                        assert res_ok1.source == "remote"
                        assert route_560038.call_count == 1

                        res_ok2 = await svc.check_pincode(session, api_key, "560038")
                        assert res_ok2.is_serviceable is True
                        assert res_ok2.source == "cache"
                        assert route_560038.call_count == 1

                        # 4) Stale cache entry triggers refresh
                        row = await session.get(PincodeCache, "560038")
                        assert row is not None
                        row.checked_at = datetime.now(UTC) - timedelta(days=10)
                        await session.flush()

                        res_ok3 = await svc.check_pincode(session, api_key, "560038")
                        assert res_ok3.source == "remote"
                        assert route_560038.call_count == 2
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(PincodeCache).where(PincodeCache.pincode.in_(test_pins)))


async def test_ndr_sync_pagination_and_live_immutability_guard(db_engine) -> None:
    _, session_factory = db_engine
    api_key = f"dlv_key_sync_{uuid.uuid4().hex[:8]}"
    key_hash = hash_tenant_key(api_key)
    awb1 = f"DLV-{uuid.uuid4().hex[:8]}"
    awb2 = f"DLV-{uuid.uuid4().hex[:8]}"
    awb3 = f"DLV-{uuid.uuid4().hex[:8]}"

    clock = _FakeClock()
    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            mock.get("/v1/ndr", params={"page": "1", "per_page": "50", "status": "open"}).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": [_sample_ndr(awb1, "NDR-1"), _sample_ndr(awb2, "NDR-2")],
                        "page": 1,
                        "per_page": 50,
                        "total": 3,
                        "next_page": 2,
                    },
                )
            )
            mock.get("/v1/ndr", params={"page": "2", "per_page": "50", "status": "open"}).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": [_sample_ndr(awb3, "NDR-3")],
                        "page": 2,
                        "per_page": 50,
                        "total": 3,
                        "next_page": None,
                    },
                )
            )

            async with _build_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        # Request per_page=100 -> proactively clamped to 50
                        res = await sync_open_ndrs(
                            session, client, api_key, max_pages=5, per_page=100
                        )
                        assert res.pages_fetched == 2
                        assert res.total_seen == 3
                        assert res.newly_inserted == 3
                        assert res.next_page is None

        # Simulate local live mutations on awb1 (PREPAID_PENDING, REATTEMPT_SCHEDULED, opted_out=True)
        async with session_factory() as session:
            async with session.begin():
                s1 = (
                    await session.execute(
                        select(Shipment).where(
                            Shipment.tenant_key_hash == key_hash, Shipment.awb == awb1
                        )
                    )
                ).scalar_one()
                s1.live_status = TmsShipmentStatus.REATTEMPT_SCHEDULED
                s1.live_payment_mode = TmsPaymentMode.PREPAID_PENDING
                s1.is_opted_out = True
                s1.scheduled_slot = DeliverySlot.EVENING

        # Re-sync same open NDRs -> live_* columns MUST NOT be clobbered, and no duplicate NDR_INGESTED
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            mock.get("/v1/ndr", params={"page": "1", "per_page": "50", "status": "open"}).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": [_sample_ndr(awb1, "NDR-1")],
                        "page": 1,
                        "per_page": 50,
                        "total": 1,
                        "next_page": None,
                    },
                )
            )
            async with _build_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        res2 = await sync_open_ndrs(session, client, api_key, max_pages=1)
                        assert res2.newly_inserted == 0
                        assert res2.updated_existing == 1

        async with session_factory() as session:
            s1_after = (
                await session.execute(
                    select(Shipment).where(
                        Shipment.tenant_key_hash == key_hash, Shipment.awb == awb1
                    )
                )
            ).scalar_one()
            assert s1_after.live_payment_mode == TmsPaymentMode.PREPAID_PENDING
            assert s1_after.live_status == TmsShipmentStatus.REATTEMPT_SCHEDULED
            assert s1_after.is_opted_out is True
            assert s1_after.scheduled_slot == DeliverySlot.EVENING

            ingested_count = await session.scalar(
                select(func.count())
                .select_from(ShipmentEvent)
                .where(
                    ShipmentEvent.tenant_key_hash == key_hash,
                    ShipmentEvent.event_type == "NDR_INGESTED",
                )
            )
            assert ingested_count == 3

            tenant_row = await session.get(Tenant, key_hash)
            assert tenant_row is not None
            assert tenant_row.last_ndr_page == 1
            assert tenant_row.last_synced_at is not None
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == key_hash))


async def test_hydrate_shipment_for_eval_combines_snapshot_and_live_truth(db_engine) -> None:
    _, session_factory = db_engine
    api_key = f"dlv_key_hydrate_{uuid.uuid4().hex[:8]}"
    key_hash = hash_tenant_key(api_key)
    awb = f"DLV-{uuid.uuid4().hex[:8]}"
    clock = _FakeClock()

    try:
        with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock:
            mock.get("/v1/ndr", params={"page": "1", "per_page": "1", "awb": awb}).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": [{**_sample_ndr(awb, "NDR-HYD"), "status": "open"}],
                        "page": 1,
                        "per_page": 1,
                        "total": 1,
                        "next_page": None,
                    },
                )
            )
            mock.get(f"/v1/shipments/{awb}").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "awb": awb,
                        "brand": "Plum",
                        "status": "NDR",
                        "payment_mode": "PREPAID_PENDING",
                        "cod_amount": 549,
                        "address": {
                            "line1": "22 Park Street",
                            "landmark": "Near Metro",
                            "city": "Kolkata",
                            "pincode": "700016",
                        },
                        "next_attempt": None,
                        "opted_out": False,
                        "timeline": [],
                    },
                )
            )

            async with _build_client(clock) as client:
                async with session_factory() as session:
                    async with session.begin():
                        shipment = await hydrate_shipment_for_eval(session, client, api_key, awb)
                        assert shipment.awb == awb
                        assert shipment.ndr_id == "NDR-HYD"
                        assert shipment.live_payment_mode == TmsPaymentMode.PREPAID_PENDING
                        assert shipment.live_landmark == "Near Metro"
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == key_hash))


def _load_sandbox_key() -> tuple[str, str]:
    env_path = Path(__file__).resolve().parents[2] / ".env.local"
    values: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    base_url = values.get("TMS_BASE_URL") or os.environ.get("TMS_BASE_URL", "")
    api_key = values.get("TMS_API_KEY") or os.environ.get("TMS_API_KEY", "")
    return base_url, api_key


@pytest.mark.live_sandbox
async def test_live_sandbox_smoke(db_engine) -> None:
    if os.environ.get("RUN_LIVE_SANDBOX_TESTS") != "1":
        pytest.skip("Set RUN_LIVE_SANDBOX_TESTS=1 to run live TMS sandbox smoke test")

    base_url, api_key = _load_sandbox_key()
    if not api_key:
        pytest.skip("TMS_API_KEY missing from .env.local and environment")

    _, session_factory = db_engine
    async with TMSClient(base_url=base_url or None) as client:
        page1 = await client.list_ndrs(api_key, status="open", page=1, per_page=5)
        assert isinstance(page1.get("data"), list)
        assert page1.get("per_page", 50) <= 50

        pincode_svc = PincodeService(client)
        async with session_factory() as session:
            async with session.begin():
                res_999 = await pincode_svc.check_pincode(session, api_key, "999999")
                assert res_999.valid is True
                assert res_999.serviceable is False
                assert res_999.is_serviceable is False
