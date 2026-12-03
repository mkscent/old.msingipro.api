import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.core.logging import audit
from app.core.pagination import Page, PageParams, apply_cursor, build_page
from app.modules.people.models import Guardian, Learner, LearnerGuardian
from app.modules.people.schemas import LearnerSummary
from app.tenants.models import User, UserRole
from app.tenants.permissions import PARENT


async def enable_account(db: AsyncSession, actor: uuid.UUID, guardian_id: uuid.UUID) -> uuid.UUID:
    guardian = await db.get(Guardian, guardian_id, with_for_update=True)
    if guardian is None:
        raise ProblemError(404, "guardian_not_found", "No such guardian")
    # The school approves the link. An OTP request alone must never create a
    # relationship or infer ownership from a supplied learner/admission number.
    await db.execute(
        insert(User).values(id=uuid7(), name=guardian.name, phone=guardian.phone, status="active")
        .on_conflict_do_nothing(index_elements=[User.phone])
    )
    user = await db.scalar(select(User).where(User.phone == guardian.phone).with_for_update())
    if user.status == "disabled":
        raise ProblemError(409, "account_disabled", "Enable this account before linking portal access")
    if guardian.user_id is not None and guardian.user_id != user.id:
        raise ProblemError(409, "guardian_account_conflict", "Remove the existing portal link first")
    other = await db.scalar(select(Guardian.id).where(Guardian.user_id == user.id, Guardian.id != guardian_id))
    if other is not None:
        raise ProblemError(409, "guardian_account_conflict", "This account is linked to another guardian")
    guardian.user_id = user.id
    await db.execute(insert(UserRole).values(user_id=user.id, role_code=PARENT).on_conflict_do_nothing())
    try:
        await db.flush()
    except IntegrityError as exc:
        raise ProblemError(409, "guardian_account_conflict", "This account is already linked") from exc
    audit("parent.account_enabled", actor=actor, guardian_id=guardian.id, user_id=user.id)
    return user.id


async def disable_account(db: AsyncSession, actor: uuid.UUID, guardian_id: uuid.UUID) -> None:
    guardian = await db.get(Guardian, guardian_id, with_for_update=True)
    if guardian is None:
        raise ProblemError(404, "guardian_not_found", "No such guardian")
    guardian.user_id = None
    await db.flush()
    # Keep the login and any staff roles. Every portal read checks the live link.
    audit("parent.account_disabled", actor=actor, guardian_id=guardian.id)


def linked_learners(user_id: uuid.UUID):
    return (
        select(Learner).join(LearnerGuardian, LearnerGuardian.learner_id == Learner.id)
        .join(Guardian, Guardian.id == LearnerGuardian.guardian_id)
        .where(Guardian.user_id == user_id)
    )


async def list_learners(db: AsyncSession, user_id: uuid.UUID, params: PageParams) -> Page[LearnerSummary]:
    rows = list((await db.scalars(apply_cursor(linked_learners(user_id), params, Learner.created_at, Learner.id))).all())
    page = build_page(rows, params)
    audit("parent.learners_read", user_id=user_id)
    return Page[LearnerSummary](items=[LearnerSummary.model_validate(row) for row in page.items], next_cursor=page.next_cursor)


async def own_learner(db: AsyncSession, user_id: uuid.UUID, learner_id: uuid.UUID) -> Learner:
    learner = await db.scalar(linked_learners(user_id).where(Learner.id == learner_id))
    if learner is None:
        # Identical response for nonexistent and other guardians' learners.
        raise ProblemError(404, "learner_not_found", "No such learner")
    audit("parent.learner_read", user_id=user_id, learner_id=learner_id)
    return learner
