"""Learners, guardians, staff, placements and teaching allocations."""

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import ProblemError
from app.core.logging import audit
from app.core.pagination import Page, PageParams, apply_cursor, build_page
from app.modules.people.models import (
    ClassEnrolment,
    Guardian,
    Learner,
    LearnerGuardian,
    Staff,
    SubjectEnrolment,
    TeachingAllocation,
)
from app.modules.people.schemas import (
    AllocationIn,
    ExitIn,
    GuardianIn,
    GuardianOut,
    LearnerCreate,
    LearnerDetail,
    LearnerSummary,
    LearnerUpdate,
    PlacementIn,
    PlacementOut,
    PromotionIn,
    PromotionOut,
    StaffCreate,
    StaffOut,
    StaffUpdate,
    SubjectsIn,
)
from app.modules.structure.models import AcademicYear, GradeLevel, Stream, Subject, Term
from app.modules.structure.service import current_year_and_term
from app.tenants import service as tenant_users
from app.tenants.schemas import UserCreate


async def _flush(db: AsyncSession, conflict: str) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        raise ProblemError(409, "conflict", conflict) from exc


def _like_prefix(q: str) -> str:
    return q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


async def _current_year(db: AsyncSession) -> AcademicYear:
    year_id, _ = await current_year_and_term(db)
    year = await db.get(AcademicYear, year_id) if year_id else None
    if year is None:
        raise ProblemError(409, "no_current_year", "Set up the current academic year first")
    return year


async def _active_stream(db: AsyncSession, stream_id: uuid.UUID) -> Stream:
    stream = await db.scalar(
        select(Stream)
        .join(GradeLevel, GradeLevel.id == Stream.grade_level_id)
        .where(Stream.id == stream_id, Stream.is_active, GradeLevel.is_active)
    )
    if stream is None:
        raise ProblemError(422, "invalid_stream", "Choose an active stream")
    return stream


# ---------------------------------------------------------------- learners


async def list_learners(
    db: AsyncSession,
    params: PageParams,
    *,
    stream_id: uuid.UUID | None,
    grade_level_id: uuid.UUID | None,
    status: str | None,
    q: str | None,
) -> Page[LearnerSummary]:
    stmt = select(Learner)
    if stream_id:
        stmt = stmt.where(Learner.current_stream_id == stream_id)
    if grade_level_id:
        stmt = stmt.where(Learner.current_stream_id.in_(select(Stream.id).where(Stream.grade_level_id == grade_level_id)))
    if status:
        stmt = stmt.where(Learner.status == status)
    if q:
        pattern = _like_prefix(q)
        stmt = stmt.where(
            or_(
                func.lower(Learner.admission_no).like(pattern),
                func.lower(Learner.first_name).like(pattern),
                func.lower(Learner.last_name).like(pattern),
            )
        )
    rows = list((await db.scalars(apply_cursor(stmt, params, Learner.created_at, Learner.id))).all())
    page = build_page(rows, params)
    return Page[LearnerSummary](items=[LearnerSummary.model_validate(r) for r in page.items], next_cursor=page.next_cursor)


async def lock_capacity(db: AsyncSession) -> None:
    """Serialise learner creation and imports within this school until commit."""
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(current_schema() || '_learner_capacity'))"))


async def _check_capacity(db: AsyncSession, max_learners: Any) -> None:
    """Plan limit (`limits.max_learners`; null = unlimited)."""
    if max_learners is None:
        return
    await lock_capacity(db)
    active = await db.scalar(select(func.count()).select_from(Learner).where(Learner.status == "active"))
    if active >= int(max_learners):
        raise ProblemError(
            402, "learner_limit_reached", f"Your plan allows {max_learners} active learners; upgrade to add more"
        )


async def _link_guardian(db: AsyncSession, learner_id: uuid.UUID, data: GuardianIn) -> None:
    """Reuse the guardian with this phone if one exists (siblings share guardians)."""
    guardian_id = await db.scalar(
        pg_insert(Guardian)
        .values(id=uuid.uuid4(), name=data.name, phone=data.phone, phone_alt=data.phone_alt, email=data.email, national_id=data.national_id)
        .on_conflict_do_update(index_elements=[Guardian.phone], set_={"updated_at": func.now()})
        .returning(Guardian.id)
    )
    await db.execute(
        pg_insert(LearnerGuardian)
        .values(
            learner_id=learner_id, guardian_id=guardian_id, relationship=data.relationship,
            is_primary_contact=data.is_primary_contact, is_fee_payer=data.is_fee_payer,
        )
        .on_conflict_do_update(
            index_elements=[LearnerGuardian.learner_id, LearnerGuardian.guardian_id],
            set_={"relationship": data.relationship, "is_primary_contact": data.is_primary_contact, "is_fee_payer": data.is_fee_payer},
        )
    )


async def _place(db: AsyncSession, learner: Learner, stream: Stream, year: AcademicYear, reason: str, starts_on: date) -> None:
    await db.execute(
        update(ClassEnrolment)
        .where(ClassEnrolment.learner_id == learner.id, ClassEnrolment.ends_on.is_(None))
        # Never before the old placement began (e.g. a same-day stream change).
        .values(ends_on=func.greatest(ClassEnrolment.starts_on, starts_on - timedelta(days=1)))
    )
    db.add(ClassEnrolment(learner_id=learner.id, academic_year_id=year.id, stream_id=stream.id, reason=reason, starts_on=starts_on))
    learner.current_stream_id = stream.id


async def create_learner(db: AsyncSession, actor: uuid.UUID, data: LearnerCreate, max_learners: Any) -> Learner:
    await _check_capacity(db, max_learners)
    stream = await _active_stream(db, data.stream_id) if data.stream_id else None
    year = await _current_year(db) if stream else None

    learner = Learner(**data.model_dump(exclude={"stream_id", "guardians"}), status="active")
    db.add(learner)
    await _flush(db, f"Admission number {data.admission_no}, UPI or assessment number already in use")
    if stream and year:
        await _place(db, learner, stream, year, "admission", data.admitted_on or date.today())
    for g in data.guardians:
        await _link_guardian(db, learner.id, g)
    await db.flush()
    audit("learners.created", actor=actor, learner_id=learner.id, admission_no=learner.admission_no)
    return learner


async def _get_learner(db: AsyncSession, learner_id: uuid.UUID, *, for_update: bool = False) -> Learner:
    learner = await db.get(Learner, learner_id, with_for_update=for_update)
    if learner is None:
        raise ProblemError(404, "learner_not_found", "No such learner")
    return learner


async def learner_detail(db: AsyncSession, learner_id: uuid.UUID, actor: uuid.UUID) -> LearnerDetail:
    learner = await _get_learner(db, learner_id)
    guardians = (
        await db.execute(
            select(Guardian, LearnerGuardian)
            .join(LearnerGuardian, LearnerGuardian.guardian_id == Guardian.id)
            .where(LearnerGuardian.learner_id == learner_id)
            .order_by(LearnerGuardian.is_primary_contact.desc(), Guardian.name)
        )
    ).all()
    placements = (
        await db.scalars(
            select(ClassEnrolment)
            .where(ClassEnrolment.learner_id == learner_id)
            .order_by(ClassEnrolment.starts_on.desc(), ClassEnrolment.id.desc())
        )
    ).all()
    year_id, _ = await current_year_and_term(db)
    subject_ids = (
        list(
            (
                await db.scalars(
                    select(SubjectEnrolment.subject_id).where(
                        SubjectEnrolment.learner_id == learner_id, SubjectEnrolment.academic_year_id == year_id
                    )
                )
            ).all()
        )
        if year_id
        else []
    )
    detail = LearnerDetail.model_validate(learner)
    detail.guardians = [
        GuardianOut(
            id=g.id, name=g.name, phone=g.phone, phone_alt=g.phone_alt, email=g.email, national_id=g.national_id,
            relationship=link.relationship, is_primary_contact=link.is_primary_contact, is_fee_payer=link.is_fee_payer,
        )
        for g, link in guardians
    ]
    detail.placements = [PlacementOut.model_validate(p) for p in placements]
    detail.subject_ids = subject_ids
    audit("learners.viewed", actor=actor, learner_id=learner_id)  # PRD: reads of sensitive records are audited
    return detail


async def update_learner(db: AsyncSession, actor: uuid.UUID, learner_id: uuid.UUID, data: LearnerUpdate) -> Learner:
    learner = await _get_learner(db, learner_id, for_update=True)
    changes = data.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(learner, key, value)
    await _flush(db, "Admission number, UPI or assessment number already in use")
    audit("learners.updated", actor=actor, learner_id=learner_id, fields=",".join(sorted(changes)))
    return learner


async def add_guardian(db: AsyncSession, actor: uuid.UUID, learner_id: uuid.UUID, data: GuardianIn) -> None:
    await _get_learner(db, learner_id)
    await _link_guardian(db, learner_id, data)
    audit("learners.guardian_linked", actor=actor, learner_id=learner_id, phone=data.phone)


async def remove_guardian(db: AsyncSession, actor: uuid.UUID, learner_id: uuid.UUID, guardian_id: uuid.UUID) -> None:
    result = await db.execute(
        delete(LearnerGuardian).where(LearnerGuardian.learner_id == learner_id, LearnerGuardian.guardian_id == guardian_id)
    )
    if result.rowcount == 0:
        raise ProblemError(404, "guardian_not_linked", "This guardian is not linked to the learner")
    audit("learners.guardian_unlinked", actor=actor, learner_id=learner_id, guardian_id=guardian_id)


async def place_learner(db: AsyncSession, actor: uuid.UUID, learner_id: uuid.UUID, data: PlacementIn) -> Learner:
    learner = await _get_learner(db, learner_id, for_update=True)
    if learner.status != "active":
        raise ProblemError(409, "learner_not_active", f"Learner is {learner.status}")
    if learner.current_stream_id == data.stream_id:
        raise ProblemError(409, "already_in_stream", "The learner is already in this stream")
    stream = await _active_stream(db, data.stream_id)
    year = await _current_year(db)
    await _place(db, learner, stream, year, data.reason, data.starts_on or date.today())
    await db.flush()
    audit("learners.placed", actor=actor, learner_id=learner_id, stream_id=stream.id, reason=data.reason)
    return learner


async def exit_learner(db: AsyncSession, actor: uuid.UUID, learner_id: uuid.UUID, data: ExitIn) -> Learner:
    learner = await _get_learner(db, learner_id, for_update=True)
    if learner.status != "active":
        raise ProblemError(409, "learner_not_active", f"Learner is already {learner.status}")
    await db.execute(
        update(ClassEnrolment)
        .where(ClassEnrolment.learner_id == learner_id, ClassEnrolment.ends_on.is_(None))
        .values(ends_on=data.on)
    )
    learner.status, learner.left_on, learner.current_stream_id = data.status, data.on, None
    await db.flush()
    audit("learners.exited", actor=actor, learner_id=learner_id, status=data.status)
    return learner


async def set_subjects(db: AsyncSession, actor: uuid.UUID, learner_id: uuid.UUID, data: SubjectsIn) -> list[uuid.UUID]:
    await _get_learner(db, learner_id)
    year_id = data.academic_year_id or (await _current_year(db)).id
    ids = list(dict.fromkeys(data.subject_ids))
    if ids:
        found = set((await db.scalars(select(Subject.id).where(Subject.id.in_(ids), Subject.is_active))).all())
        if len(found) != len(ids):
            raise ProblemError(422, "unknown_subject", "One or more subjects do not exist or are inactive")
    await db.execute(
        delete(SubjectEnrolment).where(SubjectEnrolment.learner_id == learner_id, SubjectEnrolment.academic_year_id == year_id)
    )
    if ids:
        await db.execute(
            insert(SubjectEnrolment), [{"learner_id": learner_id, "academic_year_id": year_id, "subject_id": i} for i in ids]
        )
    audit("learners.subjects_set", actor=actor, learner_id=learner_id, count=len(ids))
    return ids


# ---------------------------------------------------------------- year-end promotion


async def promote(db: AsyncSession, actor: uuid.UUID, data: PromotionIn) -> PromotionOut:
    """Move every active learner up one class, into the same-named stream, for `to_year`.

    Learners in the top class of their curriculum graduate. A handful of bulk
    statements regardless of school size; `dry_run` reports without writing.
    """
    to_year = await db.get(AcademicYear, data.to_year_id)
    if to_year is None:
        raise ProblemError(404, "year_not_found", "No such academic year")

    level, nxt_level, stream, nxt_stream = aliased(GradeLevel), aliased(GradeLevel), aliased(Stream), aliased(Stream)
    next_level_id = (
        select(nxt_level.id)
        .where(nxt_level.curriculum_code == level.curriculum_code, nxt_level.sort_order > level.sort_order)
        .order_by(nxt_level.sort_order)
        .limit(1)
        .scalar_subquery()
    )
    stmt = (
        select(
            ClassEnrolment.id.label("enrolment_id"),
            ClassEnrolment.learner_id,
            ClassEnrolment.academic_year_id,
            level.name.label("level_name"),
            stream.name.label("stream_name"),
            next_level_id.label("next_level_id"),
            nxt_stream.id.label("next_stream_id"),
        )
        .join(Learner, Learner.id == ClassEnrolment.learner_id)
        .join(stream, stream.id == ClassEnrolment.stream_id)
        .join(level, level.id == stream.grade_level_id)
        .outerjoin(
            nxt_stream,
            and_(nxt_stream.grade_level_id == next_level_id, nxt_stream.name == stream.name, nxt_stream.is_active),
        )
        .where(ClassEnrolment.ends_on.is_(None), Learner.status == "active")
    )
    if data.grade_level_ids:
        stmt = stmt.where(level.id.in_(data.grade_level_ids))
    if data.exclude_learner_ids:
        stmt = stmt.where(ClassEnrolment.learner_id.not_in(data.exclude_learner_ids))
    rows = (await db.execute(stmt)).all()

    skipped = [r for r in rows if r.academic_year_id == to_year.id]
    rows = [r for r in rows if r.academic_year_id != to_year.id]
    graduates = [r for r in rows if r.next_level_id is None]
    movers = [r for r in rows if r.next_level_id is not None and r.next_stream_id is not None]
    missing = sorted({f"{r.level_name} {r.stream_name}" for r in rows if r.next_level_id is not None and r.next_stream_id is None})
    result = PromotionOut(
        dry_run=data.dry_run, promoted=len(movers), graduated=len(graduates),
        skipped_already_in_year=len(skipped), missing_streams=missing,
    )
    if data.dry_run:
        return result
    if missing:
        raise ProblemError(
            409, "missing_streams", "Create the next-class streams first: " + ", ".join(missing), missing_streams=missing
        )

    day_before = to_year.starts_on - timedelta(days=1)
    closing = [r.enrolment_id for r in movers + graduates]
    if closing:
        await db.execute(update(ClassEnrolment).where(ClassEnrolment.id.in_(closing)).values(ends_on=day_before))
    if movers:
        await db.execute(
            insert(ClassEnrolment),
            [
                {"id": uuid.uuid4(), "learner_id": r.learner_id, "academic_year_id": to_year.id, "stream_id": r.next_stream_id,
                 "reason": "promotion", "starts_on": to_year.starts_on}
                for r in movers
            ],
        )
        await db.execute(
            update(Learner),
            [{"id": r.learner_id, "current_stream_id": r.next_stream_id} for r in movers],
        )
    if graduates:
        await db.execute(
            update(Learner)
            .where(Learner.id.in_([r.learner_id for r in graduates]))
            .values(status="graduated", left_on=day_before, current_stream_id=None)
        )
    audit("learners.promoted", actor=actor, to_year=to_year.name, promoted=len(movers), graduated=len(graduates))
    return result


# ---------------------------------------------------------------- staff


async def list_staff(db: AsyncSession, params: PageParams, *, status: str | None, q: str | None) -> Page[StaffOut]:
    stmt = select(Staff)
    if status:
        stmt = stmt.where(Staff.status == status)
    if q:
        pattern = _like_prefix(q)
        stmt = stmt.where(or_(func.lower(Staff.first_name).like(pattern), func.lower(Staff.last_name).like(pattern), Staff.tsc_no.like(pattern)))
    rows = list((await db.scalars(apply_cursor(stmt, params, Staff.created_at, Staff.id))).all())
    page = build_page(rows, params)
    return Page[StaffOut](items=[StaffOut.model_validate(r) for r in page.items], next_cursor=page.next_cursor)


async def _check_qualified(db: AsyncSession, subject_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    ids = list(dict.fromkeys(subject_ids))
    if ids:
        found = set((await db.scalars(select(Subject.id).where(Subject.id.in_(ids)))).all())
        if len(found) != len(ids):
            raise ProblemError(422, "unknown_subject", "One or more subjects do not exist")
    return ids


async def create_staff(db: AsyncSession, actor: uuid.UUID, data: StaffCreate) -> Staff:
    subjects = await _check_qualified(db, data.subjects_qualified)
    staff = Staff(**data.model_dump(exclude={"login", "subjects_qualified"}), subjects_qualified=subjects)
    db.add(staff)
    await _flush(db, "A staff member with this TSC number already exists")
    if data.login:
        if not data.phone:
            raise ProblemError(422, "phone_required", "A phone number is needed to create a login")
        user = await tenant_users.create_user(
            db, actor, UserCreate(name=f"{data.first_name} {data.last_name}", phone=data.phone, email=data.email, roles=data.login.roles)
        )
        staff.user_id = user.id
        await db.flush()
    audit("staff.created", actor=actor, staff_id=staff.id, login=bool(data.login))
    return staff


async def get_staff(db: AsyncSession, staff_id: uuid.UUID) -> Staff:
    staff = await db.get(Staff, staff_id)
    if staff is None:
        raise ProblemError(404, "staff_not_found", "No such staff member")
    return staff


async def update_staff(db: AsyncSession, actor: uuid.UUID, staff_id: uuid.UUID, data: StaffUpdate) -> Staff:
    staff = await db.get(Staff, staff_id, with_for_update=True)
    if staff is None:
        raise ProblemError(404, "staff_not_found", "No such staff member")
    changes = data.model_dump(exclude_unset=True)
    if "subjects_qualified" in changes:
        changes["subjects_qualified"] = await _check_qualified(db, changes["subjects_qualified"])
    for key, value in changes.items():
        setattr(staff, key, value)
    await _flush(db, "A staff member with this TSC number already exists")
    audit("staff.updated", actor=actor, staff_id=staff_id, fields=",".join(sorted(changes)))
    return staff


# ---------------------------------------------------------------- teaching allocations


async def list_allocations(
    db: AsyncSession, *, term_id: uuid.UUID | None, stream_id: uuid.UUID | None, staff_id: uuid.UUID | None
) -> list[TeachingAllocation]:
    if term_id is None:
        _, term_id = await current_year_and_term(db)
    stmt = select(TeachingAllocation).where(TeachingAllocation.term_id == term_id)
    if stream_id:
        stmt = stmt.where(TeachingAllocation.stream_id == stream_id)
    if staff_id:
        stmt = stmt.where(TeachingAllocation.staff_id == staff_id)
    return list((await db.scalars(stmt.order_by(TeachingAllocation.stream_id, TeachingAllocation.subject_id))).all())


async def allocate(db: AsyncSession, actor: uuid.UUID, data: AllocationIn) -> TeachingAllocation:
    if await db.get(Term, data.term_id) is None:
        raise ProblemError(422, "unknown_term", "No such term")
    await _active_stream(db, data.stream_id)
    if await db.scalar(select(Subject.id).where(Subject.id == data.subject_id, Subject.is_active)) is None:
        raise ProblemError(422, "unknown_subject", "No such active subject")
    if await db.scalar(select(Staff.status).where(Staff.id == data.staff_id)) != "active":
        raise ProblemError(422, "invalid_staff", "Choose an active staff member")
    # One teacher per subject per stream per term: re-allocating replaces the teacher.
    allocation_id = await db.scalar(
        pg_insert(TeachingAllocation)
        .values(id=uuid.uuid4(), **data.model_dump())
        .on_conflict_do_update(constraint="uq_teaching_allocations_slot", set_={"staff_id": data.staff_id, "updated_at": func.now()})
        .returning(TeachingAllocation.id)
    )
    audit("allocations.set", actor=actor, allocation_id=allocation_id, staff_id=data.staff_id)
    return await db.get(TeachingAllocation, allocation_id, populate_existing=True)


async def remove_allocation(db: AsyncSession, actor: uuid.UUID, allocation_id: uuid.UUID) -> None:
    result = await db.execute(delete(TeachingAllocation).where(TeachingAllocation.id == allocation_id))
    if result.rowcount == 0:
        raise ProblemError(404, "allocation_not_found", "No such allocation")
    audit("allocations.removed", actor=actor, allocation_id=allocation_id)


async def staff_id_for_user(db: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    return await db.scalar(select(Staff.id).where(Staff.user_id == user_id))
