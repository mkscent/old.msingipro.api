"""Operational commands.

    python -m app.cli bootstrap-db
    python -m app.cli migrate [all|platform|tenants] [--schema tenant_x]
    python -m app.cli create-platform-user --email a@b.co --name "A B" [--role super_admin]
    python -m app.cli seed-grading [--schema tenant_x]

The platform user's password is read from PLATFORM_USER_PASSWORD, or prompted for.
"""

import argparse
import asyncio
import getpass
import logging
import os
import sys

from app.core.config import get_settings
from app.core.logging import setup_logging

logger = logging.getLogger("msingipro.cli")


async def _bootstrap() -> int:
    from app.core.bootstrap import bootstrap_database

    await bootstrap_database(get_settings())
    return 0


async def _migrate(target: str, schema: str | None) -> int:
    from app.core.migrations import RunnerLockHeld, run_migrations

    try:
        result = await run_migrations(
            get_settings(),
            platform=target in ("all", "platform"),
            tenants=target in ("all", "tenants"),
            only_schema=schema,
        )
    except RunnerLockHeld as exc:
        logger.error("migrate.locked %s", exc)
        return 2
    return 1 if result is not None and result.failed else 0


async def _create_platform_user(email: str, name: str, role: str, phone: str | None) -> int:
    from app.core import db
    from app.platform.service import create_platform_user

    password = os.environ.get("PLATFORM_USER_PASSWORD") or getpass.getpass("Password (min 8 chars): ")
    db.init_engine(get_settings())
    try:
        async with db.transaction() as session:
            user = await create_platform_user(session, email=email, name=name, role=role, password=password, phone=phone)
        logger.info("platform_user_created id=%s role=%s", user.id, user.role)
    except ValueError as exc:
        logger.error("platform_user_rejected %s", exc)
        return 1
    finally:
        await db.dispose_engine()
    return 0


async def _seed_grading(schema: str | None) -> int:
    """Grading schemes for schools provisioned before templates existed (new schools get them at signup)."""
    from sqlalchemy import select, text

    from app.core.db import validate_schema_name
    from app.core.logging import bind
    from app.core.migrations import migration_engine
    from app.modules.grading.service import seed_defaults
    from app.platform.models import Tenant

    engine = migration_engine(get_settings())
    try:
        async with engine.connect() as conn:
            stmt = select(Tenant.schema_name).where(Tenant.status.not_in(("provisioning", "closed")))
            if schema:
                stmt = stmt.where(Tenant.schema_name == validate_schema_name(schema))
            schemas = list((await conn.scalars(stmt)).all())
        for name in schemas:
            bind(tenant_schema=name)
            async with engine.begin() as conn:
                await conn.execute(text("SELECT set_config('search_path', :path, true)"), {"path": f'"{name}"'})
                logger.info("grading.seeded schemes=%d", await seed_defaults(conn))
        bind(tenant_schema="public")
    finally:
        await engine.dispose()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("bootstrap-db", help="Create the database and the migrator / API roles")

    migrate = sub.add_parser("migrate", help="Upgrade the public schema and/or every tenant schema")
    migrate.add_argument("target", nargs="?", choices=("all", "platform", "tenants"), default="all")
    migrate.add_argument("--schema", help="Upgrade only this tenant schema")

    user = sub.add_parser("create-platform-user", help="Create a platform (Msingi Pro staff) user")
    user.add_argument("--email", required=True)
    user.add_argument("--name", required=True)
    user.add_argument("--role", choices=("super_admin", "support"), default="super_admin")
    user.add_argument("--phone")

    seed = sub.add_parser("seed-grading", help="Copy the grading templates into schools that have no schemes yet")
    seed.add_argument("--schema", help="Only this tenant schema")

    args = parser.parse_args()
    setup_logging(get_settings().log_level)
    logging.getLogger("alembic.runtime.plugins").setLevel(logging.WARNING)

    if args.command == "bootstrap-db":
        return asyncio.run(_bootstrap())
    if args.command == "seed-grading":
        return asyncio.run(_seed_grading(args.schema))
    if args.command == "create-platform-user":
        return asyncio.run(_create_platform_user(args.email, args.name, args.role, args.phone))
    return asyncio.run(_migrate(args.target, args.schema))


if __name__ == "__main__":
    sys.exit(main())
