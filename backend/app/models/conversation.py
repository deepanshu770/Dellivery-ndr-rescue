"""Conversation, PiiVaultEntry, and Message ORM models."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.domain.enums import (
    FsmState,
    HandlerMode,
    LanguageCode,
    MessageDirection,
    MessageSender,
    OutcomeClass,
    PiiType,
    ScriptCode,
)
from app.models.pg_enums import (
    FSM_STATE_ENUM,
    HANDLER_MODE_ENUM,
    LANGUAGE_CODE_ENUM,
    MESSAGE_DIRECTION_ENUM,
    MESSAGE_SENDER_ENUM,
    OUTCOME_CLASS_ENUM,
    PII_TYPE_ENUM,
    SCRIPT_CODE_ENUM,
)

ACTIVE_FSM_STATES_SQL = (
    "fsm_state IN ('INIT', 'AWAITING_USER_REPLY', 'COLLECTING_DETAILS', 'AWAITING_CONFIRMATION')"
)


class Conversation(Base):
    """Customer NDR rescue conversation with FSM state and token/cost accounting."""

    __tablename__ = "conversations"
    __table_args__ = (
        Index(
            "uq_conversations_active_tenant_awb",
            "tenant_key_hash",
            "awb",
            unique=True,
            postgresql_where=text(ACTIVE_FSM_STATES_SQL),
        ),
        Index("ix_conversations_tenant_fsm_state", "tenant_key_hash", "fsm_state"),
        Index("ix_conversations_shipment_id", "shipment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_key_hash: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("tenants.tenant_key_hash", ondelete="CASCADE"),
        nullable=False,
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("shipments.id", ondelete="CASCADE"),
        nullable=False,
    )
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    fsm_state: Mapped[FsmState] = mapped_column(
        FSM_STATE_ENUM,
        nullable=False,
        default=FsmState.INIT,
        server_default=text("'INIT'"),
    )
    outcome_class: Mapped[OutcomeClass | None] = mapped_column(OUTCOME_CLASS_ENUM, nullable=True)
    handler_mode: Mapped[HandlerMode] = mapped_column(
        HANDLER_MODE_ENUM,
        nullable=False,
        default=HandlerMode.BOT,
        server_default=text("'BOT'"),
    )
    active_language: Mapped[LanguageCode] = mapped_column(
        LANGUAGE_CODE_ENUM,
        nullable=False,
        default=LanguageCode.EN,
        server_default=text("'en'"),
    )
    active_script: Mapped[ScriptCode] = mapped_column(
        SCRIPT_CODE_ENUM,
        nullable=False,
        default=ScriptCode.LATIN,
        server_default=text("'latin'"),
    )
    pending_action: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    turn_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    reminder_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    opted_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_input_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    total_output_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    estimated_cost_inr: Mapped[Decimal] = mapped_column(
        Numeric(10, 4),
        nullable=False,
        default=Decimal("0.0000"),
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class PiiVaultEntry(Base):
    """Local-only PII tokenization mapping so raw PII never reaches external LLM logs."""

    __tablename__ = "pii_vault"
    __table_args__ = (
        UniqueConstraint("conversation_id", "token", name="uq_pii_vault_conv_token"),
        UniqueConstraint(
            "conversation_id",
            "pii_type",
            "raw_value",
            name="uq_pii_vault_conv_type_raw",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    token: Mapped[str] = mapped_column(String(32), nullable=False)
    pii_type: Mapped[PiiType] = mapped_column(PII_TYPE_ENUM, nullable=False)
    raw_value: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Message(Base):
    """Inbound/outbound conversation turn storing both raw and PII-masked text."""

    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_created", "conversation_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    direction: Mapped[MessageDirection] = mapped_column(MESSAGE_DIRECTION_ENUM, nullable=False)
    sender: Mapped[MessageSender] = mapped_column(MESSAGE_SENDER_ENUM, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    masked_text: Mapped[str] = mapped_column(Text, nullable=False)
    detected_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    detected_script: Mapped[str | None] = mapped_column(String(16), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
