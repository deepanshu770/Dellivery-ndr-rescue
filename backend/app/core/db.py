"""Async SQLAlchemy 2.0 engine, session management, and declarative Base."""

from collections.abc import AsyncIterator

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Shared declarative base for all ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_engine_and_sessionmaker(
    database_url: str | None = None,
    *,
    echo: bool | None = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Build a fresh async engine and sessionmaker for app or test loops."""
    settings = get_settings()
    url = database_url or settings.database_url
    sql_echo = settings.sql_echo if echo is None else echo
    engine = create_async_engine(url, echo=sql_echo, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    return engine, session_factory


def get_engine() -> AsyncEngine:
    """Return the process-wide async engine, initializing lazily."""
    global _engine, _session_factory
    if _engine is None:
        _engine, _session_factory = create_engine_and_sessionmaker()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the process-wide async sessionmaker, initializing lazily."""
    global _engine, _session_factory
    if _session_factory is None:
        _engine, _session_factory = create_engine_and_sessionmaker()
    return _session_factory


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an AsyncSession."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        yield session
