"""Alembic environment for the `public` schema (platform tables)."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import create_async_engine

import app.flags.models  # noqa: F401  (registers flag models on PublicBase)
import app.platform.models  # noqa: F401  (registers platform models on PublicBase)
from app.core.config import get_settings
from app.core.db import PublicBase

config = context.config
shared_connection: Connection | None = config.attributes.get("connection")

# Only configure logging when run from the alembic CLI; the app's runner has its own.
if shared_connection is None and config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = PublicBase.metadata


def include_name(name: str | None, type_: str, parent_names: dict[str, str | None]) -> bool:
    if type_ == "schema":
        return name == "public"
    return not (type_ == "table" and name == "alembic_version")


def configure(**kwargs: object) -> None:
    context.configure(
        target_metadata=target_metadata,
        version_table_schema="public",
        include_schemas=True,
        include_name=include_name,
        compare_type=True,
        **kwargs,
    )


def run_migrations(connection: Connection) -> None:
    # Keep `public` off the search path so reflection reports platform tables and
    # foreign keys as `public.*`, matching the explicitly qualified models.
    # Platform migrations always qualify their tables, so nothing else depends on it.
    # The dialect caches the default schema from first connect, so override it too
    # (restored afterwards: the runner reuses the engine for tenant schemas).
    connection.exec_driver_sql("SELECT set_config('search_path', 'pg_catalog', true)")
    dialect = connection.dialect
    saved_default = dialect.default_schema_name
    dialect.default_schema_name = "pg_catalog"
    try:
        configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
    finally:
        dialect.default_schema_name = saved_default


async def run_async() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.migration_database_url or settings.database_url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
        await connection.commit()
    await engine.dispose()


if context.is_offline_mode():
    settings = get_settings()
    configure(url=settings.migration_database_url or settings.database_url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif shared_connection is not None:
    # Called by app.core.migrations inside its own transaction.
    run_migrations(shared_connection)
else:
    asyncio.run(run_async())
