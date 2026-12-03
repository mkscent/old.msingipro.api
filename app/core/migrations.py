"""Migration runner: the `public` schema once, then every tenant schema in turn.

Each tenant schema is upgraded in its own transaction together with the update
of `public.tenants.schema_version`, so a schema is either fully at the new
revision and recorded as such, or untouched. A failing schema is logged and
skipped; the rest continue and the next run retries it.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, NullPool, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.config import Settings
from app.core.db import validate_schema_name
from app.core.logging import bind
from app.platform.models import Tenant

logger = logging.getLogger(__name__)

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
RUNNER_LOCK_ID = 0x6D73_6E67_6D69_6772  # "msngmigr": one runner at a time


def alembic_config(tree: str, **attributes: Any) -> Config:
    cfg = Config(str(ALEMBIC_INI), ini_section=tree)
    cfg.attributes.update(attributes)
    return cfg


def head_revision(tree: str) -> str | None:
    return ScriptDirectory.from_config(alembic_config(tree)).get_current_head()


def migration_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.migration_database_url or settings.database_url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {
                "application_name": "msingipro-migrate",
                # Fail fast instead of queueing behind live traffic for a table lock.
                "lock_timeout": str(settings.migration_lock_timeout_ms),
            },
        },
    )


def _upgrade(sync_conn: Connection, tree: str, attributes: dict[str, Any]) -> None:
    command.upgrade(alembic_config(tree, connection=sync_conn, **attributes), "head")


async def upgrade_platform(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(_upgrade, "platform", {})
    logger.info("migrate.platform_done head=%s", head_revision("platform"))


async def upgrade_tenant_schema(conn: AsyncConnection, schema_name: str) -> str | None:
    """Create (if needed) and upgrade one tenant schema inside `conn`'s transaction.

    Also used by tenant provisioning. Returns the revision the schema is now at.
    """
    validate_schema_name(schema_name)
    # Serialise with provisioning or another runner touching the same schema.
    await conn.execute(select(func.pg_advisory_xact_lock(func.hashtext(schema_name))))
    await conn.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
    await conn.execute(text("SELECT set_config('search_path', :path, true)"), {"path": f'"{schema_name}"'})
    await conn.run_sync(_upgrade, "tenant", {"schema": schema_name})

    head = head_revision("tenant")
    await conn.execute(update(Tenant).where(Tenant.schema_name == schema_name).values(schema_version=head))
    return head


@dataclass
class TenantRunResult:
    head: str | None
    upgraded: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


async def upgrade_tenants(engine: AsyncEngine, only_schema: str | None = None) -> TenantRunResult:
    """Upgrade every non-closed tenant schema that is behind head."""
    head = head_revision("tenant")
    result = TenantRunResult(head=head)

    async with engine.connect() as conn:
        stmt = (
            select(Tenant.schema_name)
            .where(Tenant.status != "closed", Tenant.schema_version.is_distinct_from(head))
            .order_by(Tenant.created_at)
        )
        if only_schema is not None:
            stmt = stmt.where(Tenant.schema_name == validate_schema_name(only_schema))
        schemas = list((await conn.scalars(stmt)).all())

    logger.info("migrate.tenants_start head=%s pending=%d", head, len(schemas))
    for schema_name in schemas:
        bind(tenant_schema=schema_name)
        try:
            async with engine.begin() as conn:
                await upgrade_tenant_schema(conn, schema_name)
        except Exception:
            logger.exception("migrate.tenant_failed")
            result.failed.append(schema_name)
        else:
            logger.info("migrate.tenant_done revision=%s", head)
            result.upgraded.append(schema_name)
        finally:
            bind(tenant_schema="public")

    logger.info("migrate.tenants_done upgraded=%d failed=%d", len(result.upgraded), len(result.failed))
    return result


class RunnerLockHeld(RuntimeError):
    pass


async def run_migrations(settings: Settings, *, platform: bool, tenants: bool, only_schema: str | None = None) -> TenantRunResult | None:
    engine = migration_engine(settings)
    try:
        # Session-level lock on a dedicated connection for the whole run.
        async with engine.connect() as lock_conn:
            if not await lock_conn.scalar(select(func.pg_try_advisory_lock(RUNNER_LOCK_ID))):
                raise RunnerLockHeld("Another migration run is in progress")
            await lock_conn.commit()
            try:
                if platform:
                    await upgrade_platform(engine)
                return await upgrade_tenants(engine, only_schema) if tenants else None
            finally:
                await lock_conn.execute(select(func.pg_advisory_unlock(RUNNER_LOCK_ID)))
                await lock_conn.commit()
    finally:
        await engine.dispose()
