"""FastAPI application factory with DI, CORS, lifespan workers, and PII-safe error handling."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.llm_provider import GeminiLLMProvider, LLMProvider
from app.agent.mock_llm import MockLLMProvider
from app.agent.orchestrator import ConversationOrchestrator
from app.api.chat_routes import router as chat_router
from app.api.eval_routes import router as eval_router
from app.api.ops_routes import router as ops_router
from app.core.config import Settings, get_settings
from app.core.db import create_engine_and_sessionmaker
from app.core.key_vault import TenantKeyVault
from app.core.logging import get_logger
from app.integrations.tms.client import TMSClient
from app.integrations.tms.pincode_service import PincodeService
from app.workers.outbox_worker import outbox_loop
from app.workers.reminder_worker import reminder_loop

logger = get_logger(__name__)


def _build_default_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "mock":
        return MockLLMProvider(model="mock-ndr-llm")
    if not settings.gemini_api_key or not settings.gemini_api_key.strip():
        if settings.llm_provider == "gemini":
            raise RuntimeError("GEMINI_API_KEY must be configured when LLM_PROVIDER=gemini")
        return MockLLMProvider(model="mock-ndr-llm")
    return GeminiLLMProvider(
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
        fallback_model=settings.gemini_fallback_model,
        timeout_seconds=settings.gemini_timeout_seconds,
    )


def create_app(
    settings_override: Settings | None = None,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    tms_client: TMSClient | None = None,
    pincode_service: PincodeService | None = None,
    llm_provider: LLMProvider | None = None,
    key_vault: TenantKeyVault | None = None,
    now_provider: Callable[[], datetime] | None = None,
) -> FastAPI:
    """Construct the FastAPI application with injected dependencies."""
    settings = settings_override or get_settings()
    owns_engine = session_factory is None
    owns_tms = tms_client is None

    if session_factory is None:
        engine, session_factory_inst = create_engine_and_sessionmaker(
            database_url=settings.database_url,
            echo=settings.sql_echo,
        )
    else:
        engine = None
        session_factory_inst = session_factory

    tms = tms_client or TMSClient(base_url=settings.tms_base_url)
    pincode = pincode_service or PincodeService(tms, ttl_days=settings.pincode_cache_ttl_days)
    llm = llm_provider or _build_default_llm(settings)
    vault = key_vault or TenantKeyVault(settings=settings)
    orchestrator = ConversationOrchestrator(
        tms_client=tms,
        pincode_service=pincode,
        llm_provider=llm,
        now_provider=now_provider,
        max_cost_inr=settings.max_conversation_cost_inr,
        max_turns=settings.max_conversation_turns,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        worker_tasks: list[asyncio.Task[None]] = []
        if settings.enable_reminder_worker:
            worker_tasks.append(
                asyncio.create_task(
                    reminder_loop(session_factory_inst, settings, stop_event),
                    name="reminder-worker",
                )
            )
        if settings.enable_outbox_worker:
            worker_tasks.append(
                asyncio.create_task(
                    outbox_loop(session_factory_inst, tms, vault, settings, stop_event),
                    name="outbox-worker",
                )
            )
        try:
            yield
        finally:
            if worker_tasks:
                stop_event.set()
                for task in worker_tasks:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            if owns_tms:
                await tms.aclose()
            if owns_engine and engine is not None:
                await engine.dispose()

    app = FastAPI(
        title="Dellivery NDR Rescue API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.session_factory = session_factory_inst
    app.state.tms_client = tms
    app.state.pincode_service = pincode
    app.state.llm_provider = llm
    app.state.key_vault = vault
    app.state.orchestrator = orchestrator

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allow_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled API error",
            extra={"path": request.url.path, "method": request.method},
        )
        headers: dict[str, str] = {}
        origin = request.headers.get("origin")
        if origin and origin in settings.cors_allow_origins:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
            headers["Vary"] = "Origin"
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
            headers=headers,
        )

    app.include_router(ops_router)
    app.include_router(eval_router)
    app.include_router(chat_router)
    return app


app = create_app()
