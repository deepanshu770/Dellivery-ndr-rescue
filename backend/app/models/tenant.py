"""Tenant and BrandConfig ORM models."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Tenant(Base):
    """Multi-tenant sync cursor scoped strictly by SHA-256 hash of API key."""

    __tablename__ = "tenants"

    tenant_key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    encrypted_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_ndr_page: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class BrandConfig(Base):
    """Per-brand tone, language, allowed action, and guardrail configuration."""

    __tablename__ = "brand_configs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    brand_name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    tone: Mapped[str] = mapped_column(String(128), nullable=False)
    allowed_actions: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    supported_languages: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    default_language: Mapped[str] = mapped_column(String(16), nullable=False)
    custom_rules: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
