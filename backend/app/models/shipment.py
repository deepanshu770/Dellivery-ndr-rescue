"""Shipment and PincodeCache ORM models."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.domain.enums import DeliverySlot, FailureReason, TmsPaymentMode, TmsShipmentStatus
from app.models.pg_enums import (
    DELIVERY_SLOT_ENUM,
    FAILURE_REASON_ENUM,
    TMS_PAYMENT_MODE_ENUM,
    TMS_STATUS_ENUM,
)


class Shipment(Base):
    """NDR shipment combining immutable /v1/ndr snapshot with live /v1/shipments/{awb} state."""

    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("tenant_key_hash", "awb", name="uq_shipments_tenant_awb"),
        Index("ix_shipments_tenant_failure_reason", "tenant_key_hash", "failure_reason"),
        Index("ix_shipments_tenant_live_status", "tenant_key_hash", "live_status"),
        Index("ix_shipments_tenant_brand_name", "tenant_key_hash", "brand_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_key_hash: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("tenants.tenant_key_hash", ondelete="CASCADE"),
        nullable=False,
    )
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    ndr_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Immutable NDR snapshot from GET /v1/ndr
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    failure_reason: Mapped[FailureReason] = mapped_column(FAILURE_REASON_ENUM, nullable=False)
    cod_amount: Mapped[int] = mapped_column(Integer, nullable=False)
    ndr_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    brand_name: Mapped[str] = mapped_column(String(128), nullable=False)
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    original_address: Mapped[str] = mapped_column(Text, nullable=False)
    original_pincode: Mapped[str] = mapped_column(String(10), nullable=False)
    customer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    customer_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    raw_ndr_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

    # Live TMS state strictly from GET /v1/shipments/{awb}
    live_status: Mapped[TmsShipmentStatus] = mapped_column(
        TMS_STATUS_ENUM,
        nullable=False,
        default=TmsShipmentStatus.NDR,
        server_default=text("'NDR'"),
    )
    live_payment_mode: Mapped[TmsPaymentMode] = mapped_column(
        TMS_PAYMENT_MODE_ENUM,
        nullable=False,
        default=TmsPaymentMode.COD,
        server_default=text("'COD'"),
    )
    live_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    live_landmark: Mapped[str | None] = mapped_column(Text, nullable=True)
    live_pincode: Mapped[str | None] = mapped_column(String(10), nullable=True)
    scheduled_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    scheduled_slot: Mapped[DeliverySlot | None] = mapped_column(DELIVERY_SLOT_ENUM, nullable=True)
    is_opted_out: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    live_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class PincodeCache(Base):
    """Cached result of GET /v1/pincodes/{pincode}."""

    __tablename__ = "pincode_cache"

    pincode: Mapped[str] = mapped_column(String(10), primary_key=True)
    valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    serviceable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
