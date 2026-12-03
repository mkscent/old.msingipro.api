"""Job status (`/v1/jobs`). Clients poll a job started elsewhere (e.g. a learner import)."""

import csv
import io
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.context import Ctx
from app.core.errors import ProblemError
from app.jobs.models import Job
from app.tenants.resolve import TenantDB

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    status: str
    params: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


async def _get(db: TenantDB, ctx: Ctx, job_id: uuid.UUID) -> Job:
    job = await db.get(Job, job_id)
    # Users see their own jobs; support sessions can see any.
    if job is None or (job.created_by != ctx.principal.user_id and not ctx.principal.is_support):
        raise ProblemError(404, "job_not_found", "No such job")
    return job


@router.get("")
async def list_jobs(
    ctx: Ctx, db: TenantDB, kind: str | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20
) -> list[JobOut]:
    stmt = select(Job).where(Job.created_by == ctx.principal.user_id).order_by(Job.created_at.desc()).limit(limit)
    if kind:
        stmt = stmt.where(Job.kind == kind)
    return [JobOut.model_validate(j) for j in await db.scalars(stmt)]


@router.get("/{job_id}")
async def get_job(job_id: uuid.UUID, ctx: Ctx, db: TenantDB) -> JobOut:
    return JobOut.model_validate(await _get(db, ctx, job_id))


@router.get("/{job_id}/errors.csv", response_class=Response)
async def job_errors_csv(job_id: uuid.UUID, ctx: Ctx, db: TenantDB) -> Response:
    """Row-level errors of an import, as CSV (row, column, value, message)."""
    job = await _get(db, ctx, job_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["row", "column", "value", "message"])
    for e in (job.result or {}).get("errors", []):
        writer.writerow([e.get("row"), e.get("column"), e.get("value"), e.get("message")])
    return Response(
        out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="import-errors-{job_id}.csv"'},
    )
