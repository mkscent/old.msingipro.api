"""Exams, papers and mark entry.

Mark entry is the hot path at the end of term: a 60-learner batch is validated with two
small reads and saved with one statement (upsert, clears and the audit rows for changed
marks together), well inside the 500 ms target.
"""

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import Select, and_, exists, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import Principal
from app.core.errors import ProblemError
from app.core.logging import audit
from app.core.pagination import Page, PageParams, apply_cursor, build_page
from app.modules.exams.models import Exam, ExamSubject, Mark, Paper
from app.modules.exams.schemas import (
    BatchSaved,
    ExamCreate,
    ExamDetail,
    ExamSubjectIn,
    ExamSubjectOut,
    ExamSummary,
    ExamUpdate,
    GridMark,
    GridRow,
    MarksBatch,
    MarksGrid,
    PaperIn,
    PaperOut,
    PaperProgress,
    ProgressOut,
    SlotProgress,
)
from app.modules.grading import service as grading
from app.modules.grading.engines import ENGINE_CODES, LEVEL_ENGINES
from app.modules.grading.models import AggregationPolicy, GradingScheme, WeightingTemplate
from app.modules.people.models import Learner, Staff, SubjectEnrolment, TeachingAllocation
from app.modules.structure.models import GradeLevel, Stream, Subject, Term

PROGRESS_TTL_S = 60
MANAGE = "exams:manage"


def progress_key(tenant_id: uuid.UUID, exam_id: uuid.UUID) -> str:
    return f"t:{tenant_id}:exam:{exam_id}:progress"


async def invalidate_progress(redis: Redis, tenant_id: uuid.UUID, exam_id: uuid.UUID) -> None:
    await redis.delete(progress_key(tenant_id, exam_id))


async def get_exam(db: AsyncSession, exam_id: uuid.UUID, *, for_update: bool = False) -> Exam:
    exam = await db.get(Exam, exam_id, with_for_update=for_update)
    if exam is None:
        raise ProblemError(404, "exam_not_found", "No such exam")
    return exam


def _require_status(exam: Exam, *allowed: str) -> None:
    if exam.status not in allowed:
        messages = {
            "open": "Mark entry is open",
            "locked": "The exam is locked; unlock it with a reason to make changes",
            "publishing": "Results are being published",
            "published": "Results are published; unlock the exam with a reason to make changes",
        }
        raise ProblemError(409, f"exam_{exam.status}", messages[exam.status])


def eligible_learners(grade_level_id: uuid.UUID, subject_id: uuid.UUID, is_compulsory: bool, year_id: uuid.UUID) -> Select[Any]:
    """Active learners of a class who take a subject (compulsory, or enrolled for the year)."""
    stmt = (
        select(Learner.id, Learner.current_stream_id, Learner.admission_no, Learner.first_name, Learner.middle_name, Learner.last_name)
        .join(Stream, Stream.id == Learner.current_stream_id)
        .where(Stream.grade_level_id == grade_level_id, Learner.status == "active")
    )
    if not is_compulsory:
        stmt = stmt.where(
            exists().where(
                SubjectEnrolment.learner_id == Learner.id,
                SubjectEnrolment.subject_id == subject_id,
                SubjectEnrolment.academic_year_id == year_id,
            )
        )
    return stmt


# ---------------------------------------------------------------- reading


async def list_exams(
    db: AsyncSession, params: PageParams, *, term_id: uuid.UUID | None, status: str | None, grade_level_id: uuid.UUID | None
) -> Page[ExamSummary]:
    stmt = select(Exam)
    if term_id:
        stmt = stmt.where(Exam.term_id == term_id)
    if status:
        stmt = stmt.where(Exam.status == status)
    if grade_level_id:
        stmt = stmt.where(exists().where(ExamSubject.exam_id == Exam.id, ExamSubject.grade_level_id == grade_level_id))
    rows = list((await db.scalars(apply_cursor(stmt, params, Exam.created_at, Exam.id))).all())
    page = build_page(rows, params)
    return Page[ExamSummary](items=[ExamSummary.model_validate(e) for e in page.items], next_cursor=page.next_cursor)


async def exam_detail(db: AsyncSession, exam_id: uuid.UUID) -> ExamDetail:
    exam = await get_exam(db, exam_id)
    rows = (
        await db.execute(
            select(ExamSubject, Subject.name, GradeLevel.sort_order)
            .join(Subject, Subject.id == ExamSubject.subject_id)
            .join(GradeLevel, GradeLevel.id == ExamSubject.grade_level_id)
            .where(ExamSubject.exam_id == exam_id)
            .order_by(GradeLevel.sort_order, Subject.code)
        )
    ).all()
    papers: dict[uuid.UUID, list[PaperOut]] = defaultdict(list)
    for p in await db.scalars(
        select(Paper).join(ExamSubject, ExamSubject.id == Paper.exam_subject_id).where(ExamSubject.exam_id == exam_id).order_by(Paper.number)
    ):
        papers[p.exam_subject_id].append(PaperOut.model_validate(p))
    out = ExamDetail.model_validate(exam, from_attributes=True)
    out.subjects = [
        ExamSubjectOut(
            id=es.id, grade_level_id=es.grade_level_id, subject_id=es.subject_id, subject_name=name,
            entry_mode=es.entry_mode, papers=papers[es.id],
        )
        for es, name, _ in rows
    ]
    return out


# ---------------------------------------------------------------- setting up exams


async def _default_policy(levels: list[GradeLevel]) -> str:
    if levels[0].curriculum_code != "844":
        return "NONE"
    return "KCSE_MATH_LANG_BEST5" if all(lv.code in ("F3", "F4") for lv in levels) else "ALL_SUBJECTS"


async def _check_policy(db: AsyncSession, code: str) -> None:
    if await db.scalar(select(AggregationPolicy.id).where(AggregationPolicy.code == code)) is None:
        raise ProblemError(422, "unknown_policy", f"No aggregation policy {code}")


async def _check_components(db: AsyncSession, exam: Exam, template_id: uuid.UUID, components: dict[str, uuid.UUID]) -> None:
    template = await db.get(WeightingTemplate, template_id)
    if template is None:
        raise ProblemError(422, "unknown_weighting", "No such weighting template")
    sources = {c["source"] for c in template.components}
    if set(components) != sources:
        raise ProblemError(422, "components_mismatch", f"Give one exam for each source: {', '.join(sorted(sources))}")
    found = (
        await db.execute(select(Exam.id, Exam.curriculum_code, Exam.kind).where(Exam.id.in_(list(components.values()))))
    ).all()
    if len(found) != len(set(components.values())):
        raise ProblemError(422, "unknown_exam", "One or more component exams do not exist")
    if any(r.curriculum_code != exam.curriculum_code or r.kind == "composite" for r in found):
        raise ProblemError(422, "invalid_component", "Components must be ordinary exams of the same curriculum")


async def _add_subjects(
    db: AsyncSession, exam: Exam, levels: list[GradeLevel], subjects_in: list[ExamSubjectIn]
) -> int:
    """Add each subject to every class of the exam it is taught in. Returns slots added."""
    subjects = {s.id: s for s in await db.scalars(select(Subject).where(Subject.id.in_([s.subject_id for s in subjects_in])))}
    added = 0
    for item in subjects_in:
        subject = subjects.get(item.subject_id)
        if subject is None or not subject.is_active:
            raise ProblemError(422, "unknown_subject", f"Subject {item.subject_id} does not exist or is inactive")
        if subject.curriculum_code != exam.curriculum_code:
            raise ProblemError(422, "wrong_curriculum", f"{subject.name} belongs to another curriculum")
        targets = [lv for lv in levels if not subject.grade_levels or lv.code in subject.grade_levels]
        if not targets:
            raise ProblemError(422, "subject_not_taught", f"{subject.name} is not taught in the chosen classes")
        for level in targets:
            if item.entry_mode == "level" and exam.kind != "composite":
                assignment = await grading.resolve(db, grading.Scope(level.band, level.id, subject.id, exam.id))
                engine = await db.scalar(select(GradingScheme.engine).where(GradingScheme.id == assignment.scheme_id))
                if engine not in LEVEL_ENGINES:
                    raise ProblemError(422, "level_entry_unsupported", f"{subject.name} in {level.name} is graded by score, not level")
            es = ExamSubject(exam_id=exam.id, grade_level_id=level.id, subject_id=subject.id, entry_mode=item.entry_mode)
            db.add(es)
            try:
                await db.flush()
            except IntegrityError as exc:
                raise ProblemError(409, "conflict", f"{subject.name} is already in this exam for {level.name}") from exc
            if exam.kind != "composite":
                papers: list[PaperIn | None] = list(item.papers) if item.papers else [None]
                for n, paper in enumerate(papers, start=1):
                    max_score = None if item.entry_mode == "level" else (paper.max_score if paper else Decimal(100))
                    name = paper.name if paper and paper.name else (f"Paper {n}" if len(papers) > 1 else subject.name)
                    db.add(Paper(exam_subject_id=es.id, number=n, name=name, max_score=max_score))
            added += 1
    await db.flush()
    return added


async def _exam_levels(db: AsyncSession, ids: list[uuid.UUID]) -> list[GradeLevel]:
    levels = list((await db.scalars(select(GradeLevel).where(GradeLevel.id.in_(ids)).order_by(GradeLevel.sort_order))).all())
    if len(levels) != len(set(ids)) or not all(lv.is_active for lv in levels):
        raise ProblemError(422, "invalid_class", "Choose active classes")
    if len({lv.curriculum_code for lv in levels}) > 1:
        raise ProblemError(422, "mixed_curricula", "An exam covers classes of one curriculum")
    return levels


async def create_exam(db: AsyncSession, actor: uuid.UUID, data: ExamCreate, current_term_id: uuid.UUID | None) -> Exam:
    term_id = data.term_id or current_term_id
    if term_id is None or await db.get(Term, term_id) is None:
        raise ProblemError(422, "invalid_term", "Choose a term (no current term is set up)")
    levels = await _exam_levels(db, data.classes)
    policy = data.aggregation_policy_code or await _default_policy(levels)
    await _check_policy(db, policy)

    exam = Exam(
        name=data.name, kind=data.kind, term_id=term_id, curriculum_code=levels[0].curriculum_code,
        aggregation_policy_code=policy, starts_on=data.starts_on, ends_on=data.ends_on, created_by=actor,
        weighting_template_id=data.weighting_template_id,
        component_exams={k: str(v) for k, v in data.component_exams.items()},
    )
    db.add(exam)
    await db.flush()
    if data.kind == "composite":
        await _check_components(db, exam, data.weighting_template_id, data.component_exams)  # type: ignore[arg-type]
    slots = await _add_subjects(db, exam, levels, data.subjects)
    audit("exams.created", actor=actor, exam_id=exam.id, kind=exam.kind, slots=slots)
    return exam


async def update_exam(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, data: ExamUpdate) -> Exam:
    exam = await get_exam(db, exam_id, for_update=True)
    _require_status(exam, "open", "locked")
    changes = data.model_dump(exclude_unset=True)
    if changes.get("kind") and (changes["kind"] == "composite") != (exam.kind == "composite"):
        raise ProblemError(422, "invalid_kind", "An exam cannot change to or from composite")
    if changes.get("aggregation_policy_code"):
        await _check_policy(db, changes["aggregation_policy_code"])
    for key, value in changes.items():
        if value is not None:
            setattr(exam, key, value)
    if exam.starts_on and exam.ends_on and exam.ends_on < exam.starts_on:
        raise ProblemError(422, "invalid_dates", "ends_on must not be before starts_on")
    await db.flush()
    audit("exams.updated", actor=actor, exam_id=exam_id, fields=",".join(sorted(changes)))
    return exam


async def add_subjects(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, subjects_in: list[ExamSubjectIn]) -> None:
    exam = await get_exam(db, exam_id, for_update=True)
    _require_status(exam, "open")
    level_ids = list((await db.scalars(select(ExamSubject.grade_level_id).where(ExamSubject.exam_id == exam_id).distinct())).all())
    if not level_ids:
        raise ProblemError(409, "no_classes", "This exam has no classes")
    levels = list((await db.scalars(select(GradeLevel).where(GradeLevel.id.in_(level_ids)))).all())
    slots = await _add_subjects(db, exam, levels, subjects_in)
    audit("exams.subjects_added", actor=actor, exam_id=exam_id, slots=slots)


async def _has_marks(db: AsyncSession, *where: Any) -> bool:
    stmt = select(exists().where(Mark.paper_id == Paper.id, Paper.exam_subject_id == ExamSubject.id, *where))
    return bool(await db.scalar(stmt))


async def remove_subject(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, exam_subject_id: uuid.UUID) -> None:
    exam = await get_exam(db, exam_id, for_update=True)
    _require_status(exam, "open")
    es = await db.get(ExamSubject, exam_subject_id)
    if es is None or es.exam_id != exam_id:
        raise ProblemError(404, "exam_subject_not_found", "No such subject in this exam")
    if await _has_marks(db, ExamSubject.id == exam_subject_id):
        raise ProblemError(409, "has_marks", "Marks have been entered for this subject")
    await db.delete(es)
    audit("exams.subject_removed", actor=actor, exam_id=exam_id, subject_id=es.subject_id)


async def delete_exam(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID) -> None:
    exam = await get_exam(db, exam_id, for_update=True)
    _require_status(exam, "open", "locked")
    if exam.published_at is not None or await _has_marks(db, ExamSubject.exam_id == exam_id):
        raise ProblemError(409, "has_marks", "Exams with marks or published results cannot be deleted")
    used = text("SELECT EXISTS (SELECT 1 FROM exams, jsonb_each_text(component_exams) c WHERE c.value = :id)")
    if await db.scalar(used, {"id": str(exam_id)}):
        raise ProblemError(409, "used_by_composite", "A composite exam uses this exam")
    await db.delete(exam)
    audit("exams.deleted", actor=actor, exam_id=exam_id)


# ---------------------------------------------------------------- lock / unlock


async def lock(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID) -> Exam:
    exam = await get_exam(db, exam_id, for_update=True)
    _require_status(exam, "open")
    exam.status, exam.locked_at, exam.locked_by, exam.unlock_reason = "locked", func.now(), actor, None
    await db.flush()
    await db.refresh(exam)
    audit("exams.locked", actor=actor, exam_id=exam_id)
    return exam


async def unlock(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, reason: str) -> Exam:
    """Reopen entry. Published results stay visible until the exam is published again."""
    exam = await get_exam(db, exam_id, for_update=True)
    _require_status(exam, "locked", "published")
    was = exam.status
    exam.status, exam.unlock_reason = "open", reason
    await db.flush()
    await db.refresh(exam)
    audit("exams.unlocked", actor=actor, exam_id=exam_id, was=was, reason=reason)
    return exam


# ---------------------------------------------------------------- mark entry


async def _slot(db: AsyncSession, exam_id: uuid.UUID, paper_id: uuid.UUID) -> tuple[Exam, ExamSubject, Paper, Subject, GradeLevel]:
    row = (
        await db.execute(
            select(Exam, ExamSubject, Paper, Subject, GradeLevel)
            .join(ExamSubject, ExamSubject.exam_id == Exam.id)
            .join(Paper, Paper.exam_subject_id == ExamSubject.id)
            .join(Subject, Subject.id == ExamSubject.subject_id)
            .join(GradeLevel, GradeLevel.id == ExamSubject.grade_level_id)
            .where(Exam.id == exam_id, Paper.id == paper_id)
        )
    ).first()
    if row is None:
        raise ProblemError(404, "paper_not_found", "No such paper in this exam")
    return row.tuple()


async def _allowed_streams(db: AsyncSession, principal: Principal, term_id: uuid.UUID, subject_id: uuid.UUID) -> set[uuid.UUID] | None:
    """Streams the caller may enter marks for: None = all (exam managers)."""
    if principal.has(MANAGE):
        return None
    if principal.is_support or not principal.has("marks:write"):
        return set()
    rows = await db.scalars(
        select(TeachingAllocation.stream_id)
        .join(Staff, Staff.id == TeachingAllocation.staff_id)
        .where(Staff.user_id == principal.user_id, TeachingAllocation.term_id == term_id, TeachingAllocation.subject_id == subject_id)
    )
    return set(rows.all())


async def _level_codes(db: AsyncSession, exam: Exam, es: ExamSubject, level: GradeLevel) -> list[str]:
    assignment = await grading.resolve(db, grading.Scope(level.band, level.id, es.subject_id, exam.id))
    engine = await db.scalar(select(GradingScheme.engine).where(GradingScheme.id == assignment.scheme_id))
    return list(ENGINE_CODES.get(engine or "", ()))


async def _year_of(db: AsyncSession, term_id: uuid.UUID) -> uuid.UUID:
    return await db.scalar(select(Term.academic_year_id).where(Term.id == term_id))  # type: ignore[return-value]


_SAVE_SQL = text("""
WITH input AS (
    SELECT * FROM unnest(CAST(:learner_ids AS uuid[]), CAST(:scores AS numeric[]), CAST(:levels AS text[]), CAST(:statuses AS text[]))
        AS t(learner_id, score, level_code, status_code)
), old AS (
    SELECT m.learner_id, m.score, m.level_code, m.status_code
    FROM marks m
    WHERE m.paper_id = :paper_id
      AND m.learner_id IN (SELECT learner_id FROM input UNION ALL SELECT unnest(CAST(:clear_ids AS uuid[])))
), saved AS (
    INSERT INTO marks (paper_id, learner_id, score, level_code, status_code, entered_by, updated_at)
    SELECT :paper_id, learner_id, score, level_code, status_code, :actor, now() FROM input
    ON CONFLICT (paper_id, learner_id) DO UPDATE
        SET score = EXCLUDED.score, level_code = EXCLUDED.level_code, status_code = EXCLUDED.status_code,
            entered_by = EXCLUDED.entered_by, updated_at = EXCLUDED.updated_at
        WHERE (marks.score, marks.level_code, marks.status_code)
            IS DISTINCT FROM (EXCLUDED.score, EXCLUDED.level_code, EXCLUDED.status_code)
    RETURNING learner_id, score, level_code, status_code
), cleared AS (
    DELETE FROM marks WHERE paper_id = :paper_id AND learner_id = ANY(CAST(:clear_ids AS uuid[]))
    RETURNING learner_id
), audited AS (
    INSERT INTO mark_audit (paper_id, learner_id, old_score, new_score, old_level, new_level, old_status, new_status, changed_by, reason)
    SELECT :paper_id, o.learner_id, o.score, s.score, o.level_code, s.level_code, o.status_code, s.status_code, :actor, :reason
    FROM old o
    LEFT JOIN saved s ON s.learner_id = o.learner_id
    LEFT JOIN cleared c ON c.learner_id = o.learner_id
    WHERE s.learner_id IS NOT NULL OR c.learner_id IS NOT NULL
    RETURNING 1
)
SELECT (SELECT count(*) FROM saved) AS saved, (SELECT count(*) FROM audited) AS changed, (SELECT count(*) FROM cleared) AS cleared
""")


async def save_marks(db: AsyncSession, principal: Principal, exam_id: uuid.UUID, batch: MarksBatch) -> BatchSaved:
    exam, es, paper, subject, level = await _slot(db, exam_id, batch.paper_id)
    _require_status(exam, "open")
    allowed = await _allowed_streams(db, principal, exam.term_id, subject.id)
    if allowed is not None and not allowed:
        raise ProblemError(403, "not_allocated", f"You do not teach {subject.name} this term")

    ids = [m.learner_id for m in batch.marks]
    year_id = await _year_of(db, exam.term_id)
    stmt = eligible_learners(level.id, subject.id, subject.is_compulsory, year_id).where(Learner.id.in_(ids))
    streams = {r.id: r.current_stream_id for r in (await db.execute(stmt)).all()}
    codes = await _level_codes(db, exam, es, level) if es.entry_mode == "level" else []

    errors: list[dict[str, str]] = []
    for m in batch.marks:
        if m.learner_id not in streams:
            errors.append({"learner_id": str(m.learner_id), "message": f"Not an active {level.name} learner taking {subject.name}"})
        elif allowed is not None and streams[m.learner_id] not in allowed:
            errors.append({"learner_id": str(m.learner_id), "message": f"You do not teach {subject.name} in this learner's stream"})
        elif es.entry_mode == "score" and m.level_code is not None:
            errors.append({"learner_id": str(m.learner_id), "message": "This paper takes scores, not levels"})
        elif es.entry_mode == "level" and m.score is not None:
            errors.append({"learner_id": str(m.learner_id), "message": "This paper takes performance levels, not scores"})
        elif m.score is not None and m.score > paper.max_score:  # type: ignore[operator]
            errors.append({"learner_id": str(m.learner_id), "message": f"Score is above the maximum of {paper.max_score}"})
        elif m.level_code is not None and m.level_code not in codes:
            errors.append({"learner_id": str(m.learner_id), "message": f"Level must be one of {', '.join(codes)}"})
    if errors:
        raise ProblemError(422, "invalid_marks", "Some marks were not accepted; nothing was saved", errors=errors)

    keep = [m for m in batch.marks if not (m.status == "PRESENT" and m.score is None and m.level_code is None)]
    clear = [m.learner_id for m in batch.marks if m not in keep]
    row = (
        await db.execute(
            _SAVE_SQL,
            {
                "paper_id": paper.id, "actor": principal.user_id, "reason": exam.unlock_reason,
                "learner_ids": [m.learner_id for m in keep], "scores": [m.score for m in keep],
                "levels": [m.level_code for m in keep], "statuses": [m.status for m in keep], "clear_ids": clear,
            },
        )
    ).one()
    result = BatchSaved(saved=row.saved, changed=row.changed, cleared=row.cleared)
    if exam.unlock_reason and result.changed:
        audit("marks.changed_after_unlock", actor=principal.user_id, exam_id=exam_id, paper_id=paper.id,
              count=result.changed, reason=exam.unlock_reason)
    return result


async def marks_grid(
    db: AsyncSession, principal: Principal, exam_id: uuid.UUID, paper_id: uuid.UUID, stream_id: uuid.UUID | None
) -> MarksGrid:
    exam, es, paper, subject, level = await _slot(db, exam_id, paper_id)
    allowed = await _allowed_streams(db, principal, exam.term_id, subject.id)
    # Teachers see only the streams they are allocated to: other streams' learners and
    # marks are not theirs to read. Platform support keeps a read-only view of the whole grid.
    read_only_support = principal.is_support
    if read_only_support:
        allowed = None
    elif allowed is not None and (not allowed or (stream_id is not None and stream_id not in allowed)):
        raise ProblemError(403, "not_allocated", f"You do not teach {subject.name} in this stream this term")
    year_id = await _year_of(db, exam.term_id)
    learners = eligible_learners(level.id, subject.id, subject.is_compulsory, year_id).subquery()
    stmt = (
        select(learners, Mark.score, Mark.level_code, Mark.status_code, Mark.updated_at)
        .outerjoin(Mark, and_(Mark.learner_id == learners.c.id, Mark.paper_id == paper_id))
        .order_by(learners.c.last_name, learners.c.first_name, learners.c.admission_no)
    )
    if stream_id:
        stmt = stmt.where(learners.c.current_stream_id == stream_id)
    if allowed is not None:
        stmt = stmt.where(learners.c.current_stream_id.in_(allowed))
    rows = (await db.execute(stmt)).all()
    editable = exam.status == "open" and not read_only_support
    return MarksGrid(
        exam_id=exam_id,
        paper=PaperOut.model_validate(paper),
        subject_id=subject.id,
        entry_mode=es.entry_mode,
        level_codes=await _level_codes(db, exam, es, level) if es.entry_mode == "level" else None,
        editable=editable,
        rows=[
            GridRow(
                learner_id=r.id, admission_no=r.admission_no, stream_id=r.current_stream_id,
                name=" ".join(p for p in (r.first_name, r.middle_name, r.last_name) if p),
                mark=GridMark(score=r.score, level_code=r.level_code, status=r.status_code, updated_at=r.updated_at)
                if r.status_code else None,
            )
            for r in rows
        ],
    )


# ---------------------------------------------------------------- progress


async def compute_progress(db: AsyncSession, exam: Exam) -> ProgressOut:
    year_id = await _year_of(db, exam.term_id)
    enrolled = exists().where(
        SubjectEnrolment.learner_id == Learner.id,
        SubjectEnrolment.subject_id == ExamSubject.subject_id,
        SubjectEnrolment.academic_year_id == year_id,
    )
    rows = (
        await db.execute(
            select(
                ExamSubject.id, ExamSubject.subject_id, Stream.id.label("stream_id"), Paper.id.label("paper_id"),
                func.count(Learner.id).label("expected"), func.count(Mark.learner_id).label("entered"),
            )
            .select_from(ExamSubject)
            .join(Subject, Subject.id == ExamSubject.subject_id)
            .join(Stream, Stream.grade_level_id == ExamSubject.grade_level_id)
            .join(Learner, and_(Learner.current_stream_id == Stream.id, Learner.status == "active"))
            .join(Paper, Paper.exam_subject_id == ExamSubject.id)
            .outerjoin(Mark, and_(Mark.paper_id == Paper.id, Mark.learner_id == Learner.id))
            .where(ExamSubject.exam_id == exam.id, or_(Subject.is_compulsory, enrolled))
            .group_by(ExamSubject.id, ExamSubject.subject_id, Stream.id, Paper.id)
        )
    ).all()
    slots: dict[tuple[uuid.UUID, uuid.UUID], SlotProgress] = {}
    for r in rows:
        slot = slots.setdefault(
            (r.id, r.stream_id),
            SlotProgress(exam_subject_id=r.id, subject_id=r.subject_id, stream_id=r.stream_id, expected=r.expected, papers=[], complete_pct=0),
        )
        slot.papers.append(PaperProgress(paper_id=r.paper_id, entered=r.entered))
    expected = entered = 0
    for slot in slots.values():
        want = slot.expected * len(slot.papers)
        got = sum(p.entered for p in slot.papers)
        slot.complete_pct = round(100 * got / want, 1) if want else 100.0
        expected, entered = expected + want, entered + got
    return ProgressOut(
        exam_id=exam.id,
        complete_pct=round(100 * entered / expected, 1) if expected else 0.0,
        slots=sorted(slots.values(), key=lambda s: s.complete_pct),
        computed_at=datetime.now(UTC),
    )


async def progress_json(db: AsyncSession, redis: Redis, tenant_id: uuid.UUID, exam_id: uuid.UUID) -> str:
    """Completion per subject and stream (cache-aside, 60 s; dropped on every mark save)."""
    key = progress_key(tenant_id, exam_id)
    raw = await redis.get(key)
    if raw:
        return raw
    raw = (await compute_progress(db, await get_exam(db, exam_id))).model_dump_json()
    await redis.set(key, raw, ex=PROGRESS_TTL_S)
    return raw


async def missing_marks_by_teacher(db: AsyncSession, exam: Exam) -> dict[uuid.UUID, int]:
    """Staff id -> incomplete subject-streams they are allocated, for reminders."""
    rows = await db.execute(
        select(TeachingAllocation.stream_id, TeachingAllocation.subject_id, TeachingAllocation.staff_id)
        .where(TeachingAllocation.term_id == exam.term_id)
    )
    allocations = {(stream_id, subject_id): staff_id for stream_id, subject_id, staff_id in rows}
    return missing_by_teacher(await compute_progress(db, exam), allocations)


def missing_by_teacher(progress: ProgressOut, allocations: dict[tuple[uuid.UUID, uuid.UUID], uuid.UUID]) -> dict[uuid.UUID, int]:
    """Staff id -> number of incomplete subject-streams, from allocations keyed (stream_id, subject_id)."""
    counts: dict[uuid.UUID, int] = defaultdict(int)
    for slot in progress.slots:
        staff_id = allocations.get((slot.stream_id, slot.subject_id))
        if staff_id and slot.complete_pct < 100:
            counts[staff_id] += 1
    return dict(counts)
