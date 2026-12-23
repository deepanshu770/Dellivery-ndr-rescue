"""Crash-safe single-reminder and no-reply escalation background worker (M3)."""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.pii_vault import get_vault_mapping, rehydrate_from_mapping
from app.agent.templates import brand_context_from_model, render_no_reply_reminder
from app.core.config import Settings
from app.core.logging import get_logger
from app.domain.enums import (
    EventActor,
    MessageDirection,
    MessageSender,
    OutcomeClass,
)
from app.domain.fsm import evaluate_outcome
from app.models.conversation import Message
from app.models.shipment import Shipment
from app.models.tenant import BrandConfig
from app.repositories.conversation_repo import (
    claim_escalation_candidates,
    claim_reminder_candidates,
    record_shipment_event,
)

logger = get_logger(__name__)


@dataclass(frozen=True)
class ReminderSweepResult:
    """Summary of a two-pass reminder + escalation sweep."""

    reminders_sent: int
    escalated_count: int
    reminder_conversation_ids: list[uuid.UUID] = field(default_factory=list)
    escalated_conversation_ids: list[uuid.UUID] = field(default_factory=list)


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(UTC)
    return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


async def run_reminder_sweep(
    session: AsyncSession,
    now_utc: datetime | None = None,
    inactivity_minutes: int = 30,
    escalation_minutes: int = 90,
    limit: int = 50,
    *,
    tenant_key_hash: str | None = None,
) -> ReminderSweepResult:
    """Run Pass 1 (send strictly 1 reminder) and Pass 2 (escalate unresponsive chats)."""
    effective_now = _ensure_utc(now_utc)
    inactivity_cutoff = effective_now - timedelta(minutes=max(0, inactivity_minutes))
    escalation_cutoff = effective_now - timedelta(minutes=max(0, escalation_minutes))

    async def _impl() -> ReminderSweepResult:
        reminder_ids: list[uuid.UUID] = []
        escalated_ids: list[uuid.UUID] = []

        # Pass 1: Send strictly 1 reminder to inactive non-terminal BOT conversations.
        due_reminders = await claim_reminder_candidates(
            session,
            tenant_key_hash=tenant_key_hash,
            stale_before=inactivity_cutoff,
            limit=limit,
        )
        for conv in due_reminders:
            shipment = await session.get(Shipment, conv.shipment_id)
            if shipment is None:
                continue
            brand_cfg = (
                await session.execute(
                    select(BrandConfig).where(BrandConfig.brand_name == shipment.brand_name)
                )
            ).scalar_one_or_none()
            brand_ctx = brand_context_from_model(brand_cfg, shipment.brand_name)

            decision = evaluate_outcome(
                conv.fsm_state,
                OutcomeClass.NO_REPLY,
                reminder_sent=False,
            )
            conv.reminder_sent_at = effective_now
            conv.fsm_state = decision.next_state

            reminder_masked = render_no_reply_reminder(
                conv.active_language, brand_ctx, conv.awb
            )
            vault_map = await get_vault_mapping(session, conv.id)
            reminder_raw = rehydrate_from_mapping(reminder_masked, vault_map)

            session.add(
                Message(
                    conversation_id=conv.id,
                    direction=MessageDirection.OUTBOUND,
                    sender=MessageSender.BOT,
                    raw_text=reminder_raw,
                    masked_text=reminder_masked,
                    detected_language=conv.active_language.value,
                    detected_script=conv.active_script.value,
                    created_at=effective_now,
                )
            )
            await record_shipment_event(
                session,
                tenant_key_hash=conv.tenant_key_hash,
                shipment_id=shipment.id,
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="REMINDER_SENT",
                actor=EventActor.BOT,
                summary_masked=f"Sent single no-reply reminder for {conv.awb}",
                metadata_masked={
                    "language": conv.active_language.value,
                    "inactivity_minutes": inactivity_minutes,
                },
            )
            reminder_ids.append(conv.id)

        # Pass 2: Escalate still-unresponsive BOT conversations (0 TMS writes).
        due_escalations = await claim_escalation_candidates(
            session,
            reminder_before=escalation_cutoff,
            tenant_key_hash=tenant_key_hash,
            limit=limit,
        )
        for conv in due_escalations:
            decision = evaluate_outcome(
                conv.fsm_state,
                OutcomeClass.NO_REPLY,
                reminder_sent=True,
            )
            conv.fsm_state = decision.next_state
            conv.outcome_class = decision.outcome_class
            conv.pending_action = None
            conv.resolved_at = effective_now

            await record_shipment_event(
                session,
                tenant_key_hash=conv.tenant_key_hash,
                shipment_id=conv.shipment_id,
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="ESCALATED",
                actor=EventActor.SYSTEM,
                summary_masked=f"Escalated {conv.awb} to Ops after no reply post-reminder",
                metadata_masked={
                    "outcome_class": OutcomeClass.NO_REPLY.value,
                    "escalation_minutes": escalation_minutes,
                },
            )
            escalated_ids.append(conv.id)

        await session.flush()
        return ReminderSweepResult(
            reminders_sent=len(reminder_ids),
            escalated_count=len(escalated_ids),
            reminder_conversation_ids=reminder_ids,
            escalated_conversation_ids=escalated_ids,
        )

    if session.in_transaction():
        return await _impl()
    async with session.begin():
        return await _impl()


async def reminder_loop(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stop_event: asyncio.Event,
) -> None:
    """Periodic background reminder sweep stopped cleanly via stop_event."""
    interval = max(1, int(settings.reminder_sweep_interval_seconds))
    while not stop_event.is_set():
        try:
            async with session_factory() as session:
                res = await run_reminder_sweep(
                    session,
                    now_utc=datetime.now(UTC),
                    inactivity_minutes=settings.reminder_inactivity_minutes,
                    escalation_minutes=settings.reminder_escalation_minutes,
                )
                if res.reminders_sent or res.escalated_count:
                    logger.info(
                        "Reminder sweep processed",
                        extra={
                            "reminders_sent": res.reminders_sent,
                            "escalated_count": res.escalated_count,
                        },
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Reminder sweep iteration failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            continue
