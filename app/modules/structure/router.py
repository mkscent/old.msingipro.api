"""School structure (`/v1/structure`, `/v1/academic-years`, `/v1/classes`, `/v1/streams`, `/v1/subjects`).

Any signed-in school user can read the structure; changes need `structure:manage`.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Response, status

from app.context import Ctx, RequestContext, require
from app.core.redis import get_redis
from app.modules.structure import service
from app.modules.structure.schemas import (
    AcademicYearCreate,
    AcademicYearOut,
    AcademicYearUpdate,
    CombinationCreate,
    CombinationOut,
    GradeLevelOut,
    GradeLevelUpdate,
    StreamCreate,
    StreamOut,
    StreamUpdate,
    StructureOut,
    SubjectCreate,
    SubjectOut,
    SubjectUpdate,
    TermIn,
    TermOut,
)
from app.tenants.resolve import TenantDB

router = APIRouter(prefix="/v1", tags=["structure"])

Manager = Annotated[RequestContext, Depends(require("structure:manage"))]


def _changed(ctx: RequestContext, background: BackgroundTasks) -> None:
    # After commit, so no reader re-caches the old structure.
    background.add_task(service.invalidate, get_redis(), ctx.tenant.id)


@router.get("/structure", response_model=StructureOut)
async def get_structure(ctx: Ctx, db: TenantDB) -> Response:
    """Years and terms, classes, streams, subjects, pathways and combinations in one cached response."""
    raw = await service.snapshot_json(db, get_redis(), ctx.tenant.id)
    return Response(content=raw, media_type="application/json")


@router.post("/academic-years", status_code=status.HTTP_201_CREATED)
async def create_year(body: AcademicYearCreate, ctx: Manager, db: TenantDB, background: BackgroundTasks) -> AcademicYearOut:
    year = await service.create_year(db, ctx.principal.user_id, body)
    _changed(ctx, background)
    snap = await service.build_snapshot(db)
    return next(y for y in snap.academic_years if y.id == year.id)


@router.patch("/academic-years/{year_id}")
async def update_year(
    year_id: uuid.UUID, body: AcademicYearUpdate, ctx: Manager, db: TenantDB, background: BackgroundTasks
) -> AcademicYearOut:
    await service.update_year(db, ctx.principal.user_id, year_id, body)
    _changed(ctx, background)
    snap = await service.build_snapshot(db)
    return next(y for y in snap.academic_years if y.id == year_id)


@router.put("/academic-years/{year_id}/terms/{number}")
async def save_term(
    year_id: uuid.UUID, number: int, body: TermIn, ctx: Manager, db: TenantDB, background: BackgroundTasks
) -> TermOut:
    body.number = number
    term = await service.upsert_term(db, ctx.principal.user_id, year_id, body)
    _changed(ctx, background)
    return TermOut.model_validate(term)


@router.patch("/classes/{level_id}")
async def update_class(
    level_id: uuid.UUID, body: GradeLevelUpdate, ctx: Manager, db: TenantDB, background: BackgroundTasks
) -> GradeLevelOut:
    level = await service.set_grade_level_active(db, ctx.principal.user_id, level_id, body.is_active)
    _changed(ctx, background)
    return GradeLevelOut.model_validate(level)


@router.post("/streams", status_code=status.HTTP_201_CREATED)
async def create_stream(body: StreamCreate, ctx: Manager, db: TenantDB, background: BackgroundTasks) -> StreamOut:
    stream = await service.create_stream(db, ctx.principal.user_id, body)
    _changed(ctx, background)
    return StreamOut.model_validate(stream)


@router.patch("/streams/{stream_id}")
async def update_stream(
    stream_id: uuid.UUID, body: StreamUpdate, ctx: Manager, db: TenantDB, background: BackgroundTasks
) -> StreamOut:
    stream = await service.update_stream(db, ctx.principal.user_id, stream_id, body)
    _changed(ctx, background)
    return StreamOut.model_validate(stream)


@router.post("/subjects", status_code=status.HTTP_201_CREATED)
async def create_subject(body: SubjectCreate, ctx: Manager, db: TenantDB, background: BackgroundTasks) -> SubjectOut:
    subject = await service.create_subject(db, ctx.principal.user_id, body)
    _changed(ctx, background)
    return SubjectOut.model_validate(subject)


@router.patch("/subjects/{subject_id}")
async def update_subject(
    subject_id: uuid.UUID, body: SubjectUpdate, ctx: Manager, db: TenantDB, background: BackgroundTasks
) -> SubjectOut:
    subject = await service.update_subject(db, ctx.principal.user_id, subject_id, body)
    _changed(ctx, background)
    return SubjectOut.model_validate(subject)


@router.post("/subject-combinations", status_code=status.HTTP_201_CREATED)
async def create_combination(
    body: CombinationCreate, ctx: Manager, db: TenantDB, background: BackgroundTasks
) -> CombinationOut:
    combo = await service.create_combination(db, ctx.principal.user_id, body)
    _changed(ctx, background)
    return CombinationOut.model_validate(combo)
