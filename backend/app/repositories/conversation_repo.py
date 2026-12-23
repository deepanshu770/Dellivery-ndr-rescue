"""Transactional repository helpers for conversation locking, audit events, and reminders."""

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import assert_pii_free
from app.domain.enums import EventActor, HandlerMode, MessageDirection
from app.domain.fsm import NON_TERMINAL_STATES
from app.models.conversation import Conversation, Message
from app.models.ledger import ShipmentEvent


async def lock_conversation_for_update(
    session: AsyncSession,
    *,
    tenant_key_hash: str,
    conversation_id: uuid.UUID,
) -> Conversation | None:
    """Acquire a PostgreSQL row lock (SELECT ... FOR UPDATE) scoped by tenant."""
    stmt = (
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.tenant_key_hash == tenant_key_hash,
        )
        .with_for_update()
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def record_shipment_event(
    session: AsyncSession,
    *,
    tenant_key_hash: str,
    shipment_id: uuid.UUID,
    awb: str,
    event_type: str,
    actor: EventActor,
    summary_masked: str,
    metadata_masked: Mapping[str, Any] | None = None,
    conversation_id: uuid.UUID | None = None,
) -> ShipmentEvent:
    """Append a strictly PII-free event to shipment_events inside the active transaction."""
    metadata_dict = dict(metadata_masked or {})
    assert_pii_free(summary_masked, metadata_dict)

    event = ShipmentEvent(
        tenant_key_hash=tenant_key_hash,
        shipment_id=shipment_id,
        conversation_id=conversation_id,
        awb=awb,
        event_type=event_type,
        actor=actor,
        summary_masked=summary_masked,
        metadata_masked=metadata_dict,
    )
    session.add(event)
    await session.flush()
    return event


async def claim_reminder_candidates(
    session: AsyncSession,
    *,
    tenant_key_hash: str | None = None,
    stale_before: datetime | None = None,
    limit: int = 50,
) -> list[Conversation]:
    """Claim non-terminal BOT conversations with no reminder sent yet using SKIP LOCKED."""
    stmt = select(Conversation).where(
        Conversation.fsm_state.in_(tuple(NON_TERMINAL_STATES)),
        Conversation.handler_mode == HandlerMode.BOT,
        Conversation.reminder_sent_at.is_(None),
    )
    if tenant_key_hash is not None:
        stmt = stmt.where(Conversation.tenant_key_hash == tenant_key_hash)
    if stale_before is not None:
        last_outbound_subq = (
            select(func.max(Message.created_at))
            .where(
                Message.conversation_id == Conversation.id,
                Message.direction == MessageDirection.OUTBOUND,
            )
            .scalar_subquery()
        )
        stmt = stmt.where(func.coalesce(last_outbound_subq, Conversation.updated_at) <= stale_before)

    stmt = (
        stmt.order_by(Conversation.created_at.asc(), Conversation.id.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def claim_escalation_candidates(
    session: AsyncSession,
    *,
    reminder_before: datetime,
    tenant_key_hash: str | None = None,
    limit: int = 50,
) -> list[Conversation]:
    """Claim open BOT conversations reminded before cutoff with no subsequent inbound reply."""
    inbound_after_reminder = exists(
        select(1).where(
            Message.conversation_id == Conversation.id,
            Message.direction == MessageDirection.INBOUND,
            Message.created_at > Conversation.reminder_sent_at,
        )
    )
    stmt = select(Conversation).where(
        Conversation.fsm_state.in_(tuple(NON_TERMINAL_STATES)),
        Conversation.handler_mode == HandlerMode.BOT,
        Conversation.reminder_sent_at.is_not(None),
        Conversation.reminder_sent_at <= reminder_before,
        ~inbound_after_reminder,
    )
    if tenant_key_hash is not None:
        stmt = stmt.where(Conversation.tenant_key_hash == tenant_key_hash)

    stmt = (
        stmt.order_by(Conversation.reminder_sent_at.asc(), Conversation.id.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())
