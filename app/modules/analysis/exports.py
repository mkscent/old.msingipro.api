import asyncio
import io
import logging
import uuid
from html import escape
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import _load_access
from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.logging import audit
from app.core.storage import get_storage
from app.flags import service as flags
from app.jobs.models import Job
from app.modules.analysis import service
from app.modules.analysis.schemas import ExamAnalysis, ExportIn, ExportOut, MeritRow
from app.modules.results.models import Result
from app.tenants.resolve import TenantInfo

logger = logging.getLogger(__name__)
JOB_NAME = "export_analysis"
JOB_KIND = "analysis_export"


async def start(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, data: ExportIn) -> Job:
    await service.published(db, exam_id)
    await service.check_scope(db, data.grade_level_id, data.stream_id)
    job = Job(kind=JOB_KIND, created_by=actor, params={"exam_id": str(exam_id), **data.model_dump(mode="json")})
    db.add(job)
    await db.flush()
    audit("analysis.export_started", actor=actor, exam_id=exam_id, job_id=job.id, format=data.format)
    return job


async def status(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, job_id: uuid.UUID) -> ExportOut:
    job = await db.get(Job, job_id)
    if job is None or job.kind != JOB_KIND or job.created_by != actor or job.params.get("exam_id") != str(exam_id):
        raise ProblemError(404, "job_not_found", "No such export")
    out = ExportOut(job_id=job.id, status=job.status, status_url=f"/v1/exams/{exam_id}/analysis/exports/{job.id}", error=job.error)
    if job.status == "succeeded" and job.result:
        # An exam unlocked after an export must not issue new download links.
        _, snapshot, _, _ = await service.published(db, exam_id)
        if job.result.get("published_at") != snapshot.published_at.isoformat() or job.result.get("publish_count") != snapshot.publish_count:
            raise ProblemError(409, "export_outdated", "Results have been republished; generate a new export")
        out.download_url = await get_storage().url(job.result["file_key"], filename=f"analysis-{exam_id}.{job.params['format']}")
    return out


def tables(analysis: ExamAnalysis, merit: list[MeritRow]) -> list[tuple[str, list[str], list[list[Any]]]]:
    """One projection for both formats; prohibited columns never enter either file."""
    output = []
    for title, groups in (("Classes", analysis.classes), ("Streams", analysis.streams)):
        headers = ["Class", "Stream", "Learners", "Complete", "Incomplete"]
        if analysis.show_mean:
            headers += ["Mean points", "Mean percent", "Average deviation"]
        rows = [[group.grade_level_name, group.stream_name or "All", group.learners, group.complete, group.incomplete]
                + ([group.mean_points, group.mean_pct, group.average_deviation] if analysis.show_mean else []) for group in groups]
        output.append((title, headers, rows))
    headers = ["Class", "Stream", "Subject code", "Subject", "Entries", "Present"]
    if analysis.show_mean:
        headers += ["Mean percent", "Mean points"]
    output.append(("Subjects", headers, [
        [subject.grade_level_name, subject.stream_name or "All", subject.subject_code, subject.subject_name, subject.entries, subject.present]
        + ([subject.mean_pct, subject.mean_points] if analysis.show_mean else []) for subject in analysis.subjects]))
    distributions = []
    for subject in analysis.subjects:
        for kind, counts in (("Status", subject.status_counts), ("Grade", subject.grade_distribution), ("Level", subject.level_distribution)):
            distributions += [[subject.grade_level_name, subject.stream_name or "All", subject.subject_name, kind, code, count]
                              for code, count in counts.items()]
    output.append(("Distributions", ["Class", "Stream", "Subject", "Distribution", "Code", "Learners"], distributions))
    if analysis.show_mean:
        overall = [[group.grade_level_name, group.stream_name or "All", code, count]
                   for group in [*analysis.classes, *analysis.streams] for code, count in (group.grade_distribution or {}).items()]
        output.append(("Overall grades", ["Class", "Stream", "Grade", "Learners"], overall))
    if analysis.show_rank:
        headers = ["Class", "Stream", "Admission no", "Learner", "Complete", "Class position", "Stream position",
                   "Mean points", "Mean percent", "Mean grade", "Deviation", "Previous exam"]

        def row(item):
            return [item.grade_level_name, item.stream_name, item.admission_no, item.name, item.complete,
                    item.class_position, item.stream_position, item.mean_points, item.mean_pct, item.mean_grade,
                    item.deviation, str(item.previous_exam_id) if item.previous_exam_id else None]

        output.append(("Merit list", headers, [row(item) for item in merit]))
        improved = sorted((item for item in merit if item.complete and item.deviation is not None and item.deviation > 0
                           and item.previous_exam_id is not None), key=lambda item: (str(item.grade_level_id), -item.deviation, str(item.learner_id)))
        output.append(("Most improved", headers, [row(item) for item in improved]))
    return output


def render_xlsx(analysis: ExamAnalysis, merit: list[MeritRow]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    workbook = Workbook(write_only=True)

    def append(sheet, values):
        cells = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                # Names, codes and school text must stay literal, including
                # leading '=' strings that spreadsheets would execute as formulas.
                cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)

    meta = workbook.create_sheet("Exam")
    for values in (["Exam", analysis.exam_name], ["Exam ID", str(analysis.exam_id)],
                   ["Published at (UTC)", analysis.published_at.isoformat()], ["Curriculum", analysis.curriculum_code]):
        append(meta, values)
    for name, headers, rows in tables(analysis, merit):
        sheet = workbook.create_sheet(name)
        sheet.freeze_panes = "A2"
        append(sheet, headers)
        for values in rows:
            append(sheet, values)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def render_pdf(analysis: ExamAnalysis, merit: list[MeritRow]) -> bytes:
    from weasyprint import HTML

    def text(value):
        return escape(str(value)) if value is not None else "–"

    parts = ["""<!doctype html><html><head><meta charset="utf-8"><style>
      @page { size: A4 landscape; margin: 12mm; @bottom-center { content: counter(page); } }
      body { font-family: 'DejaVu Sans', sans-serif; font-size: 8pt; color: #111827; }
      table { border-collapse: collapse; width: 100%; margin-bottom: 12px; }
      th, td { border: 1px solid #9ca3af; padding: 4px; overflow-wrap: anywhere; }
      th { background: #f3f4f6; text-align: left; } thead { display: table-header-group; }
      tr { break-inside: avoid; } h2 { break-after: avoid; }
      </style></head><body>""",
      f"<h1>{text(analysis.exam_name)} — Analysis</h1><p>Published: {text(analysis.published_at.isoformat())} (UTC)</p>"]
    for name, headers, rows in tables(analysis, merit):
        parts.append(f"<h2>{text(name)}</h2><table><thead><tr>" + "".join(f"<th>{text(header)}</th>" for header in headers) + "</tr></thead><tbody>")
        for row in rows:
            parts.append("<tr>" + "".join(f"<td>{text(value)}</td>" for value in row) + "</tr>")
        parts.append("</tbody></table>")
    parts.append("</body></html>")
    return HTML(string="".join(parts)).write_pdf()


async def run(tenant: TenantInfo, job_id: uuid.UUID) -> None:
    async with transaction(tenant.schema_name) as db:
        job = await db.get(Job, job_id, with_for_update=True)
        if job is None or job.kind != JOB_KIND or job.status != "queued":
            return
        params, actor = job.params, job.created_by
        job.status, job.started_at = "running", func.now()
        await db.flush()
    try:
        values = (await flags.get_snapshot(tenant.id, tenant.plan)).for_user(actor)
        access = await _load_access(tenant, actor)
        if tenant.status != "active" and tenant.status != "trial":
            raise ProblemError(423, "tenant_suspended", "This school is suspended")
        if not values.get("module.analysis") or not values.get("module.exams"):
            raise ProblemError(404, "analysis_disabled", "Analysis is not enabled for this school")
        if not access or access["status"] == "disabled" or "analysis:read" not in access["permissions"]:
            raise ProblemError(403, "forbidden", "Analysis permission has been removed")
        exam_id = uuid.UUID(params["exam_id"])
        data = ExportIn.model_validate(params)
        async with transaction(tenant.schema_name) as db:
            analysis = await service.summary(db, exam_id, grade_level_id=data.grade_level_id, stream_id=data.stream_id)
            _, snapshot, _, _ = await service.published(db, exam_id)
            publish_count = snapshot.publish_count
            merit = []
            if analysis.show_rank:
                stmt, key = service.merit_statement(exam_id, data.grade_level_id, data.stream_id)
                merit = [service.merit_out(row) for row in (await db.execute(stmt.order_by(Result.grade_level_id, key, Result.id))).all()]
        renderer = render_xlsx if data.format == "xlsx" else render_pdf
        content = await asyncio.to_thread(renderer, analysis, merit)
        file_key = f"t/{tenant.id}/analysis/{job_id}.{data.format}"
        mime = "application/pdf" if data.format == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        await get_storage().put(file_key, content, mime)
        result = {"file_key": file_key, "published_at": analysis.published_at.isoformat(), "publish_count": publish_count}
        async with transaction(tenant.schema_name) as db:
            await db.execute(update(Job).where(Job.id == job_id).values(status="succeeded", result=result, finished_at=func.now()))
        audit("analysis.export_finished", actor=actor, job_id=job_id, exam_id=exam_id)
    except Exception as exc:
        logger.exception("analysis.export_failed job_id=%s", job_id)
        error = exc.detail if isinstance(exc, ProblemError) else "The export failed; try again or contact support"
        async with transaction(tenant.schema_name) as db:
            await db.execute(update(Job).where(Job.id == job_id).values(status="failed", error=error, finished_at=func.now()))
