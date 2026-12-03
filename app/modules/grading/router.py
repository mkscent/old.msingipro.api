"""Grading configuration (`/v1/grading-schemes`, `/v1/grading-assignments`,
`/v1/aggregation-policies`, `/v1/weighting-templates`), behind `module.exams`.

Anyone who can read exams can read the configuration; changes need `grading:manage`.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.context import RequestContext, require, require_flag
from app.core.redis import get_redis
from app.modules.grading import service
from app.modules.grading.schemas import (
    AssignmentIn,
    AssignmentOut,
    BandsIn,
    PolicyCreate,
    PolicyOut,
    PolicyUpdate,
    ResolvedOut,
    SchemeCreate,
    SchemeOut,
    SchemeUpdate,
    TemplateOut,
    VersionOut,
    WeightingIn,
    WeightingOut,
)
from app.tenants.resolve import TenantDB

router = APIRouter(prefix="/v1", tags=["grading"], dependencies=[Depends(require_flag("module.exams"))])

Reader = Annotated[RequestContext, Depends(require("exams:read"))]
Manager = Annotated[RequestContext, Depends(require("grading:manage"))]


# ---------------------------------------------------------------- schemes


@router.get("/grading-schemes")
async def list_schemes(_: Reader, db: TenantDB) -> list[SchemeOut]:
    """Every scheme with its current version's bands."""
    return await service.list_schemes(db)


@router.get("/grading-schemes/templates")
async def list_templates(_: Reader, db: TenantDB) -> list[TemplateOut]:
    """Platform defaults (KCSE 12-point, CBE 8-level, KPSEA 4-level, percentage)."""
    return [TemplateOut.model_validate(t) for t in await service.list_templates(db)]


@router.post("/grading-schemes", status_code=status.HTTP_201_CREATED)
async def create_scheme(body: SchemeCreate, ctx: Manager, db: TenantDB) -> SchemeOut:
    """From a template (`template_code`), or your own `engine` and `bands`, e.g. a lowered Maths table."""
    scheme = await service.create_scheme(db, ctx.principal.user_id, body)
    return await service.get_scheme(db, scheme.id)


@router.get("/grading-schemes/{scheme_id}")
async def get_scheme(scheme_id: uuid.UUID, _: Reader, db: TenantDB) -> SchemeOut:
    return await service.get_scheme(db, scheme_id)


@router.patch("/grading-schemes/{scheme_id}")
async def rename_scheme(scheme_id: uuid.UUID, body: SchemeUpdate, ctx: Manager, db: TenantDB) -> SchemeOut:
    await service.rename_scheme(db, ctx.principal.user_id, scheme_id, body.name)
    return await service.get_scheme(db, scheme_id)


@router.get("/grading-schemes/{scheme_id}/versions")
async def scheme_versions(scheme_id: uuid.UUID, _: Reader, db: TenantDB) -> list[VersionOut]:
    """All versions, newest first. Published versions are the ones past results were graded with."""
    return await service.scheme_versions(db, scheme_id)


@router.put("/grading-schemes/{scheme_id}/bands")
async def set_bands(scheme_id: uuid.UUID, body: BandsIn, ctx: Manager, db: TenantDB) -> SchemeOut:
    """Replace the boundaries. Edits the current version until results using it are published;
    after that a new version is created and published results keep the old one."""
    await service.set_bands(db, get_redis(), ctx.tenant.id, ctx.principal.user_id, scheme_id, body)
    return await service.get_scheme(db, scheme_id)


@router.post("/grading-schemes/{scheme_id}/apply-template")
async def apply_template(scheme_id: uuid.UUID, ctx: Manager, db: TenantDB) -> SchemeOut:
    """Take the platform template's latest bands (when `template_update_available`)."""
    await service.apply_template(db, get_redis(), ctx.tenant.id, ctx.principal.user_id, scheme_id)
    return await service.get_scheme(db, scheme_id)


# ---------------------------------------------------------------- assignments


@router.get("/grading-assignments")
async def list_assignments(
    _: Reader, db: TenantDB, scheme_id: uuid.UUID | None = None, exam_id: uuid.UUID | None = None
) -> list[AssignmentOut]:
    return [AssignmentOut.model_validate(a) for a in await service.list_assignments(db, scheme_id, exam_id)]


@router.post("/grading-assignments", status_code=status.HTTP_201_CREATED)
async def create_assignment(body: AssignmentIn, ctx: Manager, db: TenantDB) -> AssignmentOut:
    """The most specific matching assignment wins: exam > subject > class > level band."""
    return AssignmentOut.model_validate(await service.create_assignment(db, ctx.principal.user_id, body))


@router.delete("/grading-assignments/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_assignment(assignment_id: uuid.UUID, ctx: Manager, db: TenantDB) -> None:
    await service.delete_assignment(db, ctx.principal.user_id, assignment_id)


@router.get("/grading-assignments/resolve")
async def resolve(
    _: Reader,
    db: TenantDB,
    grade_level_id: Annotated[uuid.UUID, Query()],
    subject_id: uuid.UUID | None = None,
    exam_id: uuid.UUID | None = None,
) -> ResolvedOut:
    """Which scheme would grade this class / subject / exam."""
    picked = await service.resolve(db, service.Scope(None, grade_level_id, subject_id, exam_id))
    return ResolvedOut(assignment_id=picked.id, scheme=await service.get_scheme(db, picked.scheme_id))


# ---------------------------------------------------------------- aggregation policies


@router.get("/aggregation-policies")
async def list_policies(_: Reader, db: TenantDB) -> list[PolicyOut]:
    return [PolicyOut.model_validate(p) for p in await service.list_policies(db)]


@router.post("/aggregation-policies", status_code=status.HTTP_201_CREATED)
async def create_policy(body: PolicyCreate, ctx: Manager, db: TenantDB) -> PolicyOut:
    return PolicyOut.model_validate(await service.create_policy(db, ctx.principal.user_id, body))


@router.patch("/aggregation-policies/{code}")
async def update_policy(code: str, body: PolicyUpdate, ctx: Manager, db: TenantDB) -> PolicyOut:
    return PolicyOut.model_validate(await service.update_policy(db, ctx.principal.user_id, code, body))


# ---------------------------------------------------------------- weighting templates


@router.get("/weighting-templates")
async def list_weightings(_: Reader, db: TenantDB) -> list[WeightingOut]:
    return [WeightingOut.model_validate(w) for w in await service.list_weightings(db)]


@router.post("/weighting-templates", status_code=status.HTTP_201_CREATED)
async def create_weighting(body: WeightingIn, ctx: Manager, db: TenantDB) -> WeightingOut:
    """Weights must add up to 1, e.g. KJSEA: KPSEA 0.2, SBA 0.2, KJSEA 0.6."""
    return WeightingOut.model_validate(await service.create_weighting(db, ctx.principal.user_id, body))


@router.put("/weighting-templates/{weighting_id}")
async def update_weighting(weighting_id: uuid.UUID, body: WeightingIn, ctx: Manager, db: TenantDB) -> WeightingOut:
    return WeightingOut.model_validate(await service.update_weighting(db, ctx.principal.user_id, weighting_id, body))


@router.delete("/weighting-templates/{weighting_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_weighting(weighting_id: uuid.UUID, ctx: Manager, db: TenantDB) -> None:
    await service.delete_weighting(db, ctx.principal.user_id, weighting_id)
