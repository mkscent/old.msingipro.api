"""Exams and mark entry (`/v1/exams`), behind `module.exams`.

The deputy sets up and locks exams (`exams:manage`); teachers enter marks for the
streams and subjects they are allocated (`marks:write`); unlocking needs
`marks:unlock` and a reason; the principal publishes (`results:publish`).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status

from app.context import Ctx, RequestContext, require, require_flag
from app.core.errors import ProblemError
from app.core.pagination import Page, PageParams, page_params
from app.core.queue import get_queue
from app.core.redis import get_redis
from app.modules.exams import service
from app.modules.exams.models import EXAM_STATUSES
from app.modules.exams.schemas import (
    BatchSaved,
    ExamCreate,
    ExamDetail,
    ExamSummary,
    ExamUpdate,
    MarksBatch,
    MarksGrid,
    ProgressOut,
    SubjectsAdd,
    UnlockIn,
)
from app.modules.sms import service as sms
from app.modules.sms.schemas import CampaignOut
from app.modules.structure.service import current_year_and_term
from app.tenants.resolve import TenantDB

router = APIRouter(prefix="/v1/exams", tags=["exams"], dependencies=[Depends(require_flag("module.exams"))])

Reader = Annotated[RequestContext, Depends(require("exams:read"))]
Manager = Annotated[RequestContext, Depends(require("exams:manage"))]
MarksReader = Annotated[RequestContext, Depends(require("marks:read"))]
Unlocker = Annotated[RequestContext, Depends(require("marks:unlock"))]
Params = Annotated[PageParams, Depends(page_params)]


@router.get("")
async def list_exams(
    _: Reader,
    db: TenantDB,
    params: Params,
    term_id: Annotated[uuid.UUID | None, Query(description="Default: current term")] = None,
    status_: Annotated[str | None, Query(alias="status", pattern=f"^({'|'.join(EXAM_STATUSES)})$")] = None,
    grade_level_id: uuid.UUID | None = None,
) -> Page[ExamSummary]:
    if term_id is None:
        _, term_id = await current_year_and_term(db)
    return await service.list_exams(db, params, term_id=term_id, status=status_, grade_level_id=grade_level_id)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_exam(body: ExamCreate, ctx: Manager, db: TenantDB) -> ExamDetail:
    """Create an exam for a term and classes; each subject is added to every chosen class it is
    taught in, with its papers (default: one paper out of 100)."""
    _, term_id = await current_year_and_term(db)
    exam = await service.create_exam(db, ctx.principal.user_id, body, term_id)
    return await service.exam_detail(db, exam.id)


@router.get("/{exam_id}")
async def get_exam(exam_id: uuid.UUID, _: Reader, db: TenantDB) -> ExamDetail:
    return await service.exam_detail(db, exam_id)


@router.patch("/{exam_id}")
async def update_exam(exam_id: uuid.UUID, body: ExamUpdate, ctx: Manager, db: TenantDB) -> ExamDetail:
    await service.update_exam(db, ctx.principal.user_id, exam_id, body)
    return await service.exam_detail(db, exam_id)


@router.delete("/{exam_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_exam(exam_id: uuid.UUID, ctx: Manager, db: TenantDB) -> None:
    """Only exams with no marks and no published results."""
    await service.delete_exam(db, ctx.principal.user_id, exam_id)


@router.post("/{exam_id}/subjects", status_code=status.HTTP_201_CREATED)
async def add_subjects(exam_id: uuid.UUID, body: SubjectsAdd, ctx: Manager, db: TenantDB) -> ExamDetail:
    await service.add_subjects(db, ctx.principal.user_id, exam_id, body.subjects)
    return await service.exam_detail(db, exam_id)


@router.delete("/{exam_id}/subjects/{exam_subject_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_subject(exam_id: uuid.UUID, exam_subject_id: uuid.UUID, ctx: Manager, db: TenantDB) -> None:
    await service.remove_subject(db, ctx.principal.user_id, exam_id, exam_subject_id)


# ---------------------------------------------------------------- marks


@router.get("/{exam_id}/papers/{paper_id}/marks")
async def marks_grid(
    exam_id: uuid.UUID, paper_id: uuid.UUID, ctx: MarksReader, db: TenantDB, stream_id: uuid.UUID | None = None
) -> MarksGrid:
    """The entry grid: every learner who takes the subject, with their mark (if any)."""
    return await service.marks_grid(db, ctx.principal, exam_id, paper_id, stream_id)


@router.put("/{exam_id}/marks")
async def save_marks(
    exam_id: uuid.UUID, body: MarksBatch, ctx: Ctx, db: TenantDB, background: BackgroundTasks
) -> BatchSaved:
    """Save up to 500 marks of one paper at once (autosave). All or nothing: if any row is
    rejected, the 422 lists each problem and nothing is saved. Teachers may save only for
    their allocated streams; exam managers for any."""
    if not (ctx.principal.has("marks:write") or ctx.principal.has(service.MANAGE)):
        raise ProblemError(403, "forbidden", "Missing permission marks:write")
    result = await service.save_marks(db, ctx.principal, exam_id, body)
    background.add_task(service.invalidate_progress, get_redis(), ctx.tenant.id, exam_id)
    return result


@router.get("/{exam_id}/progress", response_model=ProgressOut)
async def progress(exam_id: uuid.UUID, ctx: Reader, db: TenantDB) -> Response:
    """Mark-entry completion per subject and stream, least complete first (cached up to 60 s)."""
    raw = await service.progress_json(db, get_redis(), ctx.tenant.id, exam_id)
    return Response(content=raw, media_type="application/json")


@router.post("/{exam_id}/reminders", status_code=status.HTTP_202_ACCEPTED)
async def remind_teachers(exam_id: uuid.UUID, ctx: Manager, db: TenantDB, background: BackgroundTasks) -> CampaignOut:
    """SMS every allocated teacher who still has missing marks, with how many subject-streams."""
    if not ctx.enabled("module.sms"):
        raise ProblemError(422, "sms_disabled", "SMS is not enabled for this school")
    exam = await service.get_exam(db, exam_id)
    if exam.status != "open":
        raise ProblemError(409, f"exam_{exam.status}", "Mark entry is closed for this exam")
    counts = await service.missing_marks_by_teacher(db, exam)
    if not counts:
        raise ProblemError(409, "nothing_missing", "No allocated teacher has missing marks")
    campaign = await sms.remind_missing_marks(db, ctx.principal.user_id, exam_id, counts)
    background.add_task(sms.enqueue_campaign, get_queue(), ctx.tenant.id, campaign.id)
    return CampaignOut.model_validate(campaign)


# ---------------------------------------------------------------- lock / unlock


@router.post("/{exam_id}/lock")
async def lock(exam_id: uuid.UUID, ctx: Manager, db: TenantDB) -> ExamDetail:
    """Close mark entry. The principal can then publish."""
    await service.lock(db, ctx.principal.user_id, exam_id)
    return await service.exam_detail(db, exam_id)


@router.post("/{exam_id}/unlock")
async def unlock(exam_id: uuid.UUID, body: UnlockIn, ctx: Unlocker, db: TenantDB) -> ExamDetail:
    """Reopen entry with a reason. Every mark changed until the next lock records it."""
    await service.unlock(db, ctx.principal.user_id, exam_id, body.reason)
    return await service.exam_detail(db, exam_id)
