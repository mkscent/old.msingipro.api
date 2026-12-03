"""Learners, staff and teaching allocations. All behind the `module.students` flag."""

import asyncio
import json
import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, UploadFile, status
from sqlalchemy import select

from app.context import Ctx, RequestContext, require, require_flag
from app.core.errors import ProblemError
from app.core.logging import audit
from app.core.pagination import Page, PageParams, page_params
from app.core.queue import get_queue
from app.jobs.models import Job
from app.modules.people import importer, service
from app.modules.people.models import LEARNER_STATUSES
from app.modules.people.schemas import (
    AllocationIn,
    AllocationOut,
    ExitIn,
    GuardianIn,
    ImportField,
    ImportStart,
    ImportStarted,
    LearnerCreate,
    LearnerDetail,
    LearnerSummary,
    LearnerUpdate,
    PlacementIn,
    PromotionIn,
    PromotionOut,
    StaffCreate,
    StaffOut,
    StaffUpdate,
    SubjectsIn,
    UploadOut,
)
from app.modules.structure.models import GradeLevel, Stream
from app.tenants.resolve import TenantDB

router = APIRouter(prefix="/v1", dependencies=[Depends(require_flag("module.students"))])

LearnersRead = Annotated[RequestContext, Depends(require("learners:read"))]
LearnersWrite = Annotated[RequestContext, Depends(require("learners:write"))]
StaffRead = Annotated[RequestContext, Depends(require("staff:read"))]
StaffWrite = Annotated[RequestContext, Depends(require("staff:write"))]
Allocator = Annotated[RequestContext, Depends(require("allocations:manage"))]
Params = Annotated[PageParams, Depends(page_params)]


# ---------------------------------------------------------------- learners

@router.get("/learners", tags=["learners"])
async def list_learners(
    _: LearnersRead,
    db: TenantDB,
    params: Params,
    stream_id: uuid.UUID | None = None,
    grade_level_id: uuid.UUID | None = None,
    status_: Annotated[str | None, Query(alias="status", pattern=f"^({'|'.join(LEARNER_STATUSES)})$")] = "active",
    q: Annotated[str | None, Query(max_length=60, description="Admission number or name prefix")] = None,
) -> Page[LearnerSummary]:
    return await service.list_learners(db, params, stream_id=stream_id, grade_level_id=grade_level_id, status=status_, q=q)


@router.post("/learners", status_code=status.HTTP_201_CREATED, tags=["learners"])
async def create_learner(body: LearnerCreate, ctx: LearnersWrite, db: TenantDB) -> LearnerDetail:
    learner = await service.create_learner(db, ctx.principal.user_id, body, ctx.flag("limits.max_learners"))
    return await service.learner_detail(db, learner.id, ctx.principal.user_id)


@router.get("/learners/{learner_id}", tags=["learners"])
async def get_learner(learner_id: uuid.UUID, ctx: LearnersRead, db: TenantDB) -> LearnerDetail:
    return await service.learner_detail(db, learner_id, ctx.principal.user_id)


@router.patch("/learners/{learner_id}", tags=["learners"])
async def update_learner(learner_id: uuid.UUID, body: LearnerUpdate, ctx: LearnersWrite, db: TenantDB) -> LearnerDetail:
    await service.update_learner(db, ctx.principal.user_id, learner_id, body)
    return await service.learner_detail(db, learner_id, ctx.principal.user_id)


@router.post("/learners/{learner_id}/guardians", status_code=status.HTTP_201_CREATED, tags=["learners"])
async def add_guardian(learner_id: uuid.UUID, body: GuardianIn, ctx: LearnersWrite, db: TenantDB) -> LearnerDetail:
    await service.add_guardian(db, ctx.principal.user_id, learner_id, body)
    return await service.learner_detail(db, learner_id, ctx.principal.user_id)


@router.delete("/learners/{learner_id}/guardians/{guardian_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["learners"])
async def remove_guardian(learner_id: uuid.UUID, guardian_id: uuid.UUID, ctx: LearnersWrite, db: TenantDB) -> None:
    await service.remove_guardian(db, ctx.principal.user_id, learner_id, guardian_id)


@router.post("/learners/{learner_id}/placement", tags=["learners"])
async def place_learner(learner_id: uuid.UUID, body: PlacementIn, ctx: LearnersWrite, db: TenantDB) -> LearnerDetail:
    """Move to another stream (or repeat / transfer in). The previous placement is closed, not overwritten."""
    await service.place_learner(db, ctx.principal.user_id, learner_id, body)
    return await service.learner_detail(db, learner_id, ctx.principal.user_id)


@router.post("/learners/{learner_id}/exit", tags=["learners"])
async def exit_learner(learner_id: uuid.UUID, body: ExitIn, ctx: LearnersWrite, db: TenantDB) -> LearnerDetail:
    await service.exit_learner(db, ctx.principal.user_id, learner_id, body)
    return await service.learner_detail(db, learner_id, ctx.principal.user_id)


@router.put("/learners/{learner_id}/subjects", tags=["learners"])
async def set_subjects(learner_id: uuid.UUID, body: SubjectsIn, ctx: LearnersWrite, db: TenantDB) -> list[uuid.UUID]:
    """Optional subjects for the year (compulsory subjects are implied)."""
    return await service.set_subjects(db, ctx.principal.user_id, learner_id, body)


@router.post("/promotions", tags=["learners"])
async def promote(body: PromotionIn, ctx: LearnersWrite, db: TenantDB) -> PromotionOut:
    """Year-end promotion into same-named streams of the next class; top classes graduate.
    Run with `dry_run: true` first (the default) to see counts and any missing streams."""
    return await service.promote(db, ctx.principal.user_id, body)


# ---------------------------------------------------------------- staff

@router.get("/staff", tags=["staff"])
async def list_staff(
    _: StaffRead,
    db: TenantDB,
    params: Params,
    status_: Annotated[str | None, Query(alias="status", pattern="^(active|left)$")] = "active",
    q: Annotated[str | None, Query(max_length=60)] = None,
) -> Page[StaffOut]:
    return await service.list_staff(db, params, status=status_, q=q)


@router.post("/staff", status_code=status.HTTP_201_CREATED, tags=["staff"])
async def create_staff(body: StaffCreate, ctx: StaffWrite, db: TenantDB) -> StaffOut:
    if body.login and not ctx.principal.has("users:manage"):
        raise ProblemError(403, "forbidden", "Creating a login needs users:manage")
    return StaffOut.model_validate(await service.create_staff(db, ctx.principal.user_id, body))


@router.get("/staff/{staff_id}", tags=["staff"])
async def get_staff(staff_id: uuid.UUID, _: StaffRead, db: TenantDB) -> StaffOut:
    return StaffOut.model_validate(await service.get_staff(db, staff_id))


@router.patch("/staff/{staff_id}", tags=["staff"])
async def update_staff(staff_id: uuid.UUID, body: StaffUpdate, ctx: StaffWrite, db: TenantDB) -> StaffOut:
    return StaffOut.model_validate(await service.update_staff(db, ctx.principal.user_id, staff_id, body))


# ---------------------------------------------------------------- teaching allocations

@router.get("/allocations", tags=["allocations"])
async def list_allocations(
    _: StaffRead,
    db: TenantDB,
    term_id: Annotated[uuid.UUID | None, Query(description="Default: current term")] = None,
    stream_id: uuid.UUID | None = None,
    staff_id: uuid.UUID | None = None,
) -> list[AllocationOut]:
    rows = await service.list_allocations(db, term_id=term_id, stream_id=stream_id, staff_id=staff_id)
    return [AllocationOut.model_validate(a) for a in rows]


@router.post("/allocations", tags=["allocations"])
async def allocate(body: AllocationIn, ctx: Allocator, db: TenantDB) -> AllocationOut:
    """Assign a teacher to a subject in a stream for a term; replaces any existing teacher for that slot."""
    return AllocationOut.model_validate(await service.allocate(db, ctx.principal.user_id, body))


@router.delete("/allocations/{allocation_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["allocations"])
async def remove_allocation(allocation_id: uuid.UUID, ctx: Allocator, db: TenantDB) -> None:
    await service.remove_allocation(db, ctx.principal.user_id, allocation_id)


@router.get("/me/allocations", tags=["me"])
async def my_allocations(
    ctx: Ctx, db: TenantDB, term_id: Annotated[uuid.UUID | None, Query(description="Default: current term")] = None
) -> list[AllocationOut]:
    """What the signed-in teacher teaches (empty if the user is not linked to a staff record)."""
    staff_id = None if ctx.principal.is_support else await service.staff_id_for_user(db, ctx.principal.user_id)
    if staff_id is None:
        return []
    return [AllocationOut.model_validate(a) for a in await service.list_allocations(db, term_id=term_id, stream_id=None, staff_id=staff_id)]



# ---------------------------------------------------------------- bulk import

@router.get("/learners/import/template.xlsx", tags=["import"], response_class=Response)
async def import_template(_: LearnersWrite, db: TenantDB) -> Response:
    """The import template, with this school's classes and streams listed."""
    rows = (
        await db.execute(
            select(GradeLevel.name, Stream.name)
            .join(Stream, Stream.grade_level_id == GradeLevel.id)
            .where(Stream.is_active, GradeLevel.is_active)
            .order_by(GradeLevel.sort_order, Stream.name)
        )
    ).all()
    data = await asyncio.to_thread(importer.build_template, [tuple(r) for r in rows])
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="learners-import-template.xlsx"'},
    )


@router.post("/learners/import/uploads", status_code=status.HTTP_201_CREATED, tags=["import"])
async def upload_import_file(file: UploadFile, ctx: LearnersWrite) -> UploadOut:
    """Step 1: upload the .xlsx/.csv once. Returns its headers and a suggested column mapping."""
    data = await file.read(importer.MAX_BYTES + 1)
    if len(data) > importer.MAX_BYTES:
        raise ProblemError(413, "file_too_large", f"Files may be at most {importer.MAX_BYTES // (1024 * 1024)} MB")
    filename = file.filename or "upload"
    try:
        headers, rows = await asyncio.to_thread(importer.read_table, data, filename)
    except importer.FileError as exc:
        raise ProblemError(422, "unreadable_file", str(exc)) from exc

    upload_id = uuid.uuid4()
    data_key, meta_key = importer.upload_keys(ctx.tenant.id, upload_id)
    meta = {"filename": filename, "headers": headers, "rows": len(rows), "user_id": str(ctx.principal.user_id)}
    queue = get_queue()  # byte-safe Redis client
    async with queue.pipeline(transaction=False) as pipe:
        pipe.set(data_key, data, ex=importer.UPLOAD_TTL_S)
        pipe.set(meta_key, json.dumps(meta), ex=importer.UPLOAD_TTL_S)
        await pipe.execute()
    return UploadOut(
        upload_id=upload_id,
        filename=filename,
        rows=len(rows),
        headers=headers,
        suggested_mapping=importer.suggest_mapping(headers),
        fields={f: ImportField(label=label, required=req, help=help_) for f, (label, req, help_) in importer.FIELDS.items()},
        expires_in=importer.UPLOAD_TTL_S,
    )


@router.post("/learners/import", status_code=status.HTTP_202_ACCEPTED, tags=["import"])
async def start_import(
    body: ImportStart, request: Request, ctx: LearnersWrite, db: TenantDB, background: BackgroundTasks
) -> ImportStarted:
    """Step 2: validate (dry run, the default) or import. Poll the job; nothing is written if any row is invalid."""
    _, meta_key = importer.upload_keys(ctx.tenant.id, body.upload_id)
    raw = await get_queue().get(meta_key)
    if raw is None:
        raise ProblemError(404, "upload_not_found", "Upload not found or expired; upload the file again")
    meta = json.loads(raw)
    if meta["user_id"] != str(ctx.principal.user_id):
        raise ProblemError(404, "upload_not_found", "Upload not found or expired; upload the file again")

    mapping = body.mapping if body.mapping is not None else importer.suggest_mapping(meta["headers"])
    unknown = sorted({f for f in mapping.values() if f and f not in importer.FIELDS})
    if unknown:
        raise ProblemError(422, "unknown_field", f"Unknown field(s): {', '.join(unknown)}")
    used = [f for f in mapping.values() if f]
    if len(used) != len(set(used)):
        raise ProblemError(422, "duplicate_mapping", "Each field can be mapped from only one column")

    job = Job(
        kind=importer.JOB_KIND,
        created_by=ctx.principal.user_id,
        params={"upload_id": str(body.upload_id), "filename": meta["filename"], "rows": meta["rows"],
                "mapping": mapping, "dry_run": body.dry_run, "on_existing": body.on_existing},
    )
    db.add(job)
    await db.flush()
    audit("learners.import_started", actor=ctx.principal.user_id, job_id=job.id, rows=meta["rows"], dry_run=body.dry_run)
    # After commit, so the worker always finds the job row.
    background.add_task(get_queue().enqueue_job, importer.JOB_NAME, str(ctx.tenant.id), str(job.id), _job_id=f"import:{job.id}")
    return ImportStarted(job_id=job.id, status_url=f"/v1/jobs/{job.id}")
