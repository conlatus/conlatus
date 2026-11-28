"""
Async SQLAlchemy engine, session factory, and dependency wiring.

Notes
-----
* SQLite uses a single writer; ``NullPool``-free defaults with ``check_same_thread``
  disabled plus WAL journaling keeps concurrent reads fast.
* PostgreSQL uses a bounded pool with recycle + pre-ping so restarts of a managed
  database do not leave stale connections behind.
* ``get_db`` is the canonical request-scoped session dependency used by routers.
  It commits on success, rolls back on error, and always closes.
"""

import logging
from typing import AsyncGenerator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from core.config import settings

logger = logging.getLogger(__name__)

engine: AsyncEngine = create_async_engine(
    settings.async_database_url,
    **settings.engine_kwargs,
)


# SQLite PRAGMAs: foreign keys + WAL for concurrent read performance.
if settings.is_sqlite:

    @event.listens_for(engine.sync_engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        try:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            cursor.execute("PRAGMA cache_size=-20000;")  # ~20MB page cache
        except Exception as pragma_err:  # in-memory databases ignore some pragmas
            logger.debug("SQLite pragma skipped: %s", pragma_err)
        cursor.close()


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency yielding an async database session.

    Commits successful operations, rolls back on exceptions, and always closes.
    Handlers must not call ``session.commit()`` for the happy path - returning
    normally is enough (idempotent handlers can still commit explicitly).
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception as exc:
            await session.rollback()
            logger.error("Database session error: %s", exc)
            raise
        finally:
            await session.close()


async def init_db() -> None:
    """
    Create all tables (development convenience).

    Production deployments should run ``alembic upgrade head`` and set
    ``DB_AUTO_CREATE_TABLES=false`` so schema changes are versioned.
    """
    if not settings.DB_AUTO_CREATE_TABLES:
        logger.info("Skipping table auto-creation (DB_AUTO_CREATE_TABLES=false).")
        return

    import models  # noqa: F401 - ensures all models are registered
    from models.base import Base

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database schema ensured via metadata.create_all().")


async def check_database() -> bool:
    """Cheap liveness probe used by the /health endpoint."""
    from sqlalchemy import text

    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # pragma: no cover - depends on environment
        logger.warning("Database health check failed: %s", exc)
        return False


async def dispose_engine() -> None:
    """Release pooled connections during application shutdown."""
    try:
        await engine.dispose()
    except Exception as exc:  # pragma: no cover
        logger.debug("Engine disposal note: %s", exc)
