"""Integration tests for ENABLE_EVAL_HOOKS-gated synchronous eval routes & TenantKeyVault."""

import uuid
from datetime import datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import delete, select

from app.agent.llm_provider import FakeLLMProvider, TurnExtraction
from app.core.config import get_settings
from app.core.key_vault import TenantKeyVault
from app.core.security import hash_tenant_key
from app.domain.enums import FsmState, MutationStatus, OutcomeClass, TmsActionType
from app.domain.scheduling import IST, next_valid_dates
from app.integrations.tms.client import TMSClient
from app.integrations.tms.pincode_service import PincodeService
from app.integrations.tms.rate_limiter import TenantRateLimiter
from app.main import create_app
from app.models.conversation import Conversation
from app.models.ledger import TmsMutation
from app.models.tenant import Tenant
from scripts.seed_brands import seed_brands


def _ndr_payload(awb: str, *, reason_code: str = "CUSTOMER_NOT_REACHABLE") -> dict:
    return {
        "data": [
            {
                "ndr_id": f"NDR-{awb}",
                "awb": awb,
                "brand": "boAt",
                "reason_code": reason_code,
                "courier_remark": reason_code,
                "attempt_no": 1,
                "attempted_at": "2026-12-21T08:00:00Z",
                "payment_mode": "COD",
                "cod_amount": 899,
                "customer": {
                    "name": "Aarav Test",
                    "phone": "9811100001",
                    "preferred_language": "en",
                },
                "address": {
                    "line1": "12 MG Road",
                    "city": "Bengaluru",
                    "pincode": "560038",
                },
                "items": [{"sku": "SKU-1", "name": "Earbuds", "qty": 1}],
            }
        ],
        "page": 1,
        "per_page": 50,
        "total": 1,
        "next_page": None,
    }


def _live_payload(awb: str, *, status: str = "NDR", next_attempt: dict | None = None) -> dict:
    timeline = [{"event": "DELIVERY_FAILED", "detail": "CUSTOMER_NOT_REACHABLE", "at": "2026-12-21T08:00:00Z"}]
    if next_attempt is not None:
        timeline.append(
            {
                "event": "REATTEMPT_SCHEDULED",
                "detail": f"{next_attempt['date']} {next_attempt['slot']}",
                "at": "2026-12-21T09:00:00Z",
            }
        )
    return {
        "awb": awb,
        "status": status,
        "payment_mode": "COD",
        "cod_amount": 899,
        "brand": "boAt",
        "address": {"line1": "12 MG Road", "landmark": None, "city": "Bengaluru", "pincode": "560038"},
        "next_attempt": next_attempt,
        "payment_link": None,
        "opted_out": False,
        "timeline": timeline,
    }


async def _no_sleep(_: float) -> None:
    return None


async def test_eval_hooks_disabled_returns_404(db_engine) -> None:
    _, session_factory = db_engine
    settings = get_settings().model_copy(
        update={"enable_eval_hooks": False, "enable_reminder_worker": False}
    )
    tms = TMSClient(base_url="https://tms.example.test", sleeper=_no_sleep)
    app = create_app(
        settings_override=settings,
        session_factory=session_factory,
        tms_client=tms,
        llm_provider=FakeLLMProvider(),
    )
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post(
                "/api/eval/conversations",
                json={"awb": "AWB-DISABLED", "tms_api_key": "tms_test_disabled_key"},
            )
            assert r1.status_code == 404

            r2 = await client.post(
                f"/api/eval/conversations/{uuid.uuid4()}/messages",
                json={"text": "hello"},
            )
            assert r2.status_code == 404
    finally:
        await tms.aclose()


async def test_eval_hooks_full_flow_key_vault_sync_write_and_idempotency(db_engine) -> None:
    _, session_factory = db_engine
    await seed_brands(session_factory)
    ref_ist = datetime(2026, 12, 21, 10, 0, 0, tzinfo=IST)
    target_date = next_valid_dates(ref_ist.date())[1].isoformat()

    raw_key = f"tms_live_eval_{uuid.uuid4().hex}"
    t_hash = hash_tenant_key(raw_key)
    awb = f"AWB-EV-{uuid.uuid4().hex[:8]}"

    settings = get_settings().model_copy(
        update={
            "enable_eval_hooks": True,
            "enable_reminder_worker": False,
            "tms_base_url": "https://tms.example.test",
            "key_encryption_secret": "unit-test-fernet-secret-32chars!",
        }
    )
    vault = TenantKeyVault(settings=settings)
    assert raw_key not in repr(vault)

    llm = FakeLLMProvider(
        extractions=[
            TurnExtraction(
                intent="reattempt",
                language="en",
                script="latin",
                reattempt_date_iso=target_date,
                reattempt_slot="evening",
            ),
            TurnExtraction(intent="confirm_yes", language="en", script="latin"),
        ]
    )

    with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock_api:
        mock_api.get("/v1/ndr", params={"page": "1", "per_page": "1", "awb": awb}).respond(
            200, json=_ndr_payload(awb)
        )
        mock_api.get(f"/v1/shipments/{awb}").respond(200, json=_live_payload(awb))
        reattempt_route = mock_api.post(f"/v1/shipments/{awb}/reattempt").respond(
            200,
            json=_live_payload(
                awb,
                status="REATTEMPT_SCHEDULED",
                next_attempt={"date": target_date, "slot": "evening"},
            ),
        )

        tms = TMSClient(
            base_url="https://tms.example.test",
            rate_limiter=TenantRateLimiter(rpm=100, capacity=20.0, sleeper=_no_sleep),
            sleeper=_no_sleep,
        )
        app = create_app(
            settings_override=settings,
            session_factory=session_factory,
            tms_client=tms,
            pincode_service=PincodeService(tms),
            llm_provider=llm,
            key_vault=vault,
            now_provider=lambda: ref_ist,
        )

        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                start_resp = await client.post(
                    "/api/eval/conversations",
                    json={"awb": awb, "tms_api_key": raw_key},
                )
                assert start_resp.status_code == 200
                start_data = start_resp.json()
                assert set(start_data.keys()) == {"conversation_id", "messages"}
                assert len(start_data["messages"]) == 1
                assert "text" in start_data["messages"][0]
                conv_id = uuid.UUID(start_data["conversation_id"])

                # Idempotent repeat start for same (awb, tms_api_key) returns same conversation_id
                repeat_resp = await client.post(
                    "/api/eval/conversations",
                    json={"awb": awb, "tms_api_key": raw_key},
                )
                assert repeat_resp.status_code == 200
                assert repeat_resp.json()["conversation_id"] == str(conv_id)

                # Verify Postgres stores encrypted_api_key (never plaintext)
                async with session_factory() as session:
                    tenant_row = await session.get(Tenant, t_hash)
                    assert tenant_row is not None
                    assert tenant_row.encrypted_api_key is not None
                    assert raw_key not in tenant_row.encrypted_api_key

                # Simulate process restart by clearing in-memory TTL cache; must decrypt from DB
                vault._cache.clear()

                t1 = await client.post(
                    f"/api/eval/conversations/{conv_id}/messages",
                    json={"text": "Deliver tomorrow evening"},
                )
                assert t1.status_code == 200
                assert set(t1.json().keys()) == {"messages"}
                assert len(t1.json()["messages"]) == 1
                assert reattempt_route.call_count == 0

                # Turn 2 confirms -> must execute TMS write-back synchronously BEFORE returning 200
                t2 = await client.post(
                    f"/api/eval/conversations/{conv_id}/messages",
                    json={"text": "Yes"},
                )
                assert t2.status_code == 200
                assert set(t2.json().keys()) == {"messages"}
                assert reattempt_route.call_count == 1

                # Missing conversation returns 404 without stack trace
                missing = await client.post(
                    f"/api/eval/conversations/{uuid.uuid4()}/messages",
                    json={"text": "hi"},
                )
                assert missing.status_code == 404
                assert "Traceback" not in missing.text

            async with session_factory() as session:
                conv = await session.get(Conversation, conv_id)
                assert conv is not None
                assert conv.fsm_state == FsmState.RESOLVED_REATTEMPT
                assert conv.outcome_class == OutcomeClass.REATTEMPT
        finally:
            await tms.aclose()
            async with session_factory() as session:
                async with session.begin():
                    await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))


async def test_eval_hooks_multitenant_isolation_and_dropped_write_reconciliation(db_engine) -> None:
    _, session_factory = db_engine
    await seed_brands(session_factory)
    ref_ist = datetime(2026, 12, 21, 10, 0, 0, tzinfo=IST)
    target_date = next_valid_dates(ref_ist.date())[1].isoformat()

    key_a = f"tms_tenant_a_{uuid.uuid4().hex}"
    key_b = f"tms_tenant_b_{uuid.uuid4().hex}"
    hash_a = hash_tenant_key(key_a)
    hash_b = hash_tenant_key(key_b)
    shared_awb = f"AWB-SHARED-{uuid.uuid4().hex[:8]}"

    settings = get_settings().model_copy(
        update={
            "enable_eval_hooks": True,
            "enable_reminder_worker": False,
            "tms_base_url": "https://tms.example.test",
            "tms_max_mutation_attempts": 3,
            "tms_backoff_base_seconds": 0.005,
            "tms_backoff_max_seconds": 0.01,
        }
    )

    llm = FakeLLMProvider(
        extractions=[
            TurnExtraction(
                intent="reattempt",
                language="en",
                script="latin",
                reattempt_date_iso=target_date,
                reattempt_slot="morning",
            ),
            TurnExtraction(intent="confirm_yes", language="en", script="latin"),
        ]
    )

    reattempt_attempts = 0

    def _get_shipment_handler(request: httpx.Request) -> httpx.Response:
        # After dropped POST response, GET /v1/shipments/{awb} shows REATTEMPT_SCHEDULED
        if reattempt_attempts >= 1 and request.headers.get("Authorization") == f"Bearer {key_a}":
            return httpx.Response(
                200,
                json=_live_payload(
                    shared_awb,
                    status="REATTEMPT_SCHEDULED",
                    next_attempt={"date": target_date, "slot": "morning"},
                ),
            )
        return httpx.Response(200, json=_live_payload(shared_awb))

    def _post_reattempt_handler(request: httpx.Request) -> httpx.Response:
        nonlocal reattempt_attempts
        reattempt_attempts += 1
        # Simulate dropped response (500 after TMS actually persisted the reattempt)
        return httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "Dropped"}})

    with respx.mock(base_url="https://tms.example.test", assert_all_called=False) as mock_api:
        mock_api.get("/v1/ndr").respond(200, json=_ndr_payload(shared_awb))
        mock_api.get(f"/v1/shipments/{shared_awb}").mock(side_effect=_get_shipment_handler)
        mock_api.post(f"/v1/shipments/{shared_awb}/reattempt").mock(side_effect=_post_reattempt_handler)

        tms = TMSClient(
            base_url="https://tms.example.test",
            rate_limiter=TenantRateLimiter(rpm=100, capacity=20.0, sleeper=_no_sleep),
            max_mutation_attempts=3,
            backoff_base_seconds=0.005,
            backoff_max_seconds=0.01,
            sleeper=_no_sleep,
        )
        app = create_app(
            settings_override=settings,
            session_factory=session_factory,
            tms_client=tms,
            pincode_service=PincodeService(tms),
            llm_provider=llm,
            now_provider=lambda: ref_ist,
        )

        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                sa = await client.post("/api/eval/conversations", json={"awb": shared_awb, "tms_api_key": key_a})
                sb = await client.post("/api/eval/conversations", json={"awb": shared_awb, "tms_api_key": key_b})
                assert sa.status_code == 200
                assert sb.status_code == 200
                conv_a = sa.json()["conversation_id"]
                conv_b = sb.json()["conversation_id"]
                assert conv_a != conv_b

                t1 = await client.post(
                    f"/api/eval/conversations/{conv_a}/messages",
                    json={"text": "Tomorrow morning"},
                )
                assert t1.status_code == 200

                # Dropped-response fault must reconcile via GET /v1/shipments/{awb} inline and return 200
                t2 = await client.post(
                    f"/api/eval/conversations/{conv_a}/messages",
                    json={"text": "Yes"},
                )
                assert t2.status_code == 200
                assert reattempt_attempts == 1

            async with session_factory() as session:
                ca = await session.get(Conversation, uuid.UUID(conv_a))
                cb = await session.get(Conversation, uuid.UUID(conv_b))
                assert ca is not None and cb is not None
                assert ca.fsm_state == FsmState.RESOLVED_REATTEMPT
                assert cb.fsm_state == FsmState.AWAITING_USER_REPLY

                muts = (
                    await session.execute(
                        select(TmsMutation).where(TmsMutation.tenant_key_hash == hash_a)
                    )
                ).scalars().all()
                assert len(muts) == 1
                assert muts[0].action_type == TmsActionType.REATTEMPT
                assert muts[0].status == MutationStatus.RECONCILED
        finally:
            await tms.aclose()
            async with session_factory() as session:
                async with session.begin():
                    await session.execute(
                        delete(Tenant).where(Tenant.tenant_key_hash.in_([hash_a, hash_b]))
                    )
