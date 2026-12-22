"""PostgreSQL 16 integration tests for schema constraints, locking, reminders, and PII audit."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.security import PiiViolationError, hash_tenant_key
from app.domain.enums import (
    EventActor,
    FailureReason,
    FsmState,
    HandlerMode,
    TmsActionType,
)
from app.models.conversation import Conversation
from app.models.ledger import ShipmentEvent, TmsMutation
from app.models.shipment import Shipment
from app.models.tenant import BrandConfig, Tenant
from app.repositories.conversation_repo import (
    claim_reminder_candidates,
    lock_conversation_for_update,
    record_shipment_event,
)
from scripts.seed_brands import BRAND_SEED_DATA, seed_brands


def _make_shipment(tenant_hash: str, awb: str, ndr_id: str) -> Shipment:
    return Shipment(
        tenant_key_hash=tenant_hash,
        awb=awb,
        ndr_id=ndr_id,
        attempt_no=1,
        failure_reason=FailureReason.CUSTOMER_NOT_REACHABLE,
        cod_amount=899,
        ndr_created_at=datetime.now(UTC),
        brand_name="boAt",
        preferred_language="en",
        original_address="12 MG Road, Bengaluru",
        original_pincode="560038",
        customer_name="Test Buyer",
        customer_phone="90000" + "00001",
        raw_ndr_snapshot={"awb": awb, "ndr_id": ndr_id},
    )


async def test_seed_brands_is_idempotent(db_engine) -> None:
    _, session_factory = db_engine
    count1 = await seed_brands()
    count2 = await seed_brands()
    assert count1 == count2 == len(BRAND_SEED_DATA) == 10

    async with session_factory() as session:
        total = await session.scalar(select(func.count()).select_from(BrandConfig))
        assert total == 10


async def test_partial_unique_active_conversation_constraint(db_engine, tenant_hash: str) -> None:
    _, session_factory = db_engine
    awb = f"AWB-{uuid.uuid4().hex[:8]}"

    async with session_factory() as session:
        async with session.begin():
            shipment = _make_shipment(tenant_hash, awb, "NDR-1")
            session.add(shipment)
            await session.flush()
            shipment_id = shipment.id
            conv1 = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=shipment_id,
                awb=awb,
                fsm_state=FsmState.INIT,
            )
            session.add(conv1)
            await session.flush()
            conv1_id = conv1.id

    # Second active conversation for same (tenant_key_hash, awb) must fail
    with pytest.raises(IntegrityError):
        async with session_factory() as session:
            async with session.begin():
                session.add(
                    Conversation(
                        tenant_key_hash=tenant_hash,
                        shipment_id=shipment_id,
                        awb=awb,
                        fsm_state=FsmState.AWAITING_USER_REPLY,
                    )
                )

    # Resolve first conversation -> second active conversation is now allowed
    async with session_factory() as session:
        async with session.begin():
            c1 = await session.get(Conversation, conv1_id)
            assert c1 is not None
            c1.fsm_state = FsmState.RESOLVED_REATTEMPT

    async with session_factory() as session:
        async with session.begin():
            conv2 = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=shipment_id,
                awb=awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
            )
            session.add(conv2)
            await session.flush()
            assert conv2.id != conv1_id


async def test_lock_conversation_for_update_contends_across_sessions(
    db_engine,
    tenant_hash: str,
) -> None:
    _, session_factory = db_engine
    awb = f"AWB-{uuid.uuid4().hex[:8]}"

    async with session_factory() as session:
        async with session.begin():
            shipment = _make_shipment(tenant_hash, awb, "NDR-LOCK")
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
            conv_id = conv.id

    # Session 1 holds FOR UPDATE lock while Session 2 times out waiting on it
    async with session_factory() as s1:
        async with s1.begin():
            locked = await lock_conversation_for_update(
                s1, tenant_key_hash=tenant_hash, conversation_id=conv_id
            )
            assert locked is not None

            with pytest.raises(DBAPIError):
                async with session_factory() as s2:
                    async with s2.begin():
                        await s2.execute(text("SET LOCAL lock_timeout = '100ms'"))
                        await lock_conversation_for_update(
                            s2, tenant_key_hash=tenant_hash, conversation_id=conv_id
                        )


async def test_claim_reminder_candidates_skips_locked_and_ineligible_rows(
    db_engine,
    tenant_hash: str,
) -> None:
    _, session_factory = db_engine
    now = datetime.now(UTC)

    async with session_factory() as session:
        async with session.begin():
            s1 = _make_shipment(tenant_hash, f"AWB-{uuid.uuid4().hex[:8]}", "NDR-C1")
            s2 = _make_shipment(tenant_hash, f"AWB-{uuid.uuid4().hex[:8]}", "NDR-C2")
            s3 = _make_shipment(tenant_hash, f"AWB-{uuid.uuid4().hex[:8]}", "NDR-C3")
            s4 = _make_shipment(tenant_hash, f"AWB-{uuid.uuid4().hex[:8]}", "NDR-C4")
            session.add_all([s1, s2, s3, s4])
            await session.flush()

            c_eligible_1 = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s1.id,
                awb=s1.awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
                handler_mode=HandlerMode.BOT,
                reminder_sent_at=None,
            )
            c_eligible_2 = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s2.id,
                awb=s2.awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
                handler_mode=HandlerMode.BOT,
                reminder_sent_at=None,
            )
            c_human = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s3.id,
                awb=s3.awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
                handler_mode=HandlerMode.HUMAN,
                reminder_sent_at=None,
            )
            c_reminded = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s4.id,
                awb=s4.awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
                handler_mode=HandlerMode.BOT,
                reminder_sent_at=now - timedelta(minutes=10),
            )
            session.add_all([c_eligible_1, c_eligible_2, c_human, c_reminded])
            await session.flush()
            id1, id2 = c_eligible_1.id, c_eligible_2.id

    async with session_factory() as s_worker1:
        async with s_worker1.begin():
            first_claim = await claim_reminder_candidates(
                s_worker1, tenant_key_hash=tenant_hash, limit=1
            )
            assert len(first_claim) == 1
            assert first_claim[0].id in {id1, id2}

            async with session_factory() as s_worker2:
                async with s_worker2.begin():
                    second_claim = await claim_reminder_candidates(
                        s_worker2, tenant_key_hash=tenant_hash, limit=10
                    )
                    assert len(second_claim) == 1
                    assert second_claim[0].id in {id1, id2}
                    assert second_claim[0].id != first_claim[0].id


async def test_record_shipment_event_enforces_strict_pii_hygiene(
    db_engine,
    tenant_hash: str,
) -> None:
    _, session_factory = db_engine
    awb = f"AWB-{uuid.uuid4().hex[:8]}"

    async with session_factory() as session:
        async with session.begin():
            shipment = _make_shipment(tenant_hash, awb, "NDR-EVT")
            session.add(shipment)
            await session.flush()

            evt = await record_shipment_event(
                session,
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                awb=awb,
                event_type="REATTEMPT_REQUESTED",
                actor=EventActor.BOT,
                summary_masked="Scheduled reattempt for [PHONE_1] on 2026-12-26 (evening)",
                metadata_masked={"slot": "evening", "date": "2026-12-26"},
            )
            assert evt.id > 0

            with pytest.raises(PiiViolationError):
                await record_shipment_event(
                    session,
                    tenant_key_hash=tenant_hash,
                    shipment_id=shipment.id,
                    awb=awb,
                    event_type="LEAK_TEST",
                    actor=EventActor.BOT,
                    summary_masked="Call customer on " + "9" + "0" * 9,
                )

            with pytest.raises(PiiViolationError):
                await record_shipment_event(
                    session,
                    tenant_key_hash=tenant_hash,
                    shipment_id=shipment.id,
                    awb=awb,
                    event_type="LEAK_TEST_KEY",
                    actor=EventActor.BOT,
                    summary_masked="Safe summary",
                    metadata_masked={"customer_phone": "[REDACTED]"},
                )

            # Confirm valid event persisted and no invalid event leaked
            count = await session.scalar(
                select(func.count())
                .select_from(ShipmentEvent)
                .where(ShipmentEvent.tenant_key_hash == tenant_hash, ShipmentEvent.awb == awb)
            )
            assert count == 1


async def test_tms_mutation_unique_idempotency_key_constraint(
    db_engine,
    tenant_hash: str,
) -> None:
    _, session_factory = db_engine
    awb = f"AWB-{uuid.uuid4().hex[:8]}"
    dup_key = hash_tenant_key(f"idem-{uuid.uuid4()}")

    async with session_factory() as session:
        async with session.begin():
            shipment = _make_shipment(tenant_hash, awb, "NDR-MUT")
            session.add(shipment)
            await session.flush()
            shipment_id = shipment.id
            session.add(
                TmsMutation(
                    tenant_key_hash=tenant_hash,
                    shipment_id=shipment_id,
                    awb=awb,
                    ndr_id="NDR-MUT",
                    action_type=TmsActionType.REATTEMPT,
                    canonical_payload={"date": "2026-12-26", "slot": "evening", "note": ""},
                    idempotency_key=dup_key,
                )
            )

    with pytest.raises(IntegrityError):
        async with session_factory() as session:
            async with session.begin():
                session.add(
                    TmsMutation(
                        tenant_key_hash=tenant_hash,
                        shipment_id=shipment_id,
                        awb=awb,
                        ndr_id="NDR-MUT",
                        action_type=TmsActionType.REATTEMPT,
                        canonical_payload={"date": "2026-12-26", "slot": "evening", "note": ""},
                        idempotency_key=dup_key,
                    )
                )
