"""Report cards: branding, batch PDF generation (worker) and links.

A batch renders each learner's card with WeasyPrint (in a thread, so the worker's event
loop stays free), stores it at `t/{tid}/report-cards/{exam_id}/{learner_id}.pdf`, and
joins every page into one printable PDF for the batch. Parents get a short link
(`/r/{code}`, 30 days) that redirects to a 15-minute signed URL.
"""

import asyncio
import base64
import logging
import secrets
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.logging import audit
from app.core.storage import content_type_for, get_storage
from app.flags import service as flags
from app.jobs.models import Job
from app.modules.exams.models import Exam
from app.modules.exams.service import get_exam
from app.modules.people.models import Learner
from app.modules.reports.models import ReportCard, ReportCardBatch, ReportCardTemplate
from app.modules.reports.schemas import BatchCreate, BrandingIn
from app.modules.results.models import Result, ResultRemark, ResultSnapshot, SubjectResult
from app.modules.sms import service as sms
from app.modules.structure.models import AcademicYear, GradeLevel, Stream, Subject, Term
from app.platform.models import Tenant
from app.tenants.resolve import TenantInfo

logger = logging.getLogger(__name__)

JOB_NAME = "generate_report_cards"
JOB_KIND = "report_cards"
SHARE_TTL = timedelta(days=30)
LOGO_MAX_BYTES = 512 * 1024
LOGO_TYPES = {"image/png": "png", "image/jpeg": "jpg"}
STATUS_LABELS = {"ABSENT": "Absent", "EXEMPT": "Exempt", "IRREGULAR": "Irregularity", "WITHHELD": "Withheld", "MISSING": "–"}

_templates = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=select_autoescape(["html"])
)


def card_key(tenant_id: uuid.UUID, exam_id: uuid.UUID, learner_id: uuid.UUID) -> str:
    return f"t/{tenant_id}/report-cards/{exam_id}/{learner_id}.pdf"


# ---------------------------------------------------------------- branding


async def get_branding(db: AsyncSession) -> ReportCardTemplate:
    """The single branding row, created empty on first use."""
    row = await db.scalar(select(ReportCardTemplate).limit(1))
    if row is None:
        row = ReportCardTemplate()
        db.add(row)
        await db.flush()
        await db.refresh(row)
    return row


async def save_branding(db: AsyncSession, actor: uuid.UUID, data: BrandingIn) -> ReportCardTemplate:
    row = await get_branding(db)
    changes = data.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(row, key, value)
    await db.flush()
    await db.refresh(row)
    audit("report_cards.branding_saved", actor=actor, fields=",".join(sorted(changes)))
    return row


async def save_logo(db: AsyncSession, tenant_id: uuid.UUID, actor: uuid.UUID, data: bytes, content_type: str) -> ReportCardTemplate:
    ext = LOGO_TYPES.get(content_type)
    if ext is None:
        raise ProblemError(415, "unsupported_logo", "The logo must be a PNG or JPEG image")
    if len(data) > LOGO_MAX_BYTES:
        raise ProblemError(413, "logo_too_large", "The logo may be at most 512 KB")
    signature_ok = data.startswith(b"\x89PNG\r\n\x1a\n") if ext == "png" else data.startswith(b"\xff\xd8")
    if not signature_ok:
        raise ProblemError(415, "unsupported_logo", "The file is not a valid PNG or JPEG image")
    key = f"t/{tenant_id}/branding/logo-{secrets.token_hex(4)}.{ext}"
    await get_storage().put(key, data, content_type)
    row = await get_branding(db)
    row.logo_key = key
    await db.flush()
    await db.refresh(row)
    audit("report_cards.logo_saved", actor=actor, bytes=len(data))
    return row


# ---------------------------------------------------------------- batches


async def start_batch(db: AsyncSession, actor: uuid.UUID, data: BatchCreate) -> ReportCardBatch:
    exam = await get_exam(db, data.exam_id)
    if exam.status != "published":
        raise ProblemError(409, "not_published", "Publish the exam's results before generating report cards")
    if data.stream_id and await db.get(Stream, data.stream_id) is None:
        raise ProblemError(422, "invalid_stream", "No such stream")
    job = Job(kind=JOB_KIND, created_by=actor, params={"exam_id": str(exam.id), "notify_parents": data.notify_parents})
    db.add(job)
    await db.flush()
    batch = ReportCardBatch(
        exam_id=exam.id, stream_id=data.stream_id, grade_level_id=data.grade_level_id, job_id=job.id, created_by=actor
    )
    db.add(batch)
    await db.flush()
    job.params = job.params | {"batch_id": str(batch.id)}
    audit("report_cards.batch_started", actor=actor, exam_id=exam.id, batch_id=batch.id)
    return batch


async def get_batch(db: AsyncSession, batch_id: uuid.UUID) -> ReportCardBatch:
    batch = await db.get(ReportCardBatch, batch_id)
    if batch is None:
        raise ProblemError(404, "batch_not_found", "No such report-card batch")
    return batch


def _name(first: str, middle: str | None, last: str) -> str:
    return " ".join(p for p in (first, middle, last) if p)


async def _card_contexts(db: AsyncSession, tenant: TenantInfo, exam: Exam, batch: ReportCardBatch) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Everything the template needs: one shared part and one part per learner."""
    snapshot = await db.get(ResultSnapshot, exam.id)
    if snapshot is None:
        raise ProblemError(409, "not_published", "The exam's results are not published")
    branding = await get_branding(db)
    school_name = branding.school_name or await db.scalar(select(Tenant.name).where(Tenant.id == tenant.id))
    term = (await db.execute(
        select(Term.name, AcademicYear.name).join(AcademicYear, AcademicYear.id == Term.academic_year_id).where(Term.id == exam.term_id)
    )).one()
    logo = None
    if branding.logo_key:
        data = await get_storage().get(branding.logo_key)
        if data:
            logo = f"data:{content_type_for(branding.logo_key)};base64,{base64.b64encode(data).decode()}"
    shared = {
        "school": {"name": school_name, "motto": branding.motto, "address": branding.address,
                   "contacts": branding.contacts, "principal_name": branding.principal_name},
        "logo": logo,
        "exam": {"name": exam.name, "term": term[0], "year": term[1]},
        "cbe": exam.curriculum_code == "CBE",
        # Goes into a CSS string inside <style>, unescaped: drop anything that could end either.
        "footer": "".join(ch for ch in (branding.footer_note or school_name or "") if ch not in '"\\<>\n'),
        "issued": datetime.now(UTC).strftime("%d %b %Y"),
    }

    stmt = (
        select(Result, Learner.admission_no, Learner.assessment_no, Learner.first_name, Learner.middle_name,
               Learner.last_name, Stream.name.label("stream"), GradeLevel.name.label("level"))
        .join(Learner, Learner.id == Result.learner_id)
        .join(Stream, Stream.id == Result.stream_id)
        .join(GradeLevel, GradeLevel.id == Result.grade_level_id)
        .where(Result.exam_id == exam.id)
        .order_by(GradeLevel.sort_order, Stream.name, Learner.last_name, Learner.first_name)
    )
    if batch.stream_id:
        stmt = stmt.where(Result.stream_id == batch.stream_id)
    if batch.grade_level_id:
        stmt = stmt.where(Result.grade_level_id == batch.grade_level_id)
    rows = (await db.execute(stmt)).all()
    ids = [r.Result.learner_id for r in rows]

    subjects: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    for sr, name in await db.execute(
        select(SubjectResult, Subject.name).join(Subject, Subject.id == SubjectResult.subject_id)
        .where(SubjectResult.exam_id == exam.id, SubjectResult.learner_id.in_(ids)).order_by(Subject.code)
    ):
        subjects[sr.learner_id].append({
            "name": name, "status": sr.status, "status_label": STATUS_LABELS.get(sr.status, sr.status),
            "pct": sr.pct, "grade": sr.grade_code, "points": sr.points, "rollup": sr.rollup_code,
            "descriptor": sr.descriptor, "counted": sr.counted,
        })
    remarks = {
        r.learner_id: r for r in await db.scalars(select(ResultRemark).where(ResultRemark.exam_id == exam.id, ResultRemark.learner_id.in_(ids)))
    }

    show_mean = snapshot.policy["show_mean"]
    cards = []
    for r in rows:
        res: Result = r.Result
        remark = remarks.get(res.learner_id)
        cards.append({
            "learner_id": res.learner_id,
            "learner": {"name": _name(r.first_name, r.middle_name, r.last_name), "admission_no": r.admission_no,
                        "assessment_no": r.assessment_no, "stream": f"{r.level} {r.stream}"},
            "subjects": subjects[res.learner_id],
            "summary": {
                "total_points": res.total_points, "mean_points": res.mean_points, "mean_grade": res.mean_grade,
                "deviation": f"{res.deviation:+.3f}" if res.deviation is not None else None,
                "stream_position": res.stream_position, "stream_size": res.stream_size,
                "class_position": res.class_position, "class_size": res.class_size, "complete": res.complete,
            } if show_mean else None,
            "remarks": {"class_teacher": remark.class_teacher_remark if remark else None,
                        "principal": remark.principal_remark if remark else None},
        })
    return shared, cards


def _render(html: str) -> Any:
    from weasyprint import HTML  # heavy import; only workers render

    return HTML(string=html).render()


def _write(document: Any) -> bytes:
    return document.write_pdf()


def _combine(documents: list[Any]) -> bytes:
    pages = [page for doc in documents for page in doc.pages]
    return documents[0].copy(pages).write_pdf()


async def _finish(schema_name: str, batch_id: uuid.UUID, job_id: uuid.UUID, status: str, *, error: str | None = None,
                  result: dict[str, Any] | None = None) -> None:
    async with transaction(schema_name) as db:
        await db.execute(update(ReportCardBatch).where(ReportCardBatch.id == batch_id).values(status=status, finished_at=func.now()))
        await db.execute(update(Job).where(Job.id == job_id).values(status=status, error=error, result=result, finished_at=func.now()))


async def run_batch(tenant: TenantInfo, batch_id: uuid.UUID) -> uuid.UUID | None:
    """Generate a batch. Returns the id of the parents' SMS campaign, if one was started."""
    async with transaction(tenant.schema_name) as db:
        batch = await db.get(ReportCardBatch, batch_id, with_for_update=True)
        if batch is None or batch.status != "queued":
            return None
        batch.status = "running"
        await db.execute(update(Job).where(Job.id == batch.job_id).values(status="running", started_at=func.now()))
        job_id, actor = batch.job_id, batch.created_by
        notify = bool((await db.scalar(select(Job.params).where(Job.id == job_id)) or {}).get("notify_parents"))

    try:
        values = (await flags.get_snapshot(tenant.id, tenant.plan)).for_user(actor)
        if not values.get("module.report_cards"):
            raise ProblemError(404, "disabled", "Report cards are not enabled for this school")
        async with transaction(tenant.schema_name) as db:
            batch = await get_batch(db, batch_id)
            exam = await get_exam(db, batch.exam_id)
            shared, cards = await _card_contexts(db, tenant, exam, batch)
            await db.execute(update(ReportCardBatch).where(ReportCardBatch.id == batch_id).values(total=len(cards)))
        if not cards:
            raise ProblemError(409, "no_results", "No published results in this class or stream")

        shared["watermark"] = bool(values.get("report_cards.watermark"))
        template = _templates.get_template("report_card.html")
        storage = get_storage()
        documents = []
        for card in cards:
            document = await asyncio.to_thread(_render, template.render(**shared, **card))
            await storage.put(card_key(tenant.id, exam.id, card["learner_id"]), await asyncio.to_thread(_write, document), "application/pdf")
            documents.append(document)
        combined_key = f"t/{tenant.id}/report-cards/{exam.id}/batch-{batch_id}.pdf"
        await storage.put(combined_key, await asyncio.to_thread(_combine, documents), "application/pdf")

        expires = datetime.now(UTC) + SHARE_TTL
        async with transaction(tenant.schema_name) as db:
            for card in cards:
                await db.execute(
                    pg_insert(ReportCard)
                    .values(exam_id=exam.id, learner_id=card["learner_id"], batch_id=batch_id,
                            file_key=card_key(tenant.id, exam.id, card["learner_id"]),
                            share_code=secrets.token_urlsafe(6), share_expires_at=expires)
                    # Regenerating keeps the code parents may already have, with a fresh expiry.
                    .on_conflict_do_update(
                        index_elements=[ReportCard.exam_id, ReportCard.learner_id],
                        set_={"batch_id": batch_id, "share_expires_at": expires, "generated_at": func.now()},
                    )
                )
            await db.execute(
                update(ReportCardBatch).where(ReportCardBatch.id == batch_id)
                .values(status="succeeded", generated=len(cards), combined_key=combined_key, finished_at=func.now())
            )
            campaign_id = None
            if notify and values.get("module.sms"):
                campaign = await sms.notify_report_cards(db, actor, exam.id, [c["learner_id"] for c in cards])
                campaign_id = campaign.id
            await db.execute(
                update(Job).where(Job.id == job_id)
                .values(status="succeeded", result={"generated": len(cards), "sms_campaign_id": str(campaign_id) if campaign_id else None},
                        finished_at=func.now())
            )
    except Exception as exc:
        logger.exception("report_cards.batch_failed batch_id=%s", batch_id)
        message = exc.detail if isinstance(exc, ProblemError) and exc.detail else "Generating report cards failed. Try again or contact support."
        await _finish(tenant.schema_name, batch_id, job_id, "failed", error=message)
        return None
    audit("report_cards.generated", actor=actor, exam_id=exam.id, batch_id=batch_id, count=len(cards))
    return campaign_id


# ---------------------------------------------------------------- links


async def card_urls(db: AsyncSession, exam_id: uuid.UUID, slug: str, *, stream_id: uuid.UUID | None,
                    learner_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    stmt = (
        select(ReportCard, Learner.admission_no, Learner.first_name, Learner.middle_name, Learner.last_name)
        .join(Learner, Learner.id == ReportCard.learner_id)
        .where(ReportCard.exam_id == exam_id)
        .order_by(Learner.last_name, Learner.first_name)
    )
    if stream_id:
        stmt = stmt.join(Result, (Result.exam_id == ReportCard.exam_id) & (Result.learner_id == ReportCard.learner_id)).where(Result.stream_id == stream_id)
    if learner_id:
        stmt = stmt.where(ReportCard.learner_id == learner_id)
    storage, base = get_storage(), get_settings().school_url(slug)
    out = []
    for card, adm, first, middle, last in (await db.execute(stmt)).all():
        out.append({
            "learner_id": card.learner_id, "admission_no": adm, "name": _name(first, middle, last),
            "generated_at": card.generated_at,
            "url": await storage.url(card.file_key, filename=f"{adm}-report.pdf"),
            "share_url": f"{base}/r/{card.share_code}", "share_expires_at": card.share_expires_at,
        })
    return out


async def resolve_share(db: AsyncSession, code: str) -> str:
    card = await db.scalar(select(ReportCard).where(ReportCard.share_code == code))
    if card is None:
        raise ProblemError(404, "not_found", "This link is not valid")
    if card.share_expires_at < datetime.now(UTC):
        raise ProblemError(410, "link_expired", "This link has expired; ask the school for a new one")
    audit("report_cards.link_opened", learner_id=card.learner_id, exam_id=card.exam_id)
    return await get_storage().url(card.file_key, filename="report-card.pdf")
