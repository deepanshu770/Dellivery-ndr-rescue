"""WhatsApp Simulator REST API endpoints for Step 6 interactive UI."""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.orchestrator import ConversationOrchestrator
from app.api.deps import (
    get_db,
    get_key_vault,
    get_orchestrator,
    resolve_ops_tenant_hash,
    resolve_ops_tms_api_key,
)
from app.core.key_vault import TenantKeyVault
from app.domain.enums import (
    EventActor,
    FsmState,
    HandlerMode,
    LanguageCode,
    MessageDirection,
    MessageSender,
    OutcomeClass,
)
from app.integrations.tms.errors import TMSNotFoundError
from app.models.conversation import Conversation, Message
from app.models.ledger import ShipmentEvent

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatStartRequest(BaseModel):
    awb: str = Field(min_length=1, max_length=64)


class ChatMessageItem(BaseModel):
    id: str
    direction: MessageDirection
    sender: MessageSender
    text: str
    masked_text: str
    created_at: datetime


class ChatEventItem(BaseModel):
    id: int
    event_type: str
    actor: EventActor
    summary_masked: str
    metadata_masked: dict[str, Any]
    created_at: datetime


class ChatStartResponse(BaseModel):
    conversation_id: str
    awb: str
    fsm_state: FsmState
    outcome_class: OutcomeClass | None
    handler_mode: HandlerMode
    active_language: LanguageCode
    active_script: str
    created: bool
    messages: list[ChatMessageItem]
    events: list[ChatEventItem]


class ChatSendMessageRequest(BaseModel):
    text: str


class ChatOutboundText(BaseModel):
    text: str


class ChatSendMessageResponse(BaseModel):
    conversation_id: str
    awb: str
    fsm_state: FsmState
    outcome_class: OutcomeClass | None
    handler_mode: HandlerMode
    active_language: LanguageCode
    active_script: str
    new_messages: list[ChatOutboundText]
    messages: list[ChatMessageItem]
    events: list[ChatEventItem]


async def _load_messages_and_events(
    session: AsyncSession,
    tenant_hash: str,
    conversation_id: uuid.UUID,
    shipment_id: uuid.UUID,
) -> tuple[list[ChatMessageItem], list[ChatEventItem]]:
    msgs = (
        await session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc(), Message.id.asc())
        )
    ).scalars().all()
    events = (
        await session.execute(
            select(ShipmentEvent)
            .where(
                ShipmentEvent.tenant_key_hash == tenant_hash,
                ShipmentEvent.shipment_id == shipment_id,
            )
            .order_by(ShipmentEvent.id.asc())
        )
    ).scalars().all()

    return (
        [
            ChatMessageItem(
                id=str(m.id),
                direction=m.direction,
                sender=m.sender,
                text=m.raw_text,
                masked_text=m.masked_text,
                created_at=m.created_at,
            )
            for m in msgs
        ],
        [
            ChatEventItem(
                id=ev.id,
                event_type=ev.event_type,
                actor=ev.actor,
                summary_masked=ev.summary_masked,
                metadata_masked=dict(ev.metadata_masked or {}),
                created_at=ev.created_at,
            )
            for ev in events
        ],
    )


@router.post("/conversations", response_model=ChatStartResponse)
async def chat_start_conversation(
    payload: ChatStartRequest,
    tms_api_key: str = Depends(resolve_ops_tms_api_key),
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
    key_vault: TenantKeyVault = Depends(get_key_vault),
    orchestrator: ConversationOrchestrator = Depends(get_orchestrator),
) -> ChatStartResponse:
    """Start or resume an interactive simulator conversation for an AWB."""
    try:
        async with session.begin():
            await key_vault.store_key(session, tms_api_key, persist=True)
            result = await orchestrator.start_conversation(session, tms_api_key, payload.awb)
            conv = await session.get(Conversation, result.conversation_id)
            assert conv is not None
            msgs, events = await _load_messages_and_events(
                session, tenant_hash, conv.id, conv.shipment_id
            )
    except TMSNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found") from exc

    return ChatStartResponse(
        conversation_id=str(conv.id),
        awb=conv.awb,
        fsm_state=conv.fsm_state,
        outcome_class=conv.outcome_class,
        handler_mode=conv.handler_mode,
        active_language=conv.active_language,
        active_script=conv.active_script.value,
        created=result.created,
        messages=msgs,
        events=events,
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=ChatSendMessageResponse,
)
async def chat_send_message(
    conversation_id: uuid.UUID,
    payload: ChatSendMessageRequest,
    tms_api_key: str = Depends(resolve_ops_tms_api_key),
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
    orchestrator: ConversationOrchestrator = Depends(get_orchestrator),
) -> ChatSendMessageResponse:
    """Send a simulated customer message and return bot replies, FSM state, and timeline."""
    async with session.begin():
        conv = (
            await session.execute(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.tenant_key_hash == tenant_hash,
                )
            )
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )

    result = await orchestrator.handle_customer_message(
        session,
        tms_api_key,
        conversation_id,
        payload.text,
    )

    async with session.begin():
        conv_after = await session.get(Conversation, conversation_id)
        assert conv_after is not None
        msgs, events = await _load_messages_and_events(
            session, tenant_hash, conv_after.id, conv_after.shipment_id
        )

    return ChatSendMessageResponse(
        conversation_id=str(conv_after.id),
        awb=conv_after.awb,
        fsm_state=conv_after.fsm_state,
        outcome_class=conv_after.outcome_class,
        handler_mode=conv_after.handler_mode,
        active_language=conv_after.active_language,
        active_script=conv_after.active_script.value,
        new_messages=[ChatOutboundText(text=r) for r in result.outbound_replies],
        messages=msgs,
        events=events,
    )
