"""One-time database setup: the database and the two roles.

- Migrator role owns the database, `public` and every tenant schema; runs DDL.
- API role can connect and read/write rows, never create or alter objects.

Default privileges make every table, sequence and schema the migrator creates
later (including new tenant schemas) usable by the API role automatically.
Idempotent: safe to run again, e.g. to rotate passwords.
"""

import logging

import asyncpg

from app.core.config import Settings

logger = logging.getLogger(__name__)


def _dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _ensure_role(conn: asyncpg.Connection, role: str, password: str | None) -> None:
    exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
    if not exists:
        if not password:
            raise ValueError(f"Password required to create role {role}")
        sql = await conn.fetchval(
            "SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %L', $1::text, $2::text)",
            role,
            password,
        )
        await conn.execute(sql)
        logger.info("bootstrap.role_created role=%s", role)
    elif password:
        sql = await conn.fetchval("SELECT format('ALTER ROLE %I PASSWORD %L', $1::text, $2::text)", role, password)
        await conn.execute(sql)
        logger.info("bootstrap.role_password_set role=%s", role)


async def bootstrap_database(settings: Settings) -> None:
    if not settings.admin_database_url:
        raise ValueError("ADMIN_DATABASE_URL is required (a superuser URL to the maintenance database)")

    db, migrator, api = settings.db_name, settings.db_migrator_role, settings.db_api_role

    conn = await asyncpg.connect(_dsn(settings.admin_database_url))
    try:
        await _ensure_role(conn, migrator, settings.db_migrator_password)
        await _ensure_role(conn, api, settings.db_api_password)
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", db):
            await conn.execute(await conn.fetchval("SELECT format('CREATE DATABASE %I OWNER %I', $1::text, $2::text)", db, migrator))
            logger.info("bootstrap.database_created db=%s", db)
        target_dsn = _dsn(settings.admin_database_url).rsplit("/", 1)[0] + f"/{db}"
    finally:
        await conn.close()

    conn = await asyncpg.connect(target_dsn)
    try:
        statements = [
            "ALTER DATABASE {db} OWNER TO {migrator}",
            "REVOKE ALL ON DATABASE {db} FROM PUBLIC",
            "GRANT CONNECT, TEMPORARY ON DATABASE {db} TO {api}",
            "ALTER SCHEMA public OWNER TO {migrator}",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
            "GRANT USAGE ON SCHEMA public TO {api}",
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {api}",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {api}",
            "ALTER DEFAULT PRIVILEGES FOR ROLE {migrator} GRANT USAGE ON SCHEMAS TO {api}",
            "ALTER DEFAULT PRIVILEGES FOR ROLE {migrator} GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {api}",
            "ALTER DEFAULT PRIVILEGES FOR ROLE {migrator} GRANT USAGE, SELECT ON SEQUENCES TO {api}",
        ]
        quoted = {
            "db": await conn.fetchval("SELECT quote_ident($1)", db),
            "migrator": await conn.fetchval("SELECT quote_ident($1)", migrator),
            "api": await conn.fetchval("SELECT quote_ident($1)", api),
        }
        async with conn.transaction():
            for stmt in statements:
                await conn.execute(stmt.format(**quoted))
        logger.info("bootstrap.done db=%s migrator=%s api=%s", db, migrator, api)
    finally:
        await conn.close()
