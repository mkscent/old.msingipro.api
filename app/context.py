"""The single per-request context for school endpoints.

    async def handler(ctx: Ctx, db: TenantDB): ...
    @router.get(..., dependencies=[Depends(require_flag("module.fees"))])

`get_ctx` resolves the school (cache), the caller (Redis) and the resolved
feature flags (in-process cache), so a typical request reaches Postgres only
for its own query.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends

from app.auth.deps import CurrentPrincipal
from app.auth.service import Principal
from app.core.errors import ProblemError
from app.flags import service as flags
from app.tenants.resolve import CurrentTenant, TenantInfo


@dataclass(frozen=True, slots=True)
class RequestContext:
    tenant: TenantInfo
    principal: Principal
    flags: dict[str, Any]

    def flag(self, key: str, default: Any = None) -> Any:
        return self.flags.get(key, default)

    def enabled(self, key: str) -> bool:
        return self.flags.get(key) is True


async def get_ctx(tenant: CurrentTenant, principal: CurrentPrincipal) -> RequestContext:
    snapshot = await flags.get_snapshot(tenant.id, tenant.plan)
    user_id = None if principal.is_support else principal.user_id
    return RequestContext(tenant, principal, snapshot.for_user(user_id))


Ctx = Annotated[RequestContext, Depends(get_ctx)]


def require_flag(key: str) -> Callable[[RequestContext], Awaitable[RequestContext]]:
    """404 (not 403) when the flag is off, so hidden modules are not discoverable."""

    async def check(ctx: Ctx) -> RequestContext:
        if not ctx.enabled(key):
            raise ProblemError(404, "not_found", "Not Found")
        return ctx

    return check


def require(permission: str) -> Callable[[RequestContext], Awaitable[RequestContext]]:
    async def check(ctx: Ctx) -> RequestContext:
        if not ctx.principal.has(permission):
            raise ProblemError(403, "forbidden", f"Missing permission {permission}")
        return ctx

    return check


def require_any(*permissions: str) -> Callable[[RequestContext], Awaitable[RequestContext]]:
    """Passes when the caller has at least one of `permissions`."""

    async def check(ctx: Ctx) -> RequestContext:
        if not any(ctx.principal.has(p) for p in permissions):
            raise ProblemError(403, "forbidden", f"Missing permission: one of {', '.join(permissions)}")
        return ctx

    return check
