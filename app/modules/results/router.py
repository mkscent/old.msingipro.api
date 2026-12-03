"""Publishing and reading results (`/v1/exams/{id}/publish`, `/v1/exams/{id}/results`,
`/v1/learners/{id}/results`), behind `module.exams`."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, status

from app.context import Ctx, RequestContext, require, require_flag
from app.core.errors import ProblemError
from app.core.queue import get_queue
from app.modules.exams.schemas import PublishStarted
from app.modules.results import service
from app.modules.results.schemas import ExamResults, LearnerExamResult, PublishIn, RemarksIn, RemarksSaved
from app.tenants.resolve import TenantDB

router = APIRouter(prefix="/v1", tags=["results"], dependencies=[Depends(require_flag("module.exams"))])

Reader = Annotated[RequestContext, Depends(require("exams:read"))]
Publisher = Annotated[RequestContext, Depends(require("results:publish"))]


@router.post("/exams/{exam_id}/publish", status_code=status.HTTP_202_ACCEPTED)
async def publish(
    exam_id: uuid.UUID, ctx: Publisher, db: TenantDB, background: BackgroundTasks, body: PublishIn | None = None
) -> PublishStarted:
    """Compute and publish a locked exam's results. Poll the job; the exam turns `published`.
    Publishing again after an unlock recomputes with the same scheme versions."""
    notify = bool(body and body.notify_parents)
    if notify and not ctx.enabled("module.sms"):
        raise ProblemError(422, "sms_disabled", "SMS is not enabled for this school")
    job = await service.start_publish(db, ctx.principal.user_id, exam_id, notify)
    # After commit, so the worker always finds the job row.
    background.add_task(service.enqueue, get_queue(), ctx.tenant.id, job.id)
    return PublishStarted(job_id=job.id, status_url=f"/v1/jobs/{job.id}")


@router.get("/exams/{exam_id}/results")
async def exam_results(
    exam_id: uuid.UUID, _: Reader, db: TenantDB, stream_id: uuid.UUID | None = None, grade_level_id: uuid.UUID | None = None
) -> ExamResults:
    """Published results, best first (by class position when the policy shows ranks)."""
    return await service.exam_results(db, exam_id, stream_id=stream_id, grade_level_id=grade_level_id)


@router.put("/exams/{exam_id}/remarks")
async def save_remarks(exam_id: uuid.UUID, body: RemarksIn, ctx: Ctx, db: TenantDB) -> RemarksSaved:
    """Report-card remarks: class teachers for their stream, the principal for anyone."""
    return RemarksSaved(saved=await service.save_remarks(db, ctx.principal, exam_id, body))


@router.get("/learners/{learner_id}/results", dependencies=[Depends(require("learners:read"))])
async def learner_results(learner_id: uuid.UUID, _: Reader, db: TenantDB) -> list[LearnerExamResult]:
    """Every published result of one learner, newest first."""
    return await service.learner_results(db, learner_id)
