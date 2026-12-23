"""ENABLE_EVAL_HOOKS-gated synchronous evaluation API routes."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.orchestrator import ConversationOrchestrator
from app.api.deps import (
    get_db,
    get_key_vault,
    get_orchestrator,
    require_eval_hooks_enabled,
)
from app.core.key_vault import TenantKeyVault
from app.core.logging import get_logger
from app.integrations.tms.errors import TMSAuthError, TMSNotFoundError
from app.models.conversation import Conversation

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/eval",
    tags=["eval"],
    dependencies=[Depends(require_eval_hooks_enabled)],
)


class EvalStartConversationRequest(BaseModel):
    """Exact request contract for POST /api/eval/conversations."""

    awb: str = Field(min_length=1, max_length=64)
    tms_api_key: str = Field(min_length=1)


class EvalMessageOut(BaseModel):
    """Exact outbound message item contract for /api/eval/*."""

    text: str


class EvalStartConversationResponse(BaseModel):
    """Exact response contract for POST /api/eval/conversations."""

    conversation_id: str
    messages: list[EvalMessageOut]


class EvalSendMessageRequest(BaseModel):
    """Exact request contract for POST /api/eval/conversations/{id}/messages."""

    text: str


class EvalSendMessageResponse(BaseModel):
    """Exact response contract for POST /api/eval/conversations/{id}/messages."""

    messages: list[EvalMessageOut]


@router.post("/conversations", response_model=EvalStartConversationResponse)
async def eval_start_conversation(
    payload: EvalStartConversationRequest,
    session: AsyncSession = Depends(get_db),
    key_vault: TenantKeyVault = Depends(get_key_vault),
    orchestrator: ConversationOrchestrator = Depends(get_orchestrator),
) -> EvalStartConversationResponse:
    """Start or resume an active eval conversation and return opening message(s)."""
    try:
        async with session.begin():
            await key_vault.store_key(session, payload.tms_api_key, persist=True)
            result = await orchestrator.start_conversation(
                session,
                payload.tms_api_key,
                payload.awb,
            )
    except TMSNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found") from exc
    except TMSAuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="TMS authentication failed") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    messages = [EvalMessageOut(text=result.opening_message)] if result.opening_message else []
    return EvalStartConversationResponse(
        conversation_id=str(result.conversation_id),
        messages=messages,
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=EvalSendMessageResponse,
)
async def eval_send_message(
    conversation_id: uuid.UUID,
    payload: EvalSendMessageRequest,
    session: AsyncSession = Depends(get_db),
    key_vault: TenantKeyVault = Depends(get_key_vault),
    orchestrator: ConversationOrchestrator = Depends(get_orchestrator),
) -> EvalSendMessageResponse:
    """Synchronously run extraction, FSM transitions, and TMS write-back for one turn."""
    async with session.begin():
        conv = (
            await session.execute(
                select(Conversation).where(Conversation.id == conversation_id)
            )
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        tms_api_key = await key_vault.resolve_key(session, conv.tenant_key_hash)
        if tms_api_key is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tenant credentials unavailable",
            )

    # session.in_transaction() is False here so orchestrator releases Phase 1 DB locks across LLM calls.
    try:
        result = await orchestrator.handle_customer_message(
            session,
            tms_api_key,
            conversation_id,
            payload.text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found") from exc

    return EvalSendMessageResponse(
        messages=[EvalMessageOut(text=reply) for reply in result.outbound_replies]
    )
