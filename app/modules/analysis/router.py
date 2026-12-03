import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status

from app.context import RequestContext, require, require_flag
from app.core.errors import ProblemError
from app.core.logging import audit
from app.core.pagination import Page, PageParams, page_params
from app.core.queue import get_queue
from app.modules.analysis import exports, service
from app.modules.analysis.schemas import ExamAnalysis, ExportIn, ExportOut, Leaders, MeritRow
from app.tenants.resolve import TenantDB

router = APIRouter(prefix="/v1/exams/{exam_id}/analysis", tags=["analysis"],
                   dependencies=[Depends(require_flag("module.analysis")), Depends(require_flag("module.exams"))])
Reader = Annotated[RequestContext, Depends(require("analysis:read"))]


@router.get("", response_model_exclude_none=True)
async def analysis(exam_id: uuid.UUID, ctx: Reader, db: TenantDB,
                   grade_level_id: uuid.UUID | None = None, stream_id: uuid.UUID | None = None) -> ExamAnalysis:
    """Counts, class/stream comparisons and subject distributions from published results.

    Means and overall-grade distributions are omitted under policy NONE. Subject
    status/grade/level counts remain available. Placement is the one at publication.
    """
    result = await service.summary(db, exam_id, grade_level_id=grade_level_id, stream_id=stream_id)
    audit("analysis.read", actor=ctx.principal.user_id, exam_id=exam_id, grade_level_id=grade_level_id, stream_id=stream_id)
    return result


@router.get("/merit-list", response_model_exclude_none=True)
async def merit_list(exam_id: uuid.UUID, ctx: Reader, db: TenantDB, params: Annotated[PageParams, Depends(page_params)],
                     grade_level_id: uuid.UUID | None = None, stream_id: uuid.UUID | None = None,
                     order: service.Order = "rank") -> Page[MeritRow]:
    """Published class ranks; order=improvement selects positive mean-point deviations.

    Ranks are never recomputed for a filtered stream. Cursors expire after
    republishing and cannot be reused for a different exam, filter or ordering.
    """
    result = await service.merit_list(db, exam_id, params, grade_level_id=grade_level_id, stream_id=stream_id, order=order)
    audit("analysis.merit_read", actor=ctx.principal.user_id, exam_id=exam_id, order=order)
    return result


@router.get("/leaders", response_model_exclude_none=True)
async def leaders(exam_id: uuid.UUID, ctx: Reader, db: TenantDB,
                  limit: Annotated[int, Query(ge=1, le=50)] = 10,
                  grade_level_id: uuid.UUID | None = None, stream_id: uuid.UUID | None = None) -> Leaders:
    """Top and most-improved complete learners, up to limit per class. Hidden when ranking is disabled."""
    result = await service.leaders(db, exam_id, limit, grade_level_id=grade_level_id, stream_id=stream_id)
    audit("analysis.leaders_read", actor=ctx.principal.user_id, exam_id=exam_id)
    return result


@router.post("/exports", status_code=status.HTTP_202_ACCEPTED, response_model_exclude_none=True)
async def start_export(exam_id: uuid.UUID, body: ExportIn, ctx: Reader, db: TenantDB, background: BackgroundTasks) -> ExportOut:
    """Queue an Excel/PDF export. Poll status_url for a fresh private download link."""
    if ctx.principal.is_support:
        raise ProblemError(403, "forbidden", "Support sessions cannot create exports")
    job = await exports.start(db, ctx.principal.user_id, exam_id, body)
    background.add_task(get_queue().enqueue_job, exports.JOB_NAME, str(ctx.tenant.id), str(job.id), _job_id=f"analysis:{job.id}")
    return ExportOut(job_id=job.id, status=job.status, status_url=f"/v1/exams/{exam_id}/analysis/exports/{job.id}")


@router.get("/exports/{job_id}", response_model_exclude_none=True)
async def export_status(exam_id: uuid.UUID, job_id: uuid.UUID, ctx: Reader, db: TenantDB) -> ExportOut:
    out = await exports.status(db, ctx.principal.user_id, exam_id, job_id)
    audit("analysis.export_read", actor=ctx.principal.user_id, exam_id=exam_id, job_id=job_id)
    return out
