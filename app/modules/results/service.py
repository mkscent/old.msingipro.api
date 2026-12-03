"""Publishing results and reading them.

`POST /v1/exams/{id}/publish` moves a locked exam to `publishing` and starts a job; the
worker computes every learner's results once (against pinned scheme versions), writes
them with the snapshot in one transaction and marks the exam `published`. Reads then
come straight from `results` / `subject_results`.
"""

import logging
import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from arq.connections import ArqRedis
from redis.asyncio import Redis
from sqlalchemy import and_, delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import Principal
from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.logging import audit
from app.jobs.models import Job
from app.modules.exams.models import Exam, ExamSubject, Mark, Paper
from app.modules.exams.service import get_exam
from app.modules.grading import engines
from app.modules.grading import service as grading
from app.modules.grading.models import GradingSchemeVersion, WeightingTemplate
from app.modules.people.models import Learner, Staff, SubjectEnrolment
from app.modules.results.compute import LearnerIn, MarkIn, Slot, compute
from app.modules.results.models import Result, ResultRemark, ResultSnapshot, SubjectResult
from app.modules.results.schemas import (
    ExamResults,
    LearnerExamResult,
    RemarksIn,
    ResultRow,
    SubjectResultOut,
)
from app.modules.structure.models import GradeLevel, Stream, Subject, Term
from app.tenants.resolve import TenantInfo

logger = logging.getLogger(__name__)

JOB_NAME = "publish_results"
JOB_KIND = "publish_results"
INSERT_CHUNK = 2000


# ---------------------------------------------------------------- starting a publish


async def start_publish(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, notify_parents: bool) -> Job:
    exam = await get_exam(db, exam_id, for_update=True)
    if exam.status != "locked":
        raise ProblemError(409, f"exam_{exam.status}", "Lock the exam before publishing" if exam.status == "open" else
                           "Results are already published or being published")
    exam.status = "publishing"
    job = Job(kind=JOB_KIND, created_by=actor, params={"exam_id": str(exam_id), "notify_parents": notify_parents})
    db.add(job)
    await db.flush()
    audit("results.publish_started", actor=actor, exam_id=exam_id, job_id=job.id, notify_parents=notify_parents)
    return job


async def enqueue(queue: ArqRedis, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None:
    await queue.enqueue_job(JOB_NAME, str(tenant_id), str(job_id), _job_id=f"publish:{job_id}")


# ---------------------------------------------------------------- the publish job


async def _pinned_or_current(
    db: AsyncSession, pinned: dict[str, str], key: str, scope: grading.Scope, assignments: list[Any]
) -> uuid.UUID:
    if key in pinned:
        return uuid.UUID(pinned[key])
    picked = grading.pick_assignment(assignments, scope)
    if picked is None:
        raise ProblemError(422, "no_scheme", "A class or subject in this exam has no grading scheme assigned")
    return await db.scalar(  # type: ignore[return-value]
        select(GradingSchemeVersion.id)
        .where(GradingSchemeVersion.scheme_id == picked.scheme_id)
        .order_by(GradingSchemeVersion.version.desc())
        .limit(1)
    )


async def _composite_pct(db: AsyncSession, exam: Exam) -> Any:
    template = await db.get(WeightingTemplate, exam.weighting_template_id)
    if template is None:
        raise ProblemError(422, "unknown_weighting", "The exam's weighting template no longer exists")
    components = [engines.Component(c["source"], Decimal(str(c["w"]))) for c in template.components]
    sources = {source: uuid.UUID(exam_id) for source, exam_id in exam.component_exams.items()}
    statuses = dict((await db.execute(select(Exam.id, Exam.status).where(Exam.id.in_(list(sources.values()))))).tuples().all())
    unpublished = [s for s, e in sources.items() if statuses.get(e) != "published"]
    if unpublished:
        raise ProblemError(409, "components_unpublished", f"Publish the component exams first: {', '.join(unpublished)}")
    pct: dict[str, dict[tuple[uuid.UUID, uuid.UUID], Decimal | None]] = defaultdict(dict)
    by_exam = {e: s for s, e in sources.items()}
    rows = await db.execute(
        select(SubjectResult.exam_id, SubjectResult.learner_id, SubjectResult.subject_id, SubjectResult.pct)
        .where(SubjectResult.exam_id.in_(list(sources.values())))
    )
    for exam_id, learner_id, subject_id, value in rows:
        pct[by_exam[exam_id]][(learner_id, subject_id)] = value

    def combined(learner_id: uuid.UUID, subject_id: uuid.UUID) -> Decimal | None:
        return engines.weighted_pct(components, {s: pct[s].get((learner_id, subject_id)) for s in sources})

    return combined


async def compute_exam(db: AsyncSession, redis: Redis, tenant_id: uuid.UUID, exam: Exam) -> tuple[Any, dict[str, str], engines.Policy]:
    policy = grading.to_policy(await grading.get_policy(db, exam.aggregation_policy_code))
    snapshot = await db.get(ResultSnapshot, exam.id)
    pinned = dict(snapshot.versions) if snapshot else {}
    assignments = await grading.all_assignments(db)
    year_id = await db.scalar(select(Term.academic_year_id).where(Term.id == exam.term_id))

    rows = (
        await db.execute(
            select(ExamSubject, Subject.code, Subject.is_compulsory, GradeLevel.band)
            .join(Subject, Subject.id == ExamSubject.subject_id)
            .join(GradeLevel, GradeLevel.id == ExamSubject.grade_level_id)
            .where(ExamSubject.exam_id == exam.id)
        )
    ).all()
    papers: dict[uuid.UUID, list[tuple[uuid.UUID, Decimal | None]]] = defaultdict(list)
    for p in await db.scalars(
        select(Paper).join(ExamSubject, ExamSubject.id == Paper.exam_subject_id).where(ExamSubject.exam_id == exam.id).order_by(Paper.number)
    ):
        papers[p.exam_subject_id].append((p.id, p.max_score))

    versions: dict[str, str] = {}
    slots: list[Slot] = []
    level_bands: dict[uuid.UUID, str] = {}
    for es, code, is_compulsory, band in rows:
        level_bands[es.grade_level_id] = band
        key = f"{es.grade_level_id}:{es.subject_id}"
        version_id = await _pinned_or_current(db, pinned, key, grading.Scope(band, es.grade_level_id, es.subject_id, exam.id), assignments)
        versions[key] = str(version_id)
        bands = await grading.load_bands(db, redis, tenant_id, version_id)
        slots.append(Slot(es.grade_level_id, es.subject_id, code, is_compulsory, es.entry_mode, tuple(papers[es.id]), version_id, tuple(bands)))
    if not slots:
        raise ProblemError(409, "no_subjects", "This exam has no subjects")

    mean_bands: dict[uuid.UUID, tuple[engines.Band, ...]] = {}
    if policy.method != "NONE":
        for level_id, band in level_bands.items():
            key = f"{level_id}:mean"
            version_id = await _pinned_or_current(db, pinned, key, grading.Scope(band, level_id, None, exam.id), assignments)
            versions[key] = str(version_id)
            mean_bands[level_id] = tuple(await grading.load_bands(db, redis, tenant_id, version_id))

    learner_rows = (
        await db.execute(
            select(Learner.id, Learner.current_stream_id, Stream.grade_level_id)
            .join(Stream, Stream.id == Learner.current_stream_id)
            .where(Learner.status == "active", Stream.grade_level_id.in_(list(level_bands)))
        )
    ).all()
    optional: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for learner_id, subject_id in await db.execute(
        select(SubjectEnrolment.learner_id, SubjectEnrolment.subject_id)
        .join(Learner, Learner.id == SubjectEnrolment.learner_id)
        .join(Stream, Stream.id == Learner.current_stream_id)
        .where(SubjectEnrolment.academic_year_id == year_id, Stream.grade_level_id.in_(list(level_bands)))
    ):
        optional[learner_id].add(subject_id)
    learners = [LearnerIn(r.id, r.current_stream_id, r.grade_level_id, frozenset(optional[r.id])) for r in learner_rows]

    marks: dict[tuple[uuid.UUID, uuid.UUID], MarkIn] = {}
    for m in await db.execute(
        select(Mark.paper_id, Mark.learner_id, Mark.score, Mark.level_code, Mark.status_code)
        .join(Paper, Paper.id == Mark.paper_id)
        .join(ExamSubject, ExamSubject.id == Paper.exam_subject_id)
        .where(ExamSubject.exam_id == exam.id)
    ):
        marks[(m.paper_id, m.learner_id)] = MarkIn(m.score, m.level_code, m.status_code)

    previous: dict[uuid.UUID, tuple[uuid.UUID, Decimal]] = {}
    if policy.show_mean:
        for learner_id, prev_exam, mean_points in await db.execute(
            select(Result.learner_id, Result.exam_id, Result.mean_points)
            .join(Exam, Exam.id == Result.exam_id)
            .where(
                Result.learner_id.in_([lr.id for lr in learners]), Result.mean_points.is_not(None),
                Exam.id != exam.id, Exam.status == "published", Exam.created_at < exam.created_at,
            )
            .distinct(Result.learner_id)
            .order_by(Result.learner_id, Exam.created_at.desc())
        ):
            previous[learner_id] = (prev_exam, mean_points)

    composite = await _composite_pct(db, exam) if exam.kind == "composite" else None
    computed = compute(exam.id, policy, slots, learners, marks, mean_bands, previous, composite)
    return computed, versions, policy


async def _finish_job(schema_name: str, job_id: uuid.UUID, **values: Any) -> None:
    async with transaction(schema_name) as db:
        await db.execute(update(Job).where(Job.id == job_id).values(finished_at=func.now(), **values))


async def run_job(redis: Redis, tenant: TenantInfo, job_id: uuid.UUID) -> dict[str, Any] | None:
    """Compute and write one exam's results. Returns the job params on success."""
    async with transaction(tenant.schema_name) as db:
        job = await db.get(Job, job_id, with_for_update=True)
        if job is None or job.status != "queued":
            return None
        job.status, job.started_at = "running", func.now()
        params, actor = job.params, job.created_by
    exam_id = uuid.UUID(params["exam_id"])

    try:
        async with transaction(tenant.schema_name) as db:
            exam = await get_exam(db, exam_id, for_update=True)
            if exam.status != "publishing":
                raise ProblemError(409, "not_publishing", "The exam is no longer waiting to be published")
            computed, versions, policy = await compute_exam(db, redis, tenant.id, exam)

            await db.execute(delete(SubjectResult).where(SubjectResult.exam_id == exam_id))
            await db.execute(delete(Result).where(Result.exam_id == exam_id))
            for rows, model in ((computed.results, Result), (computed.subject_results, SubjectResult)):
                for i in range(0, len(rows), INSERT_CHUNK):
                    await db.execute(insert(model), rows[i : i + INSERT_CHUNK])

            version_ids = [uuid.UUID(v) for v in set(versions.values())]
            await db.execute(
                update(GradingSchemeVersion)
                .where(GradingSchemeVersion.id.in_(version_ids), GradingSchemeVersion.published_at.is_(None))
                .values(published_at=func.now())
            )
            policy_json = {"code": policy.code, "method": policy.method, "best_n": policy.best_n,
                           "show_mean": policy.show_mean, "show_rank": policy.show_rank,
                           "groups": [{"name": g.name, "codes": sorted(g.codes), "min_count": g.min_count} for g in policy.groups]}
            await db.execute(
                pg_insert(ResultSnapshot)
                .values(exam_id=exam_id, versions=versions, policy=policy_json, learner_count=len(computed.results), published_by=actor)
                .on_conflict_do_update(
                    index_elements=[ResultSnapshot.exam_id],
                    set_={"versions": versions, "policy": policy_json, "learner_count": len(computed.results),
                          "published_by": actor, "published_at": func.now(),
                          "publish_count": ResultSnapshot.publish_count + 1},
                )
            )
            exam.status, exam.published_at, exam.published_by, exam.unlock_reason = "published", func.now(), actor, None
            summary = {
                "learners": len(computed.results),
                "complete": sum(1 for r in computed.results if r["complete"]),
                "subject_results": len(computed.subject_results),
            }
            await db.execute(update(Job).where(Job.id == job_id).values(status="succeeded", result=summary, finished_at=func.now()))
    except Exception as exc:
        logger.exception("results.publish_failed exam_id=%s job_id=%s", exam_id, job_id)
        message = exc.detail if isinstance(exc, ProblemError) and exc.detail else "Publishing failed; nothing was changed. Try again or contact support."
        async with transaction(tenant.schema_name) as db:
            await db.execute(update(Exam).where(Exam.id == exam_id, Exam.status == "publishing").values(status="locked"))
        await _finish_job(tenant.schema_name, job_id, status="failed", error=message)
        return None

    audit("results.published", actor=actor, exam_id=exam_id, learners=summary["learners"], complete=summary["complete"])
    return params


# ---------------------------------------------------------------- reading results


def _name(first: str, middle: str | None, last: str) -> str:
    return " ".join(p for p in (first, middle, last) if p)


async def _published(db: AsyncSession, exam_id: uuid.UUID) -> tuple[Exam, ResultSnapshot]:
    exam = await get_exam(db, exam_id)
    snapshot = await db.get(ResultSnapshot, exam_id)
    if snapshot is None:
        raise ProblemError(409, "not_published", "Results for this exam are not published yet")
    return exam, snapshot


async def exam_results(
    db: AsyncSession, exam_id: uuid.UUID, *, stream_id: uuid.UUID | None, grade_level_id: uuid.UUID | None
) -> ExamResults:
    exam, snapshot = await _published(db, exam_id)
    stmt = (
        select(
            Result, Learner.admission_no, Learner.first_name, Learner.middle_name, Learner.last_name,
            ResultRemark.class_teacher_remark, ResultRemark.principal_remark,
        )
        .join(Learner, Learner.id == Result.learner_id)
        .outerjoin(ResultRemark, and_(ResultRemark.exam_id == Result.exam_id, ResultRemark.learner_id == Result.learner_id))
        .where(Result.exam_id == exam_id)
        .order_by(Result.class_position.asc().nulls_last(), Learner.last_name, Learner.first_name)
    )
    if stream_id:
        stmt = stmt.where(Result.stream_id == stream_id)
    if grade_level_id:
        stmt = stmt.where(Result.grade_level_id == grade_level_id)
    rows = (await db.execute(stmt)).all()
    subjects = await _subject_rows(db, exam_id, [r.Result.learner_id for r in rows])
    return ExamResults(
        exam_id=exam_id,
        exam_name=exam.name,
        status=exam.status,
        published_at=snapshot.published_at,
        show_mean=snapshot.policy["show_mean"],
        show_rank=snapshot.policy["show_rank"],
        rows=[
            ResultRow.from_result(r.Result, r.admission_no, _name(r.first_name, r.middle_name, r.last_name), subjects[r.Result.learner_id])
            .model_copy(update={"class_teacher_remark": r.class_teacher_remark, "principal_remark": r.principal_remark})
            for r in rows
        ],
    )


async def _subject_rows(db: AsyncSession, exam_id: uuid.UUID, learner_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[SubjectResultOut]]:
    out: dict[uuid.UUID, list[SubjectResultOut]] = defaultdict(list)
    if not learner_ids:
        return out
    rows = await db.execute(
        select(SubjectResult, Subject.code, Subject.name)
        .join(Subject, Subject.id == SubjectResult.subject_id)
        .where(SubjectResult.exam_id == exam_id, SubjectResult.learner_id.in_(learner_ids))
        .order_by(Subject.code)
    )
    for sr, code, name in rows:
        out[sr.learner_id].append(SubjectResultOut.from_row(sr, code, name))
    return out


async def learner_results(db: AsyncSession, learner_id: uuid.UUID) -> list[LearnerExamResult]:
    rows = (
        await db.execute(
            select(Result, Exam.name, Exam.kind, Exam.term_id, ResultSnapshot.policy,
                   ResultRemark.class_teacher_remark, ResultRemark.principal_remark)
            .join(Exam, Exam.id == Result.exam_id)
            .join(ResultSnapshot, ResultSnapshot.exam_id == Exam.id)
            .outerjoin(ResultRemark, (ResultRemark.exam_id == Exam.id) & (ResultRemark.learner_id == Result.learner_id))
            .where(Result.learner_id == learner_id, Exam.status == "published")
            .order_by(Exam.created_at.desc())
        )
    ).all()
    out = []
    for r in rows:
        subjects = (await _subject_rows(db, r.Result.exam_id, [learner_id]))[learner_id]
        row = ResultRow.from_result(r.Result, "", "", subjects)
        row.class_teacher_remark = r.class_teacher_remark
        row.principal_remark = r.principal_remark
        out.append(LearnerExamResult(exam_id=r.Result.exam_id, exam_name=r.name, kind=r.kind, term_id=r.term_id,
                                     show_mean=r.policy["show_mean"], show_rank=r.policy["show_rank"], result=row))
    return out


# ---------------------------------------------------------------- remarks


async def save_remarks(db: AsyncSession, principal: Principal, exam_id: uuid.UUID, data: RemarksIn) -> int:
    """Class teachers write the class-teacher remark for their own stream; the principal
    (`results:publish`) writes principal remarks for anyone."""
    await _published(db, exam_id)
    wants_principal = any(r.principal_remark is not None for r in data.remarks)
    wants_teacher = any(r.class_teacher_remark is not None for r in data.remarks)
    if wants_principal and not principal.has("results:publish"):
        raise ProblemError(403, "forbidden", "Only the principal writes principal remarks")
    if wants_teacher and not principal.has("remarks:write"):
        raise ProblemError(403, "forbidden", "Missing permission remarks:write")

    ids = [r.learner_id for r in data.remarks]
    streams = dict((await db.execute(select(Result.learner_id, Result.stream_id).where(Result.exam_id == exam_id, Result.learner_id.in_(ids)))).tuples().all())
    missing = [str(i) for i in ids if i not in streams]
    if missing:
        raise ProblemError(422, "not_in_results", f"No result for learner(s): {', '.join(missing)}")
    if wants_teacher and not principal.has("results:publish"):
        own = set((await db.scalars(
            select(Stream.id).join(Staff, Staff.id == Stream.class_teacher_id).where(Staff.user_id == principal.user_id)
        )).all())
        if any(streams[r.learner_id] not in own for r in data.remarks if r.class_teacher_remark is not None):
            raise ProblemError(403, "not_class_teacher", "You are not the class teacher of every learner's stream")

    for r in data.remarks:
        values: dict[str, Any] = {"updated_by": principal.user_id, "updated_at": func.now()}
        if r.class_teacher_remark is not None:
            values["class_teacher_remark"] = r.class_teacher_remark or None
        if r.principal_remark is not None:
            values["principal_remark"] = r.principal_remark or None
        await db.execute(
            pg_insert(ResultRemark)
            .values(exam_id=exam_id, learner_id=r.learner_id, **values)
            .on_conflict_do_update(index_elements=[ResultRemark.exam_id, ResultRemark.learner_id], set_=values)
        )
    audit("results.remarks_saved", actor=principal.user_id, exam_id=exam_id, count=len(data.remarks))
    return len(data.remarks)

