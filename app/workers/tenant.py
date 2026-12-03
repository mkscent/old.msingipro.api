"""The worker side of tenant scoping: every job that touches school data runs inside
`tenant_scope`, which binds the log prefix and hands back the school, and opens
its transaction with `transaction(info.schema_name)` so `search_path` is set
exactly as for API requests.

    async def some_job(ctx, tenant_id: str, ...):
        async with tenant_scope(tenant_id) as info, transaction(info.schema_name) as db:
            if not (await flags.get_snapshot(info.id, info.plan)).values.get("module.sms"):
                return
            ...
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.core.logging import PUBLIC_SCHEMA, bind
from app.tenants.resolve import TenantInfo, load_tenant_by_id


class TenantUnavailable(Exception):
    """The job's school is missing, closed or still provisioning: drop the job."""


@asynccontextmanager
async def tenant_scope(tenant_id: str | uuid.UUID) -> AsyncIterator[TenantInfo]:
    info = await load_tenant_by_id(uuid.UUID(str(tenant_id)))
    if info is None or info.status in ("closed", "provisioning"):
        raise TenantUnavailable(str(tenant_id))
    bind(tenant_schema=info.schema_name)
    try:
        yield info
    finally:
        bind(tenant_schema=PUBLIC_SCHEMA)
