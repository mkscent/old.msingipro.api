"""School signup (`/v1/tenants`, public) and school user management (`/v1/users`, `/v1/roles`)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import require_perm
from app.auth.service import Principal, invalidate_access
from app.core.db import public_db
from app.core.pagination import Page, PageParams, page_params
from app.core.queue import get_queue
from app.core.redis import get_redis
from app.tenants import service
from app.tenants.resolve import TenantDB
from app.tenants.schemas import (
    ProvisioningStatus,
    RoleOut,
    SignupRequest,
    SignupResponse,
    Slug,
    SlugAvailability,
    UserCreate,
    UserOut,
    UserUpdate,
)

router = APIRouter(prefix="/v1/tenants", tags=["signup"])

PublicDB = Annotated[AsyncSession, Depends(public_db, scope="function")]


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def signup(body: SignupRequest, request: Request, db: PublicDB, background: BackgroundTasks) -> SignupResponse:
    """Register a school. Its workspace is created in the background; poll `status_url`."""
    tenant = await service.signup(db, get_redis(), body, ip=request.client.host if request.client else None)
    # After the response, i.e. after the signup has committed, so the job always finds the rows.
    background.add_task(service.enqueue_provisioning, get_queue(), tenant.id)
    return SignupResponse(
        tenant_id=tenant.id,
        slug=tenant.slug,
        status=tenant.status,
        status_url=str(request.url_for("provisioning_status", tenant_id=tenant.id).path),
    )


@router.get("/slug-availability")
async def slug_availability(slug: Annotated[Slug, Query()], db: PublicDB) -> SlugAvailability:
    reason = await service.slug_unavailable_reason(db, slug)
    return SlugAvailability(slug=slug, available=reason is None, reason=reason)


@router.get("/{tenant_id}/status", name="provisioning_status")
async def provisioning_status(tenant_id: uuid.UUID, db: PublicDB) -> ProvisioningStatus:
    tenant = await service.provisioning_status(db, tenant_id)
    return ProvisioningStatus(
        tenant_id=tenant.id, slug=tenant.slug, status=tenant.status, ready=tenant.status in ("trial", "active")
    )


users_router = APIRouter(prefix="/v1", tags=["users"])

UsersAdmin = Annotated[Principal, Depends(require_perm("users:manage"))]


@users_router.get("/roles")
async def list_roles(_: UsersAdmin, db: TenantDB) -> list[RoleOut]:
    return await service.list_roles(db)


@users_router.get("/users")
async def list_users(
    _: UsersAdmin,
    db: TenantDB,
    params: Annotated[PageParams, Depends(page_params)],
    role: str | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Name prefix or phone digits")] = None,
) -> Page[UserOut]:
    return await service.list_users(db, params, role=role, q=q)


@users_router.post("/users", status_code=status.HTTP_201_CREATED)
async def create_user(body: UserCreate, principal: UsersAdmin, db: TenantDB) -> UserOut:
    return await service.create_user(db, principal.user_id, body)


@users_router.patch("/users/{user_id}")
async def update_user(
    user_id: uuid.UUID, body: UserUpdate, principal: UsersAdmin, db: TenantDB, background: BackgroundTasks
) -> UserOut:
    user = await service.update_user(db, principal.user_id, user_id, body)
    # After commit: drop the cached roles/status so the change applies on the next request.
    background.add_task(invalidate_access, get_redis(), principal.tenant, user_id)
    return user
