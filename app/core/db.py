import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import Settings

SCHEMA_NAME_RE = re.compile(r"^tenant_[a-z0-9_]{3,40}$")

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class PublicBase(DeclarativeBase):
    """Platform tables. Always qualified with the `public` schema."""

    metadata = MetaData(schema="public", naming_convention=NAMING_CONVENTION)


class TenantBase(DeclarativeBase):
    """School tables. Unqualified; resolved through the transaction's search_path."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def init_engine(settings: Settings) -> AsyncEngine:
    global _engine, _sessionmaker
    _engine = create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_pre_ping=True,
        connect_args={
            "server_settings": {
                "application_name": "msingipro-api",
                "statement_timeout": str(settings.db_statement_timeout_ms),
                "search_path": "public",
            },
        },
    )
    _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False, autoflush=False)
    return _engine


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None


def get_engine() -> AsyncEngine:
    if _engine is None:
        raise RuntimeError("Database engine is not initialised")
    return _engine


def validate_schema_name(schema_name: str) -> str:
    if not SCHEMA_NAME_RE.fullmatch(schema_name):
        raise ValueError(f"Invalid tenant schema name: {schema_name!r}")
    return schema_name


async def set_tenant_schema(session: AsyncSession, schema_name: str) -> None:
    """Point this transaction at one tenant schema only (SET LOCAL semantics)."""
    validate_schema_name(schema_name)
    await session.execute(
        text("SELECT set_config('search_path', :path, true)"),
        {"path": f'"{schema_name}"'},
    )


async def public_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a `public`-only transaction, committed before the response.

    Use as `Depends(public_db, scope="function")`.
    """
    async with transaction() as session:
        yield session


@asynccontextmanager
async def transaction(schema_name: str | None = None) -> AsyncIterator[AsyncSession]:
    """One session, one transaction. Commits on success, rolls back on error.

    With `schema_name`, the transaction runs against that tenant schema;
    without it, only `public` is visible.
    """
    if _sessionmaker is None:
        raise RuntimeError("Database engine is not initialised")
    async with _sessionmaker() as session, session.begin():
        if schema_name is not None:
            await set_tenant_schema(session, schema_name)
        yield session
