"""Alembic environment for one tenant schema.

Tables are unqualified and land in whichever schema `search_path` points at.
Each schema keeps its own `alembic_version` table.

From the CLI, pick the schema with `-x schema=tenant_dev` (the default, used
for autogenerate). `python -m app.cli migrate` passes it programmatically.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.core.db import TenantBase, validate_schema_name

import app.jobs.models  # noqa: F401  (tenant models register on TenantBase)
import app.modules.exams.models  # noqa: F401
import app.modules.grading.models  # noqa: F401
import app.modules.people.models  # noqa: F401
import app.modules.reports.models  # noqa: F401
import app.modules.results.models  # noqa: F401
import app.modules.sms.models  # noqa: F401
import app.modules.structure.models  # noqa: F401
import app.tenants.models  # noqa: F401

config = context.config
shared_connection: Connection | None = config.attributes.get("connection")

if shared_connection is None and config.config_file_name:
    fileConfig(config.config_file_name)

schema = validate_schema_name(
    config.attributes.get("schema") or context.get_x_argument(as_dictionary=True).get("schema", "tenant_dev")
)
target_metadata = TenantBase.metadata


def include_name(name: str | None, type_: str, parent_names: dict[str, str | None]) -> bool:
    # Alembic's own version table is reflected under the default schema; leave it alone.
    return not (type_ == "table" and name == "alembic_version")


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=schema,
        include_schemas=False,
        include_name=include_name,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def prepare_and_run(connection: Connection) -> None:
    connection.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    connection.exec_driver_sql(f'SET search_path TO "{schema}"')
    connection.commit()
    run_migrations(connection)


async def run_async() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.migration_database_url or settings.database_url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(prepare_and_run)
        await connection.commit()
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline mode is not supported for tenant migrations")
elif shared_connection is not None:
    # Called by app.core.migrations, which already created the schema and set
    # search_path for this transaction.
    run_migrations(shared_connection)
else:
    asyncio.run(run_async())
