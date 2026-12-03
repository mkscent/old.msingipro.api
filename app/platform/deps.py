import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import public_db
from app.core.errors import ProblemError
from app.core.logging import bind
from app.platform import service
from app.platform.models import PlatformUser

PublicDB = Annotated[AsyncSession, Depends(public_db, scope="function")]


_bearer = HTTPBearer(auto_error=False, bearerFormat="JWT")


@dataclass(frozen=True, slots=True)
class PlatformPrincipal:
    user: PlatformUser
    session_id: uuid.UUID


async def current_platform_user(
    db: PublicDB,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> PlatformPrincipal:
    if credentials is None:
        raise ProblemError(401, "unauthenticated", "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
    user, session_id = await service.authenticate(db, get_settings(), credentials.credentials)
    bind(user_id=f"p:{user.id.hex[:12]}")
    return PlatformPrincipal(user, session_id)


CurrentPlatformUser = Annotated[PlatformPrincipal, Depends(current_platform_user)]


def require_platform_role(*roles: str) -> Callable[[PlatformPrincipal], Awaitable[PlatformPrincipal]]:
    async def check(principal: CurrentPlatformUser) -> PlatformPrincipal:
        if principal.user.role not in roles:
            raise ProblemError(403, "forbidden", "Your role does not allow this action")
        return principal

    return check


SuperAdmin = Annotated[PlatformPrincipal, Depends(require_platform_role("super_admin"))]
