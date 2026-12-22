"""Write-ahead TmsMutation ledger and append-only PII-free ShipmentEvent timeline."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.domain.enums import EventActor, MutationStatus, TmsActionType
from app.models.pg_enums import EVENT_ACTOR_ENUM, MUTATION_STATUS_ENUM, TMS_ACTION_TYPE_ENUM


class TmsMutation(Base):
    """Write-ahead idempotency ledger preventing duplicate TMS driver bookings."""

    __tablename__ = "tms_mutations"
    __table_args__ = (
        Index("ix_tms_mutations_tenant_awb", "tenant_key_hash", "awb"),
        Index("ix_tms_mutations_shipment_status", "shipment_id", "status"),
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
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    ndr_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action_type: Mapped[TmsActionType] = mapped_column(TMS_ACTION_TYPE_ENUM, nullable=False)
    canonical_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    status: Mapped[MutationStatus] = mapped_column(
        MUTATION_STATUS_ENUM,
        nullable=False,
        default=MutationStatus.PENDING,
        server_default=text("'PENDING'"),
    )
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idempotent_replay: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ShipmentEvent(Base):
    """Append-only strictly PII-free audit timeline for shipments."""

    __tablename__ = "shipment_events"
    __table_args__ = (Index("ix_shipment_events_tenant_awb_id", "tenant_key_hash", "awb", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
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
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[EventActor] = mapped_column(EVENT_ACTOR_ENUM, nullable=False)
    summary_masked: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_masked: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
