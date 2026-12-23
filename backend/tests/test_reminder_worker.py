"""Integration tests for M3 single-reminder and no-reply escalation worker."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.domain.enums import (
    FailureReason,
    FsmState,
    HandlerMode,
    LanguageCode,
    MessageDirection,
    MessageSender,
    OutcomeClass,
    ScriptCode,
)
from app.models.conversation import Conversation, Message
from app.models.ledger import ShipmentEvent
from app.models.shipment import Shipment
from app.workers.reminder_worker import run_reminder_sweep
from scripts.seed_brands import seed_brands


def _make_ship(t_hash: str, awb: str) -> Shipment:
    return Shipment(
        tenant_key_hash=t_hash,
        awb=awb,
        ndr_id=f"NDR-{awb}",
        attempt_no=1,
        failure_reason=FailureReason.CUSTOMER_NOT_REACHABLE,
        cod_amount=799,
        ndr_created_at=datetime.now(UTC),
        brand_name="boAt",
        preferred_language="en",
        original_address="10 MG Road",
        original_pincode="560038",
        customer_name="Reminder Test",
        customer_phone="9844400001",
        raw_ndr_snapshot={"awb": awb},
    )


async def test_reminder_worker_sends_strictly_one_reminder_and_escalates(
    db_engine,
    tenant_hash: str,
) -> None:
    _, session_factory = db_engine
    await seed_brands(session_factory)
    t0 = datetime.now(UTC)

    async with session_factory() as session:
        async with session.begin():
            s_due = _make_ship(tenant_hash, f"AWB-REM-DUE-{uuid.uuid4().hex[:6]}")
            s_replied = _make_ship(tenant_hash, f"AWB-REM-REP-{uuid.uuid4().hex[:6]}")
            s_human = _make_ship(tenant_hash, f"AWB-REM-HUM-{uuid.uuid4().hex[:6]}")
            s_closed = _make_ship(tenant_hash, f"AWB-REM-CLS-{uuid.uuid4().hex[:6]}")
            s_optout = _make_ship(tenant_hash, f"AWB-REM-OPT-{uuid.uuid4().hex[:6]}")
            s_resolved = _make_ship(tenant_hash, f"AWB-REM-RES-{uuid.uuid4().hex[:6]}")
            session.add_all([s_due, s_replied, s_human, s_closed, s_optout, s_resolved])
            await session.flush()

            c_due = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s_due.id,
                awb=s_due.awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
                handler_mode=HandlerMode.BOT,
                active_language=LanguageCode.EN,
                active_script=ScriptCode.LATIN,
                created_at=t0,
                updated_at=t0,
            )
            c_replied = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s_replied.id,
                awb=s_replied.awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
                handler_mode=HandlerMode.BOT,
                active_language=LanguageCode.HI,
                active_script=ScriptCode.DEVANAGARI,
                created_at=t0,
                updated_at=t0,
            )
            c_human = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s_human.id,
                awb=s_human.awb,
                fsm_state=FsmState.AWAITING_USER_REPLY,
                handler_mode=HandlerMode.HUMAN,
                created_at=t0,
                updated_at=t0,
            )
            c_closed = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s_closed.id,
                awb=s_closed.awb,
                fsm_state=FsmState.CLOSED_ABUSE,
                outcome_class=OutcomeClass.CLOSE_POLITELY,
                handler_mode=HandlerMode.BOT,
                created_at=t0,
                updated_at=t0,
            )
            c_optout = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s_optout.id,
                awb=s_optout.awb,
                fsm_state=FsmState.CLOSED_OPT_OUT,
                outcome_class=OutcomeClass.OPT_OUT,
                handler_mode=HandlerMode.BOT,
                created_at=t0,
                updated_at=t0,
            )
            c_resolved = Conversation(
                tenant_key_hash=tenant_hash,
                shipment_id=s_resolved.id,
                awb=s_resolved.awb,
                fsm_state=FsmState.RESOLVED_REATTEMPT,
                outcome_class=OutcomeClass.REATTEMPT,
                handler_mode=HandlerMode.BOT,
                created_at=t0,
                updated_at=t0,
            )
            session.add_all([c_due, c_replied, c_human, c_closed, c_optout, c_resolved])
            await session.flush()

            for c in (c_due, c_replied, c_human, c_closed, c_optout, c_resolved):
                session.add(
                    Message(
                        conversation_id=c.id,
                        direction=MessageDirection.OUTBOUND,
                        sender=MessageSender.BOT,
                        raw_text="Opening",
                        masked_text="Opening",
                        created_at=t0,
                    )
                )

            due_id = c_due.id
            replied_id = c_replied.id

    # Before inactivity_minutes (t0 + 10m): 0 reminders
    async with session_factory() as session:
        early = await run_reminder_sweep(
            session,
            now_utc=t0 + timedelta(minutes=10),
            inactivity_minutes=30,
            escalation_minutes=90,
            tenant_key_hash=tenant_hash,
        )
        assert early.reminders_sent == 0
        assert early.escalated_count == 0

    # After inactivity_minutes (t0 + 35m): strictly 1 reminder to c_due and c_replied, skipping HUMAN/CLOSED/OPT_OUT/RESOLVED
    t_remind = t0 + timedelta(minutes=35)
    async with session_factory() as session:
        pass1 = await run_reminder_sweep(
            session,
            now_utc=t_remind,
            inactivity_minutes=30,
            escalation_minutes=90,
            tenant_key_hash=tenant_hash,
        )
        assert pass1.reminders_sent == 2
        assert set(pass1.reminder_conversation_ids) == {due_id, replied_id}
        assert pass1.escalated_count == 0

    # Repeat sweep at t0 + 50m must NEVER send a 2nd reminder and must not escalate yet
    async with session_factory() as session:
        repeat = await run_reminder_sweep(
            session,
            now_utc=t0 + timedelta(minutes=50),
            inactivity_minutes=30,
            escalation_minutes=90,
            tenant_key_hash=tenant_hash,
        )
        assert repeat.reminders_sent == 0
        assert repeat.escalated_count == 0

    # Customer replies on c_replied after reminder -> must cancel escalation on c_replied
    async with session_factory() as session:
        async with session.begin():
            session.add(
                Message(
                    conversation_id=replied_id,
                    direction=MessageDirection.INBOUND,
                    sender=MessageSender.CUSTOMER,
                    raw_text="कल सुबह",
                    masked_text="कल सुबह",
                    created_at=t_remind + timedelta(minutes=5),
                )
            )

    # After escalation_minutes post-reminder (t_remind + 95m): escalates ONLY c_due
    t_esc = t_remind + timedelta(minutes=95)
    async with session_factory() as session:
        pass2 = await run_reminder_sweep(
            session,
            now_utc=t_esc,
            inactivity_minutes=30,
            escalation_minutes=90,
            tenant_key_hash=tenant_hash,
        )
        assert pass2.reminders_sent == 0
        assert pass2.escalated_count == 1
        assert pass2.escalated_conversation_ids == [due_id]

    async with session_factory() as session:
        due_conv = await session.get(Conversation, due_id)
        rep_conv = await session.get(Conversation, replied_id)
        assert due_conv is not None and rep_conv is not None
        assert due_conv.fsm_state == FsmState.ESCALATED_NO_REPLY
        assert due_conv.outcome_class == OutcomeClass.NO_REPLY
        assert due_conv.resolved_at == t_esc
        assert rep_conv.fsm_state == FsmState.AWAITING_USER_REPLY

        due_msgs = (
            await session.execute(
                select(Message).where(
                    Message.conversation_id == due_id,
                    Message.direction == MessageDirection.OUTBOUND,
                )
            )
        ).scalars().all()
        assert len(due_msgs) == 2  # 1 opening + strictly 1 reminder

        events = (
            await session.execute(
                select(ShipmentEvent)
                .where(ShipmentEvent.conversation_id == due_id)
                .order_by(ShipmentEvent.id.asc())
            )
        ).scalars().all()
        assert [e.event_type for e in events] == ["REMINDER_SENT", "ESCALATED"]
