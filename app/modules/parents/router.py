import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, status
from pydantic import BaseModel
from sqlalchemy import select

from app.auth.service import perms_key
from app.context import Ctx, RequestContext, require, require_flag
from app.core.errors import ProblemError
from app.core.pagination import Page, PageParams, page_params
from app.core.redis import get_redis
from app.modules.exams.models import Exam
from app.modules.parents import service
from app.modules.people.schemas import LearnerSummary
from app.modules.reports import service as reports
from app.modules.reports.schemas import CardOut
from app.modules.results import service as results
from app.modules.results.schemas import LearnerExamResult
from app.tenants.resolve import TenantDB

router = APIRouter(prefix="/v1", tags=["parent portal"], dependencies=[Depends(require_flag("module.parent_portal"))])
Admin = Annotated[RequestContext, Depends(require("users:manage"))]


class PortalAccount(BaseModel):
    user_id: uuid.UUID


async def parent(ctx: Ctx) -> RequestContext:
    if ctx.principal.is_support or not ctx.principal.has("own_learners:read"):
        raise ProblemError(403, "forbidden", "Missing permission own_learners:read")
    return ctx


Parent = Annotated[RequestContext, Depends(parent)]


@router.post("/guardians/{guardian_id}/portal-account")
async def enable_account(guardian_id: uuid.UUID, ctx: Admin, db: TenantDB, background: BackgroundTasks) -> PortalAccount:
    """School-approved account link. New accounts use the existing phone OTP login.

    Existing staff accounts keep their password, roles and normal login flow.
    Repeating the request returns the same account.
    """
    user_id = await service.enable_account(db, ctx.principal.user_id, guardian_id)
    background.add_task(get_redis().delete, perms_key(ctx.tenant, user_id))
    return PortalAccount(user_id=user_id)


@router.delete("/guardians/{guardian_id}/portal-account", status_code=status.HTTP_204_NO_CONTENT)
async def disable_account(guardian_id: uuid.UUID, ctx: Admin, db: TenantDB) -> None:
    """Remove learner access immediately, preserving the user's other roles."""
    await service.disable_account(db, ctx.principal.user_id, guardian_id)


@router.get("/parent/learners", dependencies=[Depends(require_flag("module.students"))])
async def learners(ctx: Parent, db: TenantDB, params: Annotated[PageParams, Depends(page_params)]) -> Page[LearnerSummary]:
    return await service.list_learners(db, ctx.principal.user_id, params)


@router.get("/parent/learners/{learner_id}", dependencies=[Depends(require_flag("module.students"))])
async def learner(learner_id: uuid.UUID, ctx: Parent, db: TenantDB) -> LearnerSummary:
    return LearnerSummary.model_validate(await service.own_learner(db, ctx.principal.user_id, learner_id))


@router.get("/parent/learners/{learner_id}/results", dependencies=[Depends(require_flag("module.exams"))])
async def learner_results(learner_id: uuid.UUID, ctx: Parent, db: TenantDB) -> list[LearnerExamResult]:
    learner = await service.own_learner(db, ctx.principal.user_id, learner_id)
    history = await results.learner_results(db, learner_id)
    for item in history:
        item.result.admission_no = learner.admission_no
        item.result.name = " ".join(part for part in (learner.first_name, learner.middle_name, learner.last_name) if part)
    return history


@router.get("/parent/learners/{learner_id}/report-cards", dependencies=[Depends(require_flag("module.report_cards"))])
async def report_cards(learner_id: uuid.UUID, exam_id: uuid.UUID, ctx: Parent, db: TenantDB) -> list[CardOut]:
    """Signed links for this learner only; an unlocked/unpublished exam is hidden."""
    await service.own_learner(db, ctx.principal.user_id, learner_id)
    if not await db.scalar(select(Exam.id).where(Exam.id == exam_id, Exam.status == "published")):
        raise ProblemError(404, "exam_not_found", "No published exam found")
    rows = await reports.card_urls(db, exam_id, ctx.tenant.slug, stream_id=None, learner_id=learner_id)
    return [CardOut(**row) for row in rows]
