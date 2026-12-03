from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth import service
from app.auth.service import Principal
from app.core.config import get_settings
from app.core.errors import ProblemError
from app.core.logging import audit, bind
from app.core.redis import get_redis
from app.platform.activity import SupportRequest, mark_support_request
from app.tenants.resolve import CurrentTenant

_bearer = HTTPBearer(auto_error=False, bearerFormat="JWT")


async def current_principal(
    request: Request,
    tenant: CurrentTenant,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None:
        raise ProblemError(401, "unauthenticated", "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
    principal = await service.authorize(get_redis(), get_settings(), tenant, credentials.credentials)
    if principal.is_support:
        bind(user_id=f"p:{principal.user_id.hex[:12]}")
        audit(
            "support.access", platform_user=principal.user_id, session_id=principal.session_id,
            method=request.method, path=request.url.path,
        )
        mark_support_request(request, SupportRequest(principal.session_id, tenant.id, principal.user_id))
    else:
        bind(user_id=principal.user_id.hex[:12])
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require_perm(permission: str) -> Callable[[Principal], Awaitable[Principal]]:
    async def check(principal: CurrentPrincipal) -> Principal:
        if not principal.has(permission):
            raise ProblemError(403, "forbidden", f"Missing permission {permission}")
        return principal

    return check
