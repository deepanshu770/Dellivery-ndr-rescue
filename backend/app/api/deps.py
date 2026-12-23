"""Shared FastAPI dependencies for DB sessions, orchestrator, key vault, and auth."""

from collections.abc import AsyncIterator

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm_provider import LLMProvider
from app.agent.orchestrator import ConversationOrchestrator
from app.core.config import Settings
from app.core.key_vault import TenantKeyVault, normalize_tms_api_key
from app.core.security import hash_tenant_key
from app.integrations.tms.client import TMSClient
from app.integrations.tms.pincode_service import PincodeService


def get_app_settings(request: Request) -> Settings:
    """Return Settings instance bound to app.state."""
    return request.app.state.settings


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession from app.state.session_factory."""
    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def get_key_vault(request: Request) -> TenantKeyVault:
    """Return TenantKeyVault bound to app.state."""
    return request.app.state.key_vault


def get_tms_client(request: Request) -> TMSClient:
    """Return TMSClient bound to app.state."""
    return request.app.state.tms_client


def get_pincode_service(request: Request) -> PincodeService:
    """Return PincodeService bound to app.state."""
    return request.app.state.pincode_service


def get_llm_provider(request: Request) -> LLMProvider:
    """Return LLMProvider bound to app.state."""
    return request.app.state.llm_provider


def get_orchestrator(request: Request) -> ConversationOrchestrator:
    """Return ConversationOrchestrator bound to app.state."""
    return request.app.state.orchestrator


def require_eval_hooks_enabled(
    settings: Settings = Depends(get_app_settings),
) -> None:
    """Gate /api/eval/* routes behind ENABLE_EVAL_HOOKS, returning 404 when disabled."""
    if not settings.enable_eval_hooks:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


def resolve_ops_tms_api_key(
    authorization: str | None = Header(default=None),
    key_vault: TenantKeyVault = Depends(get_key_vault),
) -> str:
    """Resolve TMS API key from Bearer header or configured Settings.tms_api_key."""
    if authorization and authorization.strip():
        raw = authorization.strip()
        if not raw.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authorization header must use Bearer scheme",
            )
        try:
            return normalize_tms_api_key(raw)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Bearer token",
            ) from exc

    default_key = key_vault.get_default_tms_api_key()
    if default_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="TMS_API_KEY is not configured",
        )
    return default_key


def resolve_ops_tenant_hash(
    tms_api_key: str = Depends(resolve_ops_tms_api_key),
) -> str:
    """Return SHA-256 tenant_key_hash for the resolved Ops/Chat TMS API key."""
    return hash_tenant_key(tms_api_key)
