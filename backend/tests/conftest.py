"""Shared pytest fixtures for async PostgreSQL integration tests."""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.db import create_engine_and_sessionmaker
from app.core.security import hash_tenant_key
from app.models.tenant import Tenant


@pytest.fixture
async def db_engine() -> AsyncIterator[tuple[AsyncEngine, async_sessionmaker[AsyncSession]]]:
    """Provide a per-test async engine and sessionmaker bound to the test event loop."""
    engine, session_factory = create_engine_and_sessionmaker()
    try:
        yield engine, session_factory
    finally:
        await engine.dispose()


@pytest.fixture
async def tenant_hash(
    db_engine: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
) -> AsyncIterator[str]:
    """Create an isolated Tenant row for a test and cascade-delete it on teardown."""
    _, session_factory = db_engine
    t_hash = hash_tenant_key(f"Bearer test-key-{uuid.uuid4()}")
    async with session_factory() as session:
        async with session.begin():
            session.add(Tenant(tenant_key_hash=t_hash, label="pytest-tenant"))

    try:
        yield t_hash
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(delete(Tenant).where(Tenant.tenant_key_hash == t_hash))
