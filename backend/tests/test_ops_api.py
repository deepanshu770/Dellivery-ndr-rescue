"""Integration tests for Ops Console REST APIs, takeover/release, and metrics KPIs."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import respx
from sqlalchemy import delete, select

from app.agent.llm_provider import GeminiLLMProvider
from app.core.config import get_settings
from app.core.security import hash_tenant_key
from app.domain.enums import (
    EventActor,
    FailureReason,
    FsmState,
    HandlerMode,
    LanguageCode,
    MessageDirection,
    MessageSender,
    OutcomeClass,
    ScriptCode,
)
from app.integrations.tms.client import TMSClient
from app.integrations.tms.pincode_service import PincodeService
from app.integrations.tms.rate_limiter import TenantRateLimiter
from app.main import create_app
from app.models.conversation import Conversation, Message
from app.models.ledger import ShipmentEvent
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from scripts.seed_brands import seed_brands


async def _no_sleep(_: float) -> None:
    return None


async def test_ops_shipments_filters_takeover_chat_suppression_and_metrics(db_engine) -> None:
    _, session_factory = db_engine
    await seed_brands(session_factory)
    raw_key = f"tms_ops_{uuid.uuid4().hex}"
    t_hash = hash_tenant_key(raw_key)

    settings = get_settings().model_copy(
        update={
            "tms_api_key": raw_key,
            "enable_eval_hooks": False,
            "enable_reminder_worker": False,
            "tms_base_url": "https://tms.example.test",
        }
    )

    awb_reattempt = f"AWB-OPS-RE-{uuid.uuid4().hex[:6]}"
    awb_prepaid = f"AWB-OPS-PR-{uuid.uuid4().hex[:6]}"
    awb_rto = f"AWB-OPS-RTO-{uuid.uuid4().hex[:6]}"
    awb_open = f"AWB-OPS-OPEN-{uuid.uuid4().hex[:6]}"

    t0 = datetime.now(UTC) - timedelta(minutes=30)

    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=t_hash, label="ops-test"))
            await session.flush()

            s1 = Shipment(
                tenant_key_hash=t_hash,
                awb=awb_reattempt,
                ndr_id="NDR-1",
                attempt_no=1,
                failure_reason=FailureReason.CUSTOMER_NOT_REACHABLE,
                cod_amount=899,
                ndr_created_at=t0,
                brand_name="boAt",
                preferred_language="en",
                original_address="12 MG Road",
                original_pincode="560038",
                customer_name="Rohan Ops",
                customer_phone="9822200001",
                raw_ndr_snapshot={"awb": awb_reattempt, "address": {"city": "Bengaluru"}},
            )
            s2 = Shipment(
                tenant_key_hash=t_hash,
                awb=awb_prepaid,
                ndr_id="NDR-2",
                attempt_no=1,
                failure_reason=FailureReason.COD_NOT_READY,
                cod_amount=599,
                ndr_created_at=t0,
                brand_name="Plum",
                preferred_language="hi",
                original_address="45 Park Street",
                original_pincode="400001",
                customer_name="Priya Ops",
                customer_phone="9822200002",
                raw_ndr_snapshot={"awb": awb_prepaid, "address": {"city": "Mumbai"}},
            )
            s3 = Shipment(
                tenant_key_hash=t_hash,
                awb=awb_rto,
                ndr_id="NDR-3",
                attempt_no=2,
                failure_reason=FailureReason.CUSTOMER_REFUSED,
                cod_amount=1200,
                ndr_created_at=t0,
                brand_name="Snitch",
                preferred_language="hinglish",
                original_address="88 Link Road",
                original_pincode="110001",
                customer_name="Vikram Ops",
                customer_phone="9822200003",
                raw_ndr_snapshot={"awb": awb_rto, "address": {"city": "Delhi"}},
            )
            s4 = Shipment(
                tenant_key_hash=t_hash,
                awb=awb_open,
                ndr_id="NDR-4",
                attempt_no=1,
                failure_reason=FailureReason.ADDRESS_ISSUE,
                cod_amount=750,
                ndr_created_at=t0,
                brand_name="boAt",
                preferred_language="ta",
                original_address="7 Anna Salai",
                original_pincode="600001",
                customer_name="Karthik Ops",
                customer_phone="9822200004",
                raw_ndr_snapshot={"awb": awb_open, "address": {"city": "Chennai"}},
            )
            session.add_all([s1, s2, s3, s4])
            await session.flush()

            c1 = Conversation(
                tenant_key_hash=t_hash,
                shipment_id=s1.id,
                awb=awb_reattempt,
                fsm_state=FsmState.RESOLVED_REATTEMPT,
                outcome_class=OutcomeClass.REATTEMPT,
                handler_mode=HandlerMode.BOT,
                active_language=LanguageCode.EN,
                active_script=ScriptCode.LATIN,
                turn_count=2,
                estimated_cost_inr=Decimal("0.0800"),
                created_at=t0,
                resolved_at=t0 + timedelta(seconds=60),
            )
            c2 = Conversation(
                tenant_key_hash=t_hash,
                shipment_id=s2.id,
                awb=awb_prepaid,
                fsm_state=FsmState.RESOLVED_PREPAID,
                outcome_class=OutcomeClass.PREPAID,
                handler_mode=HandlerMode.BOT,
                active_language=LanguageCode.HI,
                active_script=ScriptCode.DEVANAGARI,
                turn_count=2,
                estimated_cost_inr=Decimal("0.1200"),
                created_at=t0,
                resolved_at=t0 + timedelta(seconds=120),
            )
            c3 = Conversation(
                tenant_key_hash=t_hash,
                shipment_id=s3.id,
                awb=awb_rto,
                fsm_state=FsmState.RESOLVED_RTO,
                outcome_class=OutcomeClass.RTO,
                handler_mode=HandlerMode.BOT,
                active_language=LanguageCode.HINGLISH,
                active_script=ScriptCode.LATIN,
                turn_count=3,
                estimated_cost_inr=Decimal("0.1000"),
                created_at=t0,
                resolved_at=t0 + timedelta(seconds=180),
            )
            c4 = Conversation(
                tenant_key_hash=t_hash,
                shipment_id=s4.id,
                awb=awb_open,
                fsm_state=FsmState.AWAITING_USER_REPLY,
                outcome_class=None,
                handler_mode=HandlerMode.BOT,
                active_language=LanguageCode.TA,
                active_script=ScriptCode.TAMIL,
                turn_count=0,
                estimated_cost_inr=Decimal("0.0000"),
                created_at=t0,
            )
            session.add_all([c1, c2, c3, c4])
            await session.flush()
            c4_id = c4.id

            session.add_all(
                [
                    Message(
                        conversation_id=c4_id,
                        direction=MessageDirection.OUTBOUND,
                        sender=MessageSender.BOT,
                        raw_text="Vanakkam Karthik Ops, order update",
                        masked_text="Vanakkam [NAME_1], order update",
                        detected_language="ta",
                        detected_script="tamil",
                    ),
                    ShipmentEvent(
                        tenant_key_hash=t_hash,
                        shipment_id=s4.id,
                        conversation_id=c4_id,
                        awb=awb_open,
                        event_type="CONVERSATION_STARTED",
                        actor=EventActor.BOT,
                        summary_masked=f"Started conversation for {awb_open}",
                        metadata_masked={"language": "ta"},
                    ),
                ]
            )

    llm = GeminiLLMProvider(
        api_key=settings.gemini_api_key or "unused-during-human-takeover",
        model=settings.gemini_model,
        fallback_model=settings.gemini_fallback_model,
        timeout_seconds=settings.gemini_timeout_seconds,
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
    )

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json() == {"status": "ok", "db": "ok", "eval_hooks_enabled": False}

            # List & filter shipments (verifying PII masking)
            list_all = await client.get("/api/ops/shipments")
            assert list_all.status_code == 200
            assert list_all.json()["total"] == 4
            for item in list_all.json()["items"]:
                assert item["customer_masked_phone"].startswith("******")
                assert "98222" not in item["customer_masked_phone"]

            list_boat_ta = await client.get(
                "/api/ops/shipments", params={"brand_name": "boAt", "language": "ta"}
            )
            assert list_boat_ta.status_code == 200
            assert list_boat_ta.json()["total"] == 1
            assert list_boat_ta.json()["items"][0]["awb"] == awb_open

            # Detail view returns masked messages by default + timeline
            detail = await client.get(f"/api/ops/shipments/{awb_open}")
            assert detail.status_code == 200
            d_json = detail.json()
            assert d_json["messages"][0]["masked_text"] == "Vanakkam [NAME_1], order update"
            assert d_json["messages"][0]["raw_text"] is None
            assert [e["event_type"] for e in d_json["events"]] == ["CONVERSATION_STARTED"]

            # Sending OPS reply before takeover returns 409
            bad_ops_msg = await client.post(
                f"/api/ops/conversations/{c4_id}/messages",
                json={"text": "Hi, ops here"},
            )
            assert bad_ops_msg.status_code == 409

            # Takeover -> HUMAN mode suppresses bot & LLM calls
            tk = await client.post(f"/api/ops/conversations/{c4_id}/takeover")
            assert tk.status_code == 200
            assert tk.json()["handler_mode"] == "HUMAN"

            cust_during_human = await client.post(
                f"/api/chat/conversations/{c4_id}/messages",
                json={"text": "Hello anyone there?"},
            )
            assert cust_during_human.status_code == 200
            assert cust_during_human.json()["new_messages"] == []
            async with session_factory() as s_chk:
                c4_row = (
                    await s_chk.execute(select(Conversation).where(Conversation.id == c4_id))
                ).scalar_one()
                assert c4_row.total_input_tokens == 0
                assert c4_row.total_output_tokens == 0

            # Manual OPS message succeeds in HUMAN mode
            ops_msg = await client.post(
                f"/api/ops/conversations/{c4_id}/messages",
                json={"text": "Hi, this is Fatima from Dellivery Ops."},
            )
            assert ops_msg.status_code == 200
            assert ops_msg.json()["sender"] == "OPS"

            # Release back to BOT
            rel = await client.post(f"/api/ops/conversations/{c4_id}/release")
            assert rel.status_code == 200
            assert rel.json()["handler_mode"] == "BOT"

            # Timeline ordering verification
            detail_after = await client.get(f"/api/ops/shipments/{awb_open}")
            event_types = [e["event_type"] for e in detail_after.json()["events"]]
            assert event_types == [
                "CONVERSATION_STARTED",
                "HUMAN_TAKEOVER",
                "OPS_MESSAGE_SENT",
                "HUMAN_RELEASED",
            ]

            # Metrics KPI verification: 4 contacted, 2 rescued (reattempt+prepaid), 1 rto
            # rescued_pct = 50.0, rto_pct = 25.0, median_time = 120.0s, total_cost = 0.30, cost/rescued = 0.15
            metrics = await client.get("/api/ops/metrics")
            assert metrics.status_code == 200
            m = metrics.json()
            assert m["total_shipments"] == 4
            assert m["contacted"] == 4
            assert m["resolved"] == 3
            assert m["rescued_count"] == 2
            assert m["rescued_pct"] == 50.0
            assert m["rto_count"] == 1
            assert m["rto_pct"] == 25.0
            assert m["median_time_to_resolve_sec"] == 120.0
            assert abs(m["total_cost_inr"] - 0.3) < 1e-6
            assert abs(m["cost_per_rescued_inr"] - 0.15) < 1e-6
            assert m["by_failure_reason"]["ADDRESS_ISSUE"] == 1
            assert m["by_outcome_class"]["reattempt"] == 1
            assert m["by_active_language"]["ta"] == 1

            # Sync endpoint test via respx
            awb_synced = f"AWB-SYNCED-{uuid.uuid4().hex[:6]}"
            with respx.mock(base_url="https://tms.example.test", assert_all_called=True) as mock_api:
                mock_api.get("/v1/ndr", params={"status": "open", "page": "1", "per_page": "50"}).respond(
                    200,
                    json={
                        "data": [
                            {
                                "ndr_id": "NDR-SYNC-1",
                                "awb": awb_synced,
                                "brand": "Wakefit",
                                "reason_code": "COD_NOT_READY",
                                "attempt_no": 1,
                                "attempted_at": "2026-12-21T08:00:00Z",
                                "payment_mode": "COD",
                                "cod_amount": 399,
                                "customer": {"name": "Sync User", "phone": "9833300001", "preferred_language": "en"},
                                "address": {"line1": "99 Test St", "city": "Pune", "pincode": "411001"},
                            }
                        ],
                        "page": 1,
                        "per_page": 50,
                        "total": 1,
                        "next_page": None,
                    },
                )
                sync_resp = await client.post("/api/ops/sync", json={"max_pages": 1, "per_page": 50})
                assert sync_resp.status_code == 200
                assert sync_resp.json()["newly_inserted"] == 1

            # G2 Brand Config list & update endpoints
            brands_resp = await client.get("/api/ops/brands")
            assert brands_resp.status_code == 200
            brands_items = brands_resp.json()["items"]
            assert len(brands_items) >= 10
            assert any(b["brand_name"] == "boAt" for b in brands_items)

            bad_brand_put = await client.put(
                "/api/ops/brands/boAt",
                json={
                    "tone": "upbeat_helpful",
                    "allowed_actions": ["reattempt"],
                    "supported_languages": ["en"],
                    "default_language": "ta",
                },
            )
            assert bad_brand_put.status_code == 422

            orig_boat = next(b for b in brands_items if b["brand_name"] == "boAt")
            try:
                upd_resp = await client.put(
                    "/api/ops/brands/boAt",
                    json={
                        "tone": "polite_crisp",
                        "allowed_actions": ["reattempt", "address"],
                        "supported_languages": ["en", "hinglish"],
                        "default_language": "hinglish",
                    },
                )
                assert upd_resp.status_code == 200
                upd_json = upd_resp.json()
                assert upd_json["tone"] == "polite_crisp"
                assert upd_json["allowed_actions"] == ["reattempt", "address"]
                assert upd_json["supported_languages"] == ["en", "hinglish"]
                assert upd_json["default_language"] == "hinglish"
            finally:
                # Restore seeded boAt configuration
                await client.put(
                    "/api/ops/brands/boAt",
                    json={
                        "tone": orig_boat["tone"],
                        "allowed_actions": orig_boat["allowed_actions"],
                        "supported_languages": orig_boat["supported_languages"],
                        "default_language": orig_boat["default_language"],
                        "custom_rules": orig_boat["custom_rules"],
                    },
                )
    finally:
        await tms.aclose()
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))
