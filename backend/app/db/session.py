"""Async engine и фабрика сессий SQLAlchemy 2.

``DATABASE_URL`` поддерживает PostgreSQL (``postgresql+asyncpg://...``) и
SQLite (``sqlite+aiosqlite:///...`` — для unit-тестов).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings


def _build_engine() -> AsyncEngine:
    settings = get_settings()
    url = settings.database_url
    kwargs: dict[str, Any] = {
        "echo": settings.database_echo,
        "pool_pre_ping": True,
        "future": True,
    }
    driver = make_url(url).get_backend_name()
    if driver == "sqlite":
        # SQLite in-memory/file: StaticPool нужен только для :memory:, файл — обычный pool.
        kwargs.pop("pool_pre_ping", None)
        if make_url(url).database in (None, "", ":memory:"):
            from sqlalchemy.pool import StaticPool

            kwargs["poolclass"] = StaticPool
            kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_size"] = settings.database_pool_size
        kwargs["max_overflow"] = settings.database_max_overflow

    created = create_async_engine(url, **kwargs)

    if driver == "sqlite":

        @event.listens_for(created.sync_engine, "connect")
        def _sqlite_enable_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=5000")
            finally:
                cursor.close()

    return created


engine: AsyncEngine = _build_engine()

# Два публичных имени для удобства: ai-rag и тесты используют любое.
async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)
AsyncSessionLocal = async_session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI-зависимость: сессия на запрос с commit/rollback."""
    async with async_session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    """Закрыть пул соединений при остановке приложения."""
    await engine.dispose()


__all__ = [
    "AsyncSessionLocal",
    "async_session_factory",
    "dispose_engine",
    "engine",
    "get_session",
]
