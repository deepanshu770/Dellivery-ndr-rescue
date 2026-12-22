"""DB-backed pincode serviceability lookup with local validation and TTL caching."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.integrations.tms.client import TMSClient
from app.integrations.tms.rate_limiter import Priority
from app.models.shipment import PincodeCache

PINCODE_PATTERN = re.compile(r"^[1-9][0-9]{5}$")


@dataclass(frozen=True)
class PincodeCheckResult:
    """Result of checking Indian 6-digit pincode validity and serviceability."""

    pincode: str
    valid: bool
    serviceable: bool
    source: Literal["local_invalid", "cache", "remote"]
    checked_at: datetime | None = None

    @property
    def is_serviceable(self) -> bool:
        """Return True strictly when BOTH valid and serviceable are True."""
        return bool(self.valid and self.serviceable)


class PincodeService:
    """Caches GET /v1/pincodes/{pincode} results in PostgreSQL pincode_cache."""

    def __init__(self, tms_client: TMSClient, *, ttl_days: int | None = None) -> None:
        self._tms_client = tms_client
        self._ttl_days = ttl_days if ttl_days is not None else get_settings().pincode_cache_ttl_days

    async def check_pincode(
        self,
        session: AsyncSession,
        tms_api_key: str,
        pincode: str,
        *,
        ttl_days: int | None = None,
    ) -> PincodeCheckResult:
        """Validate pincode format locally, check cache TTL, and fall back to remote TMS."""
        cleaned = pincode.strip()
        if not PINCODE_PATTERN.match(cleaned):
            return PincodeCheckResult(
                pincode=cleaned,
                valid=False,
                serviceable=False,
                source="local_invalid",
            )

        now = datetime.now(UTC)
        effective_ttl = ttl_days if ttl_days is not None else self._ttl_days
        cutoff = now - timedelta(days=max(0, effective_ttl))

        cached = (
            await session.execute(select(PincodeCache).where(PincodeCache.pincode == cleaned))
        ).scalar_one_or_none()

        if cached is not None and cached.checked_at >= cutoff:
            return PincodeCheckResult(
                pincode=cleaned,
                valid=bool(cached.valid),
                serviceable=bool(cached.serviceable),
                source="cache",
                checked_at=cached.checked_at,
            )

        valid, serviceable = await self._tms_client.check_pincode_remote(
            tms_api_key,
            cleaned,
            priority=Priority.HIGH,
        )

        upsert_stmt = (
            pg_insert(PincodeCache)
            .values(
                pincode=cleaned,
                valid=valid,
                serviceable=serviceable,
                checked_at=now,
            )
            .on_conflict_do_update(
                index_elements=[PincodeCache.pincode],
                set_={
                    "valid": valid,
                    "serviceable": serviceable,
                    "checked_at": now,
                },
            )
        )
        await session.execute(upsert_stmt)
        await session.flush()

        return PincodeCheckResult(
            pincode=cleaned,
            valid=valid,
            serviceable=serviceable,
            source="remote",
            checked_at=now,
        )
