"""School structure. Reads come from one cached snapshot (`t:{tid}:structure`, 1 h),
dropped after every committed write."""

import logging
import uuid
from datetime import date

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemError
from app.core.logging import audit
from app.modules.people.models import Staff
from app.modules.structure.models import (
    AcademicYear,
    GradeLevel,
    Pathway,
    Stream,
    Subject,
    SubjectCombination,
    Term,
)
from app.modules.structure.schemas import (
    AcademicYearCreate,
    AcademicYearOut,
    AcademicYearUpdate,
    CombinationCreate,
    CombinationOut,
    GradeLevelOut,
    PathwayOut,
    StreamCreate,
    StreamOut,
    StreamUpdate,
    StructureOut,
    SubjectCreate,
    SubjectOut,
    SubjectUpdate,
    TermIn,
    TermOut,
)

logger = logging.getLogger(__name__)

CACHE_TTL_S = 3600


def cache_key(tenant_id: uuid.UUID) -> str:
    return f"t:{tenant_id}:structure"


async def invalidate(redis: Redis, tenant_id: uuid.UUID) -> None:
    await redis.delete(cache_key(tenant_id))


# ---------------------------------------------------------------- snapshot


async def build_snapshot(db: AsyncSession, today: date | None = None) -> StructureOut:
    today = today or date.today()
    years = list((await db.scalars(select(AcademicYear).order_by(AcademicYear.starts_on.desc()))).all())
    terms = list((await db.scalars(select(Term).order_by(Term.academic_year_id, Term.number))).all())
    levels = list((await db.scalars(select(GradeLevel).order_by(GradeLevel.sort_order))).all())
    streams = list((await db.scalars(select(Stream).order_by(Stream.grade_level_id, Stream.name))).all())
    subjects = list((await db.scalars(select(Subject).order_by(Subject.curriculum_code, Subject.code))).all())
    pathways = list((await db.scalars(select(Pathway).order_by(Pathway.code))).all())
    combos = list((await db.scalars(select(SubjectCombination).order_by(SubjectCombination.code))).all())

    year_out = {y.id: AcademicYearOut.model_validate(y) for y in years}
    for t in terms:
        year_out[t.academic_year_id].terms.append(TermOut.model_validate(t))
    current_year = next((y for y in years if y.is_current), None)
    current_term = None
    if current_year:
        in_year = [t for t in terms if t.academic_year_id == current_year.id]
        # The term running today, else the next one to start, else the last one.
        current_term = (
            next((t for t in in_year if t.starts_on <= today <= t.ends_on), None)
            or next((t for t in in_year if t.starts_on > today), None)
            or (in_year[-1] if in_year else None)
        )

    level_names = {lv.id: lv.name for lv in levels}
    stream_out = []
    for s in streams:
        out = StreamOut.model_validate(s)
        out.display_name = f"{level_names.get(s.grade_level_id, '')} {s.name}".strip()
        stream_out.append(out)

    return StructureOut(
        current_year_id=current_year.id if current_year else None,
        current_term_id=current_term.id if current_term else None,
        academic_years=list(year_out.values()),
        grade_levels=[GradeLevelOut.model_validate(lv) for lv in levels],
        streams=stream_out,
        subjects=[SubjectOut.model_validate(s) for s in subjects],
        pathways=[PathwayOut.model_validate(p) for p in pathways],
        subject_combinations=[CombinationOut.model_validate(c) for c in combos],
    )


async def snapshot_json(db: AsyncSession, redis: Redis, tenant_id: uuid.UUID) -> str:
    """The structure as ready-to-send JSON (cache-aside)."""
    raw = await redis.get(cache_key(tenant_id))
    if raw:
        return raw
    raw = (await build_snapshot(db)).model_dump_json()
    await redis.set(cache_key(tenant_id), raw, ex=CACHE_TTL_S)
    return raw


async def current_year_and_term(db: AsyncSession) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    snap = await build_snapshot(db)
    return snap.current_year_id, snap.current_term_id


# ---------------------------------------------------------------- writes


async def _flush(db: AsyncSession, conflict: str) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        raise ProblemError(409, "conflict", conflict) from exc


def _check_terms_inside(year_start: date, year_end: date, terms: list[TermIn]) -> None:
    numbers = [t.number for t in terms]
    if len(numbers) != len(set(numbers)):
        raise ProblemError(422, "duplicate_term", "Each term number may appear once")
    for t in terms:
        if t.starts_on < year_start or t.ends_on > year_end:
            raise ProblemError(422, "term_outside_year", f"Term {t.number} must fall within the academic year")


async def _make_current(db: AsyncSession, year_id: uuid.UUID) -> None:
    await db.execute(update(AcademicYear).where(AcademicYear.is_current, AcademicYear.id != year_id).values(is_current=False))
    await db.flush()


async def create_year(db: AsyncSession, actor: uuid.UUID, data: AcademicYearCreate) -> AcademicYear:
    _check_terms_inside(data.starts_on, data.ends_on, data.terms)
    year = AcademicYear(name=data.name, starts_on=data.starts_on, ends_on=data.ends_on, is_current=False)
    db.add(year)
    await _flush(db, f"An academic year named {data.name} already exists")
    if data.is_current:
        await _make_current(db, year.id)
        year.is_current = True
    for t in data.terms:
        db.add(Term(academic_year_id=year.id, name=t.name or f"Term {t.number}", **t.model_dump(exclude={"name"})))
    await _flush(db, "Duplicate term")
    audit("structure.year_created", actor=actor, year_id=year.id, name=year.name)
    return year


async def update_year(db: AsyncSession, actor: uuid.UUID, year_id: uuid.UUID, data: AcademicYearUpdate) -> AcademicYear:
    year = await db.get(AcademicYear, year_id, with_for_update=True)
    if year is None:
        raise ProblemError(404, "year_not_found", "No such academic year")
    changes = data.model_dump(exclude_unset=True)
    if changes.pop("is_current", None):
        await _make_current(db, year.id)
        year.is_current = True
    for key, value in changes.items():
        setattr(year, key, value)
    if year.ends_on <= year.starts_on:
        raise ProblemError(422, "invalid_dates", "ends_on must be after starts_on")
    terms = (await db.scalars(select(Term).where(Term.academic_year_id == year_id))).all()
    if any(t.starts_on < year.starts_on or t.ends_on > year.ends_on for t in terms):
        raise ProblemError(422, "term_outside_year", "Existing terms must fall within the academic year")
    await _flush(db, "An academic year with this name already exists")
    audit("structure.year_updated", actor=actor, year_id=year.id, fields=",".join(sorted(data.model_dump(exclude_unset=True))))
    return year


async def upsert_term(db: AsyncSession, actor: uuid.UUID, year_id: uuid.UUID, data: TermIn) -> Term:
    year = await db.get(AcademicYear, year_id)
    if year is None:
        raise ProblemError(404, "year_not_found", "No such academic year")
    _check_terms_inside(year.starts_on, year.ends_on, [data])
    term = await db.scalar(select(Term).where(Term.academic_year_id == year_id, Term.number == data.number))
    values = data.model_dump(exclude={"name"}) | {"name": data.name or f"Term {data.number}"}
    if term is None:
        term = Term(academic_year_id=year_id, **values)
        db.add(term)
    else:
        for key, value in values.items():
            setattr(term, key, value)
    await _flush(db, "Duplicate term")
    audit("structure.term_saved", actor=actor, year_id=year_id, number=data.number)
    return term


async def set_grade_level_active(db: AsyncSession, actor: uuid.UUID, level_id: uuid.UUID, active: bool) -> GradeLevel:
    level = await db.get(GradeLevel, level_id)
    if level is None:
        raise ProblemError(404, "class_not_found", "No such class")
    level.is_active = active
    await db.flush()
    audit("structure.class_toggled", actor=actor, code=level.code, active=active)
    return level


async def _check_class_teacher(db: AsyncSession, staff_id: uuid.UUID | None) -> None:
    if staff_id is not None:
        status = await db.scalar(select(Staff.status).where(Staff.id == staff_id))
        if status != "active":
            raise ProblemError(422, "invalid_class_teacher", "Class teacher must be an active staff member")


async def create_stream(db: AsyncSession, actor: uuid.UUID, data: StreamCreate) -> Stream:
    level = await db.get(GradeLevel, data.grade_level_id)
    if level is None or not level.is_active:
        raise ProblemError(422, "invalid_class", "Choose an active class")
    await _check_class_teacher(db, data.class_teacher_id)
    stream = Stream(**data.model_dump())
    db.add(stream)
    await _flush(db, f"{level.name} already has a stream named {data.name}")
    audit("structure.stream_created", actor=actor, stream_id=stream.id, name=f"{level.name} {stream.name}")
    return stream


async def update_stream(db: AsyncSession, actor: uuid.UUID, stream_id: uuid.UUID, data: StreamUpdate) -> Stream:
    stream = await db.get(Stream, stream_id, with_for_update=True)
    if stream is None:
        raise ProblemError(404, "stream_not_found", "No such stream")
    changes = data.model_dump(exclude_unset=True)
    if "class_teacher_id" in changes:
        await _check_class_teacher(db, changes["class_teacher_id"])
    for key, value in changes.items():
        setattr(stream, key, value)
    await _flush(db, "This class already has a stream with that name")
    audit("structure.stream_updated", actor=actor, stream_id=stream.id, fields=",".join(sorted(changes)))
    return stream


async def _check_subject_refs(db: AsyncSession, grade_levels: list[str] | None, pathway_id: uuid.UUID | None) -> None:
    if grade_levels:
        known = set((await db.scalars(select(GradeLevel.code).where(GradeLevel.code.in_(grade_levels)))).all())
        unknown = sorted(set(grade_levels) - known)
        if unknown:
            raise ProblemError(422, "unknown_class", f"Unknown class code(s): {', '.join(unknown)}")
    if pathway_id is not None and await db.get(Pathway, pathway_id) is None:
        raise ProblemError(422, "unknown_pathway", "No such pathway")


async def create_subject(db: AsyncSession, actor: uuid.UUID, data: SubjectCreate) -> Subject:
    await _check_subject_refs(db, data.grade_levels, data.pathway_id)
    subject = Subject(**data.model_dump())
    db.add(subject)
    await _flush(db, f"Subject code {data.code} already exists for {data.curriculum_code}")
    audit("structure.subject_created", actor=actor, subject_id=subject.id, code=subject.code)
    return subject


async def update_subject(db: AsyncSession, actor: uuid.UUID, subject_id: uuid.UUID, data: SubjectUpdate) -> Subject:
    subject = await db.get(Subject, subject_id, with_for_update=True)
    if subject is None:
        raise ProblemError(404, "subject_not_found", "No such subject")
    changes = data.model_dump(exclude_unset=True)
    await _check_subject_refs(db, changes.get("grade_levels"), changes.get("pathway_id"))
    for key, value in changes.items():
        setattr(subject, key, value)
    await db.flush()
    audit("structure.subject_updated", actor=actor, subject_id=subject.id, fields=",".join(sorted(changes)))
    return subject


async def create_combination(db: AsyncSession, actor: uuid.UUID, data: CombinationCreate) -> SubjectCombination:
    if await db.get(Pathway, data.pathway_id) is None:
        raise ProblemError(422, "unknown_pathway", "No such pathway")
    ids = list(dict.fromkeys(data.subject_ids))
    found = set((await db.scalars(select(Subject.id).where(Subject.id.in_(ids)))).all())
    if len(found) != len(ids):
        raise ProblemError(422, "unknown_subject", "One or more subjects do not exist")
    combo = SubjectCombination(pathway_id=data.pathway_id, code=data.code, name=data.name, subject_ids=ids)
    db.add(combo)
    await _flush(db, f"Combination code {data.code} already exists")
    audit("structure.combination_created", actor=actor, code=combo.code)
    return combo
