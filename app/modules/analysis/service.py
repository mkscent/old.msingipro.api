import base64
import json
import uuid
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal

from sqlalchemy import and_, func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemError
from app.core.pagination import Page, PageParams
from app.modules.analysis.schemas import ExamAnalysis, GroupAnalysis, Leaders, MeritRow, SubjectAnalysis
from app.modules.exams.models import Exam
from app.modules.people.models import Learner
from app.modules.results.models import Result, ResultSnapshot, SubjectResult
from app.modules.structure.models import GradeLevel, Stream, Subject

Order = Literal["rank", "improvement"]


async def published(db: AsyncSession, exam_id: uuid.UUID) -> tuple[Exam, ResultSnapshot, bool, bool]:
    # Keep unlock/republish from replacing rows between this request's queries.
    exam = await db.scalar(select(Exam).where(Exam.id == exam_id).with_for_update(read=True))
    if exam is None:
        raise ProblemError(404, "exam_not_found", "No such exam")
    snapshot = await db.get(ResultSnapshot, exam_id)
    if exam.status != "published" or snapshot is None:
        raise ProblemError(409, "not_published", "Publish this exam before viewing its analysis")
    policy = snapshot.policy
    none = policy.get("method") == "NONE" or policy.get("code") == "NONE"
    show_mean = not none and policy.get("show_mean") is True
    show_rank = show_mean and policy.get("show_rank") is True
    return exam, snapshot, show_mean, show_rank


async def check_scope(db: AsyncSession, grade_level_id: uuid.UUID | None, stream_id: uuid.UUID | None) -> None:
    if grade_level_id and not await db.get(GradeLevel, grade_level_id):
        raise ProblemError(422, "invalid_class", "No such class")
    if stream_id:
        stream = await db.get(Stream, stream_id)
        if stream is None or (grade_level_id and stream.grade_level_id != grade_level_id):
            raise ProblemError(422, "invalid_stream", "Choose a stream in the selected class")


def scoped(stmt, exam_id, grade_level_id, stream_id):
    stmt = stmt.where(Result.exam_id == exam_id)
    if grade_level_id:
        stmt = stmt.where(Result.grade_level_id == grade_level_id)
    if stream_id:
        stmt = stmt.where(Result.stream_id == stream_id)
    return stmt


def average(total: Decimal, count: int) -> Decimal | None:
    return (total / count).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP) if count else None


def _new_group(row, stream: bool) -> dict[str, Any]:
    return {"grade_level_id": row.grade_level_id, "grade_level_name": row.grade_level_name,
            "stream_id": row.stream_id if stream else None, "stream_name": row.stream_name if stream else None,
            "learners": 0, "complete": 0, "grades": Counter(),
            "points_sum": Decimal(0), "points_count": 0, "pct_sum": Decimal(0), "pct_count": 0,
            "deviation_sum": Decimal(0), "deviation_count": 0}


async def summary(db: AsyncSession, exam_id: uuid.UUID, *, grade_level_id=None, stream_id=None) -> ExamAnalysis:
    exam, snapshot, show_mean, show_rank = await published(db, exam_id)
    await check_scope(db, grade_level_id, stream_id)
    ids = [Result.grade_level_id, GradeLevel.name.label("grade_level_name"), Result.stream_id, Stream.name.label("stream_name")]
    grade = Result.mean_grade if show_mean else literal(None)
    cols = [*ids, grade.label("mean_grade"), func.count().label("learners"),
            func.count().filter(Result.complete).label("complete")]
    if show_mean:
        for name, col in (("points", Result.mean_points), ("pct", Result.mean_pct), ("deviation", Result.deviation)):
            cols += [func.sum(col).filter(Result.complete).label(name + "_sum"),
                     func.count(col).filter(Result.complete).label(name + "_count")]
    group_by = [Result.grade_level_id, GradeLevel.name, Result.stream_id, Stream.name]
    if show_mean:
        group_by.append(Result.mean_grade)
    stmt = select(*cols).join(GradeLevel, GradeLevel.id == Result.grade_level_id).join(Stream, Stream.id == Result.stream_id)
    stmt = scoped(stmt, exam_id, grade_level_id, stream_id).group_by(*group_by).order_by(Result.grade_level_id, Result.stream_id)
    classes, streams = {}, {}
    for row in (await db.execute(stmt)).all():
        for dest, key, is_stream in ((classes, row.grade_level_id, False), (streams, row.stream_id, True)):
            group = dest.setdefault(key, _new_group(row, is_stream))
            group["learners"] += row.learners
            group["complete"] += row.complete
            if show_mean:
                if row.mean_grade:
                    group["grades"][row.mean_grade] += row.complete
                for name in ("points", "pct", "deviation"):
                    group[name + "_sum"] += getattr(row, name + "_sum") or 0
                    group[name + "_count"] += getattr(row, name + "_count")

    def group_out(group):
        return GroupAnalysis(**{key: group[key] for key in ("grade_level_id", "grade_level_name", "stream_id", "stream_name", "learners", "complete")},
            incomplete=group["learners"] - group["complete"],
            mean_points=average(group["points_sum"], group["points_count"]) if show_mean else None,
            mean_pct=average(group["pct_sum"], group["pct_count"]) if show_mean else None,
            average_deviation=average(group["deviation_sum"], group["deviation_count"]) if show_mean else None,
            grade_distribution=dict(sorted(group["grades"].items())) if show_mean else None)

    # Group in SQL before accumulating class/stream totals. Optional subjects
    # count only enrolled learners; special statuses never enter numeric means.
    cols = [*ids, SubjectResult.subject_id, Subject.code.label("subject_code"), Subject.name.label("subject_name"),
            SubjectResult.status, SubjectResult.grade_code, SubjectResult.rollup_code, func.count().label("entries")]
    if show_mean:
        present = SubjectResult.status == "PRESENT"
        for name, col in (("pct", SubjectResult.pct), ("points", SubjectResult.points)):
            cols += [func.sum(col).filter(present).label(name + "_sum"), func.count(col).filter(present).label(name + "_count")]
    group_by = [Result.grade_level_id, GradeLevel.name, Result.stream_id, Stream.name, SubjectResult.subject_id,
                Subject.code, Subject.name, SubjectResult.status, SubjectResult.grade_code, SubjectResult.rollup_code]
    stmt = (select(*cols).select_from(Result)
            .join(SubjectResult, and_(SubjectResult.exam_id == Result.exam_id, SubjectResult.learner_id == Result.learner_id))
            .join(GradeLevel, GradeLevel.id == Result.grade_level_id).join(Stream, Stream.id == Result.stream_id)
            .join(Subject, Subject.id == SubjectResult.subject_id))
    stmt = scoped(stmt, exam_id, grade_level_id, stream_id).group_by(*group_by).order_by(Result.grade_level_id, Subject.code, Result.stream_id)
    subjects = {}
    for row in (await db.execute(stmt)).all():
        for sid in (None, row.stream_id):
            key = (row.grade_level_id, row.subject_id, sid)
            group = subjects.setdefault(key, {**_new_group(row, sid is not None), "subject_id": row.subject_id,
                "subject_code": row.subject_code, "subject_name": row.subject_name, "statuses": Counter(), "levels": Counter()})
            group["statuses"][row.status] += row.entries
            if row.status == "PRESENT":
                if row.grade_code:
                    group["grades"][row.grade_code] += row.entries
                if row.rollup_code:
                    group["levels"][row.rollup_code] += row.entries
            if show_mean:
                for name in ("pct", "points"):
                    group[name + "_sum"] += getattr(row, name + "_sum") or 0
                    group[name + "_count"] += getattr(row, name + "_count")
    subject_out = [SubjectAnalysis(
        **{key: group[key] for key in ("grade_level_id", "grade_level_name", "stream_id", "stream_name", "subject_id", "subject_code", "subject_name")},
        entries=sum(group["statuses"].values()), present=group["statuses"]["PRESENT"], status_counts=dict(sorted(group["statuses"].items())),
        grade_distribution=dict(sorted(group["grades"].items())), level_distribution=dict(sorted(group["levels"].items())),
        mean_pct=average(group["pct_sum"], group["pct_count"]) if show_mean else None,
        mean_points=average(group["points_sum"], group["points_count"]) if show_mean else None,
    ) for group in subjects.values()]
    return ExamAnalysis(exam_id=exam.id, exam_name=exam.name, curriculum_code=exam.curriculum_code,
        published_at=snapshot.published_at, show_mean=show_mean, show_rank=show_rank,
        grade_level_id=grade_level_id, stream_id=stream_id,
        classes=[group_out(group) for group in classes.values()], streams=[group_out(group) for group in streams.values()], subjects=subject_out)


def merit_statement(exam_id, grade_level_id=None, stream_id=None, order: Order = "rank"):
    sort_key = func.coalesce(Result.class_position, 2147483647) if order == "rank" else -Result.deviation
    stmt = select(Result.id.label("result_id"), Result.grade_level_id, GradeLevel.name.label("grade_level_name"),
        Result.learner_id, Learner.admission_no, Learner.first_name, Learner.middle_name, Learner.last_name,
        Result.stream_id, Stream.name.label("stream_name"), Result.complete, Result.mean_points, Result.mean_pct,
        Result.mean_grade, Result.class_position, Result.stream_position, Result.deviation, Result.previous_exam_id,
        sort_key.label("sort_key"))
    stmt = stmt.join(Learner, Learner.id == Result.learner_id).join(GradeLevel, GradeLevel.id == Result.grade_level_id).join(Stream, Stream.id == Result.stream_id)
    if order == "improvement":
        stmt = stmt.where(Result.complete, Result.deviation > 0, Result.previous_exam_id.is_not(None))
    return scoped(stmt, exam_id, grade_level_id, stream_id), sort_key


def merit_out(row) -> MeritRow:
    fields = MeritRow.model_fields.keys() - {"name"}
    return MeritRow(**{key: getattr(row, key) for key in fields},
                    name=" ".join(part for part in (row.first_name, row.middle_name, row.last_name) if part))


def _context(exam_id, snapshot, grade_level_id, stream_id, order) -> list[str]:
    return [str(exam_id), snapshot.published_at.isoformat(), str(snapshot.publish_count), str(grade_level_id), str(stream_id), order]


async def merit_list(db: AsyncSession, exam_id: uuid.UUID, params: PageParams, *, grade_level_id=None, stream_id=None, order: Order = "rank") -> Page[MeritRow]:
    _, snapshot, _, show_rank = await published(db, exam_id)
    if not show_rank:
        raise ProblemError(404, "analysis_ranking_disabled", "Ranked analysis is unavailable for this exam")
    await check_scope(db, grade_level_id, stream_id)
    stmt, sort_key = merit_statement(exam_id, grade_level_id, stream_id, order)
    context = _context(exam_id, snapshot, grade_level_id, stream_id, order)
    if params.cursor:
        try:
            values = json.loads(base64.urlsafe_b64decode(params.cursor + "=" * (-len(params.cursor) % 4)))
            if not isinstance(values, list) or len(values) != 9 or values[:6] != context or not all(isinstance(value, str) for value in values[6:]):
                raise ValueError
            gid, key, rid = uuid.UUID(values[6]), Decimal(values[7]), uuid.UUID(values[8])
            if not key.is_finite():
                raise ValueError
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            raise ProblemError(400, "invalid_cursor", "The cursor is malformed, expired, or belongs to another analysis") from exc
        stmt = stmt.where(tuple_(Result.grade_level_id, sort_key, Result.id) > tuple_(gid, key, rid))
    stmt = stmt.order_by(Result.grade_level_id, sort_key, Result.id).limit(params.limit + 1)
    rows = (await db.execute(stmt)).all()
    cursor = None
    if len(rows) > params.limit:
        last = rows[params.limit - 1]
        cursor = base64.urlsafe_b64encode(json.dumps([*context, str(last.grade_level_id), str(last.sort_key), str(last.result_id)]).encode()).rstrip(b"=").decode()
    return Page[MeritRow](items=[merit_out(row) for row in rows[:params.limit]], next_cursor=cursor)


async def leaders(db: AsyncSession, exam_id: uuid.UUID, limit: int, *, grade_level_id=None, stream_id=None) -> Leaders:
    _, _, _, show_rank = await published(db, exam_id)
    if not show_rank:
        raise ProblemError(404, "analysis_ranking_disabled", "Ranked analysis is unavailable for this exam")
    await check_scope(db, grade_level_id, stream_id)
    groups = []
    for order in ("rank", "improvement"):
        stmt, key = merit_statement(exam_id, grade_level_id, stream_id, order)
        ranked = stmt.where(Result.complete, Result.class_position.is_not(None)).add_columns(
            func.row_number().over(partition_by=Result.grade_level_id, order_by=(key, Result.id)).label("row_number")
        ).subquery()
        rows = (await db.execute(select(ranked).where(ranked.c.row_number <= limit)
                                .order_by(ranked.c.grade_level_id, ranked.c.row_number))).all()
        groups.append([merit_out(row) for row in rows])
    return Leaders(top=groups[0], most_improved=groups[1])
