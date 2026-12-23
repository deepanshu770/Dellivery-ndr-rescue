"""Ephemeral TTL + Fernet-encrypted PostgreSQL tenant API key resolver."""

import base64
import hashlib
import time
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.security import hash_tenant_key
from app.models.tenant import Tenant

logger = get_logger(__name__)


def normalize_tms_api_key(api_key: str) -> str:
    """Strip optional 'Bearer ' prefix and whitespace without logging raw key material."""
    token = api_key.strip()
    if token.lower() == "bearer":
        token = ""
    elif token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise ValueError("tms_api_key must not be empty")
    return token


def _build_fernet(secret: str | None) -> tuple[Fernet, bool]:
    """Return a Fernet cipher from configured secret or an ephemeral process-local key."""
    if secret and secret.strip():
        raw = secret.strip().encode("utf-8")
        try:
            return Fernet(raw), False
        except Exception:
            derived = base64.urlsafe_b64encode(hashlib.sha256(raw).digest())
            return Fernet(derived), False
    return Fernet(Fernet.generate_key()), True


@dataclass(frozen=True)
class _CachedKeyEntry:
    token: str
    expires_at: float


class TenantKeyVault:
    """Resolves tenant_key_hash -> tms_api_key via TTL cache + Fernet DB column + settings fallback."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        ttl_seconds: int | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._ttl_seconds = (
            ttl_seconds if ttl_seconds is not None else self._settings.key_vault_ttl_seconds
        )
        self._fernet, self._is_ephemeral_cipher = _build_fernet(
            self._settings.key_encryption_secret
        )
        self._cache: dict[str, _CachedKeyEntry] = {}

    def __repr__(self) -> str:
        return (
            f"<TenantKeyVault cached_keys={len(self._cache)} "
            f"ttl_seconds={self._ttl_seconds} ephemeral_cipher={self._is_ephemeral_cipher}>"
        )

    def __str__(self) -> str:
        return self.__repr__()

    def _put_cache(self, tenant_hash: str, token: str) -> None:
        ttl = max(1, int(self._ttl_seconds))
        self._cache[tenant_hash] = _CachedKeyEntry(
            token=token,
            expires_at=time.monotonic() + ttl,
        )

    def _get_cache(self, tenant_hash: str) -> str | None:
        entry = self._cache.get(tenant_hash)
        if entry is None:
            return None
        if time.monotonic() >= entry.expires_at:
            self._cache.pop(tenant_hash, None)
            return None
        return entry.token

    def get_default_tms_api_key(self) -> str | None:
        """Return configured default TMS_API_KEY (normalized) for non-eval Ops/Chat sessions."""
        raw = self._settings.tms_api_key
        if not raw or not raw.strip():
            return None
        return normalize_tms_api_key(raw)

    async def store_key(
        self,
        session: AsyncSession | None,
        tms_api_key: str,
        *,
        persist: bool = True,
        label: str | None = None,
    ) -> str:
        """Store normalized TMS key in process TTL cache and optionally encrypted in Postgres."""
        token = normalize_tms_api_key(tms_api_key)
        tenant_hash = hash_tenant_key(token)
        self._put_cache(tenant_hash, token)

        if persist and session is not None:
            encrypted = self._fernet.encrypt(token.encode("utf-8")).decode("ascii")
            values: dict[str, object] = {
                "tenant_key_hash": tenant_hash,
                "encrypted_api_key": encrypted,
            }
            if label is not None:
                values["label"] = label
            stmt = (
                pg_insert(Tenant)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=[Tenant.tenant_key_hash],
                    set_={"encrypted_api_key": encrypted},
                )
            )
            await session.execute(stmt)
            await session.flush()

        return tenant_hash

    async def resolve_key(
        self,
        session: AsyncSession | None,
        tenant_key_hash: str,
    ) -> str | None:
        """Resolve raw TMS API key for tenant_key_hash without ever logging key material."""
        cached = self._get_cache(tenant_key_hash)
        if cached is not None:
            return cached

        if session is not None:
            encrypted = (
                await session.execute(
                    select(Tenant.encrypted_api_key).where(
                        Tenant.tenant_key_hash == tenant_key_hash
                    )
                )
            ).scalar_one_or_none()
            if encrypted:
                try:
                    decrypted = self._fernet.decrypt(encrypted.encode("ascii")).decode("utf-8")
                    token = normalize_tms_api_key(decrypted)
                    if hash_tenant_key(token) == tenant_key_hash:
                        self._put_cache(tenant_key_hash, token)
                        return token
                except (InvalidToken, ValueError):
                    logger.warning(
                        "Failed to decrypt stored tenant API key",
                        extra={"tenant_key_hash": tenant_key_hash},
                    )

        default_token = self.get_default_tms_api_key()
        if default_token is not None and hash_tenant_key(default_token) == tenant_key_hash:
            self._put_cache(tenant_key_hash, default_token)
            return default_token

        return None
