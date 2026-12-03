"""Grading configuration. The engines in `engines.py` do the arithmetic; this module
stores, versions and resolves the configuration they run on.

Bands of a version are cached at `t:{tid}:grading:{version_id}` (24 h); a version is
only ever changed in place before it is published, and that drops the key.
"""

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.core.errors import ProblemError
from app.core.logging import audit
from app.modules.exams.models import Exam
from app.modules.grading import engines
from app.modules.grading.engines import Band, BandError
from app.modules.grading.models import (
    AggregationPolicy,
    GradeBand,
    GradingScheme,
    GradingSchemeVersion,
    SchemeAssignment,
    WeightingTemplate,
)
from app.modules.grading.schemas import (
    AssignmentIn,
    BandIn,
    BandOut,
    BandsIn,
    PolicyCreate,
    PolicyUpdate,
    SchemeCreate,
    SchemeOut,
    SubjectGroupIn,
    VersionOut,
    WeightingIn,
    check_policy,
)
from app.modules.structure.models import GradeLevel, Subject
from app.platform.models import GradingSchemeTemplate

BANDS_TTL_S = 24 * 3600


def bands_key(tenant_id: uuid.UUID, version_id: uuid.UUID) -> str:
    return f"t:{tenant_id}:grading:{version_id}"


async def _flush(db: AsyncSession, conflict: str) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        raise ProblemError(409, "conflict", conflict) from exc


def _band(d: dict[str, Any]) -> Band:
    """From a template / cache / request dict."""
    points = d.get("points")
    return Band(
        code=d["code"],
        points=Decimal(str(points)) if points is not None else None,
        min_pct=int(d["min_pct"]),
        max_pct=int(d["max_pct"]),
        descriptor=d.get("descriptor"),
        rollup_code=d.get("rollup_code"),
    )


def _band_of(row: GradeBand) -> Band:
    points = Decimal(str(row.points)) if row.points is not None else None
    return Band(row.code, points, row.min_pct, row.max_pct, row.descriptor, row.rollup_code)


def validate_bands(engine: str, bands: Sequence[BandIn | dict[str, Any]]) -> list[Band]:
    try:
        return engines.engine_bands(engine, [_band(b if isinstance(b, dict) else b.model_dump()) for b in bands])
    except BandError as exc:
        raise ProblemError(422, "invalid_bands", str(exc)) from exc


def _band_rows(version_id: uuid.UUID, bands: list[Band]) -> list[dict[str, Any]]:
    return [
        {
            "id": uuid.uuid4(), "version_id": version_id, "code": b.code, "points": b.points, "min_pct": b.min_pct,
            "max_pct": b.max_pct, "descriptor": b.descriptor, "rollup_code": b.rollup_code, "sort_order": i,
        }
        for i, b in enumerate(bands)
    ]


# ---------------------------------------------------------------- seeding (provisioning)


async def seed_defaults(conn: AsyncConnection) -> int:
    """Copy the platform templates into a school's schema, with their default assignments.

    Runs in the provisioning transaction (search_path already on the new schema).
    Does nothing if the school already has schemes. Returns the number seeded.
    """
    if await conn.scalar(select(func.count()).select_from(GradingScheme)):
        return 0
    templates = (await conn.execute(select(GradingSchemeTemplate).order_by(GradingSchemeTemplate.code))).all()
    claimed: set[str] = set()
    for t in templates:
        bands = validate_bands(t.engine, t.bands)
        scheme_id = await conn.scalar(
            insert(GradingScheme)
            .values(name=t.name, engine=t.engine, template_code=t.code, template_version=t.version)
            .returning(GradingScheme.id)
        )
        version_id = await conn.scalar(
            insert(GradingSchemeVersion).values(scheme_id=scheme_id, version=1).returning(GradingSchemeVersion.id)
        )
        await conn.execute(insert(GradeBand), _band_rows(version_id, bands))
        for band in t.default_for:
            if band not in claimed:  # first template (by code) wins a band
                claimed.add(band)
                await conn.execute(insert(SchemeAssignment).values(scheme_id=scheme_id, level_band=band))
    return len(templates)


# ---------------------------------------------------------------- reading schemes


async def load_bands(db: AsyncSession, redis: Redis, tenant_id: uuid.UUID, version_id: uuid.UUID) -> list[Band]:
    """A version's bands, highest first (cache-aside)."""
    key = bands_key(tenant_id, version_id)
    raw = await redis.get(key)
    if raw:
        return [_band(r) for r in json.loads(raw)]
    rows = (await db.scalars(select(GradeBand).where(GradeBand.version_id == version_id).order_by(GradeBand.sort_order))).all()
    bands = [_band_of(r) for r in rows]
    payload = [
        {"code": b.code, "points": str(b.points) if b.points is not None else None, "min_pct": b.min_pct,
         "max_pct": b.max_pct, "descriptor": b.descriptor, "rollup_code": b.rollup_code}
        for b in bands
    ]
    await redis.set(key, json.dumps(payload), ex=BANDS_TTL_S)
    return bands


async def _current_versions(db: AsyncSession, scheme_ids: list[uuid.UUID]) -> dict[uuid.UUID, GradingSchemeVersion]:
    rows = (
        await db.scalars(
            select(GradingSchemeVersion)
            .where(GradingSchemeVersion.scheme_id.in_(scheme_ids))
            .distinct(GradingSchemeVersion.scheme_id)
            .order_by(GradingSchemeVersion.scheme_id, GradingSchemeVersion.version.desc())
        )
    ).all()
    return {v.scheme_id: v for v in rows}


async def _version_outs(db: AsyncSession, versions: list[GradingSchemeVersion]) -> dict[uuid.UUID, VersionOut]:
    ids = [v.id for v in versions]
    bands: dict[uuid.UUID, list[BandOut]] = {i: [] for i in ids}
    if ids:
        for b in await db.scalars(select(GradeBand).where(GradeBand.version_id.in_(ids)).order_by(GradeBand.sort_order)):
            bands[b.version_id].append(BandOut.model_validate(b))
    return {
        v.id: VersionOut(
            id=v.id, version=v.version, effective_from=v.effective_from, published_at=v.published_at,
            created_at=v.created_at, bands=bands[v.id],
        )
        for v in versions
    }


async def scheme_outs(db: AsyncSession, schemes: list[GradingScheme]) -> list[SchemeOut]:
    current = await _current_versions(db, [s.id for s in schemes])
    outs = await _version_outs(db, list(current.values()))
    latest = dict((await db.execute(select(GradingSchemeTemplate.code, GradingSchemeTemplate.version))).tuples().all())
    return [
        SchemeOut(
            id=s.id, name=s.name, engine=s.engine, template_code=s.template_code, template_version=s.template_version,
            template_update_available=bool(s.template_code and latest.get(s.template_code, 0) > (s.template_version or 0)),
            current=outs[current[s.id].id],
        )
        for s in schemes
    ]


async def list_schemes(db: AsyncSession) -> list[SchemeOut]:
    return await scheme_outs(db, list((await db.scalars(select(GradingScheme).order_by(GradingScheme.name))).all()))


async def _get_scheme(db: AsyncSession, scheme_id: uuid.UUID, *, for_update: bool = False) -> GradingScheme:
    scheme = await db.get(GradingScheme, scheme_id, with_for_update=for_update)
    if scheme is None:
        raise ProblemError(404, "scheme_not_found", "No such grading scheme")
    return scheme


async def get_scheme(db: AsyncSession, scheme_id: uuid.UUID) -> SchemeOut:
    return (await scheme_outs(db, [await _get_scheme(db, scheme_id)]))[0]


async def scheme_versions(db: AsyncSession, scheme_id: uuid.UUID) -> list[VersionOut]:
    await _get_scheme(db, scheme_id)
    versions = list(
        (
            await db.scalars(
                select(GradingSchemeVersion)
                .where(GradingSchemeVersion.scheme_id == scheme_id)
                .order_by(GradingSchemeVersion.version.desc())
            )
        ).all()
    )
    outs = await _version_outs(db, versions)
    return [outs[v.id] for v in versions]


async def list_templates(db: AsyncSession) -> list[GradingSchemeTemplate]:
    return list((await db.scalars(select(GradingSchemeTemplate).order_by(GradingSchemeTemplate.code))).all())


# ---------------------------------------------------------------- writing schemes


async def create_scheme(db: AsyncSession, actor: uuid.UUID, data: SchemeCreate) -> GradingScheme:
    template = None
    if data.template_code is not None:
        template = await db.get(GradingSchemeTemplate, data.template_code)
        if template is None:
            raise ProblemError(422, "unknown_template", f"No template {data.template_code}")
        engine, bands = template.engine, validate_bands(template.engine, template.bands)
    else:
        engine, bands = data.engine, validate_bands(data.engine, data.bands or [])  # type: ignore[arg-type]

    scheme = GradingScheme(
        name=data.name, engine=engine,
        template_code=template.code if template else None, template_version=template.version if template else None,
    )
    db.add(scheme)
    await _flush(db, f"A grading scheme named {data.name} already exists")
    version = GradingSchemeVersion(scheme_id=scheme.id, version=1, created_by=actor)
    db.add(version)
    await db.flush()
    await db.execute(insert(GradeBand), _band_rows(version.id, bands))
    audit("grading.scheme_created", actor=actor, scheme_id=scheme.id, engine=engine, template=data.template_code)
    return scheme


async def rename_scheme(db: AsyncSession, actor: uuid.UUID, scheme_id: uuid.UUID, name: str) -> GradingScheme:
    scheme = await _get_scheme(db, scheme_id, for_update=True)
    scheme.name = name
    await _flush(db, f"A grading scheme named {name} already exists")
    audit("grading.scheme_renamed", actor=actor, scheme_id=scheme_id)
    return scheme


async def _save_bands(
    db: AsyncSession, redis: Redis, tenant_id: uuid.UUID, actor: uuid.UUID, scheme: GradingScheme,
    bands: list[Band], data: BandsIn | None,
) -> GradingSchemeVersion:
    """Replace the current version's bands while it is unpublished; otherwise start a new version."""
    current = (await _current_versions(db, [scheme.id]))[scheme.id]
    if current.published_at is None:
        version = current
        await db.execute(delete(GradeBand).where(GradeBand.version_id == version.id))
        await redis.delete(bands_key(tenant_id, version.id))
    else:
        version = GradingSchemeVersion(scheme_id=scheme.id, version=current.version + 1, created_by=actor)
        db.add(version)
    if data is not None:
        version.effective_from = data.effective_from
    await db.flush()
    await db.execute(insert(GradeBand), _band_rows(version.id, bands))
    return version


async def set_bands(
    db: AsyncSession, redis: Redis, tenant_id: uuid.UUID, actor: uuid.UUID, scheme_id: uuid.UUID, data: BandsIn
) -> GradingSchemeVersion:
    scheme = await _get_scheme(db, scheme_id, for_update=True)
    bands = validate_bands(scheme.engine, data.bands)
    version = await _save_bands(db, redis, tenant_id, actor, scheme, bands, data)
    audit("grading.bands_saved", actor=actor, scheme_id=scheme_id, version=version.version)
    return version


async def apply_template(
    db: AsyncSession, redis: Redis, tenant_id: uuid.UUID, actor: uuid.UUID, scheme_id: uuid.UUID
) -> GradingSchemeVersion:
    scheme = await _get_scheme(db, scheme_id, for_update=True)
    template = await db.get(GradingSchemeTemplate, scheme.template_code) if scheme.template_code else None
    if template is None:
        raise ProblemError(409, "no_template", "This scheme was not copied from a platform template")
    if template.engine != scheme.engine:
        raise ProblemError(409, "engine_mismatch", "The template now uses a different engine; create a new scheme from it")
    version = await _save_bands(db, redis, tenant_id, actor, scheme, validate_bands(template.engine, template.bands), None)
    scheme.template_version = template.version
    audit("grading.template_applied", actor=actor, scheme_id=scheme_id, template=template.code,
          template_version=template.version, version=version.version)
    return version


# ---------------------------------------------------------------- assignments


@dataclass(frozen=True, slots=True)
class Scope:
    level_band: str | None
    grade_level_id: uuid.UUID | None
    subject_id: uuid.UUID | None
    exam_id: uuid.UUID | None


def pick_assignment(assignments: Sequence[SchemeAssignment], scope: Scope) -> SchemeAssignment | None:
    """The most specific assignment matching `scope`: exam > subject > class > level band."""
    best, best_score = None, -1
    for a in assignments:
        score = 0
        for column, weight in (("exam_id", 8), ("subject_id", 4), ("grade_level_id", 2), ("level_band", 1)):
            value = getattr(a, column)
            if value is None:
                continue
            if value != getattr(scope, column):
                break
            score += weight
        else:
            if score > best_score:
                best, best_score = a, score
    return best


async def all_assignments(db: AsyncSession) -> list[SchemeAssignment]:
    return list((await db.scalars(select(SchemeAssignment))).all())


async def list_assignments(db: AsyncSession, scheme_id: uuid.UUID | None, exam_id: uuid.UUID | None) -> list[SchemeAssignment]:
    stmt = select(SchemeAssignment).order_by(SchemeAssignment.created_at)
    if scheme_id:
        stmt = stmt.where(SchemeAssignment.scheme_id == scheme_id)
    if exam_id:
        stmt = stmt.where(SchemeAssignment.exam_id == exam_id)
    return list((await db.scalars(stmt)).all())


async def create_assignment(db: AsyncSession, actor: uuid.UUID, data: AssignmentIn) -> SchemeAssignment:
    await _get_scheme(db, data.scheme_id)
    if data.grade_level_id and await db.get(GradeLevel, data.grade_level_id) is None:
        raise ProblemError(422, "unknown_class", "No such class")
    if data.subject_id and await db.get(Subject, data.subject_id) is None:
        raise ProblemError(422, "unknown_subject", "No such subject")
    await check_exam_ref(db, data.exam_id)
    row = SchemeAssignment(**data.model_dump())
    db.add(row)
    await _flush(db, "An assignment with exactly this scope exists; delete it first")
    audit("grading.assigned", actor=actor, assignment_id=row.id, scheme_id=data.scheme_id)
    return row


async def check_exam_ref(db: AsyncSession, exam_id: uuid.UUID | None) -> None:
    if exam_id is None:
        return
    status = await db.scalar(select(Exam.status).where(Exam.id == exam_id))
    if status is None:
        raise ProblemError(422, "unknown_exam", "No such exam")
    if status in ("publishing", "published"):
        raise ProblemError(409, "exam_published", "Results are published; unlock the exam first")


async def delete_assignment(db: AsyncSession, actor: uuid.UUID, assignment_id: uuid.UUID) -> None:
    row = await db.get(SchemeAssignment, assignment_id)
    if row is None:
        raise ProblemError(404, "assignment_not_found", "No such assignment")
    await db.delete(row)
    audit("grading.unassigned", actor=actor, assignment_id=assignment_id, scheme_id=row.scheme_id)


async def resolve(db: AsyncSession, scope_in: Scope) -> SchemeAssignment:
    """Fill in the class's level band, then pick the assignment."""
    scope = scope_in
    if scope.grade_level_id is not None and scope.level_band is None:
        band = await db.scalar(select(GradeLevel.band).where(GradeLevel.id == scope.grade_level_id))
        if band is None:
            raise ProblemError(422, "unknown_class", "No such class")
        scope = Scope(band, scope.grade_level_id, scope.subject_id, scope.exam_id)
    picked = pick_assignment(await all_assignments(db), scope)
    if picked is None:
        raise ProblemError(404, "no_scheme", "No grading scheme is assigned for this class or subject")
    return picked


# ---------------------------------------------------------------- aggregation policies


def to_policy(row: AggregationPolicy) -> engines.Policy:
    return engines.Policy(
        code=row.code,
        method=row.method,
        best_n=row.best_n,
        groups=tuple(
            engines.SubjectGroup(g["name"], frozenset(g["codes"]), int(g["min_count"])) for g in row.required_subject_groups
        ),
        show_mean=row.show_mean,
        show_rank=row.show_rank,
    )


async def list_policies(db: AsyncSession) -> list[AggregationPolicy]:
    return list((await db.scalars(select(AggregationPolicy).order_by(AggregationPolicy.code))).all())


async def get_policy(db: AsyncSession, code: str) -> AggregationPolicy:
    row = await db.scalar(select(AggregationPolicy).where(AggregationPolicy.code == code))
    if row is None:
        raise ProblemError(404, "policy_not_found", f"No aggregation policy {code}")
    return row


async def create_policy(db: AsyncSession, actor: uuid.UUID, data: PolicyCreate) -> AggregationPolicy:
    row = AggregationPolicy(**data.model_dump(exclude={"required_subject_groups"}),
                            required_subject_groups=[g.model_dump() for g in data.required_subject_groups])
    db.add(row)
    await _flush(db, f"Policy {data.code} already exists")
    audit("grading.policy_created", actor=actor, code=data.code, method=data.method)
    return row


async def update_policy(db: AsyncSession, actor: uuid.UUID, code: str, data: PolicyUpdate) -> AggregationPolicy:
    row = await get_policy(db, code)
    changes = data.model_dump(exclude_unset=True)
    best_n = changes.get("best_n", row.best_n)
    groups = data.required_subject_groups if "required_subject_groups" in changes else [
        SubjectGroupIn.model_validate(g) for g in row.required_subject_groups
    ]
    try:
        check_policy(row.method, best_n, groups or [])
    except ValueError as exc:
        raise ProblemError(422, "invalid_policy", str(exc)) from exc
    if row.method == "NONE" and (changes.get("show_mean") or changes.get("show_rank")):
        raise ProblemError(422, "invalid_policy", "A NONE policy never shows means or ranks")
    for key, value in changes.items():
        setattr(row, key, value)
    if "required_subject_groups" in changes:
        row.required_subject_groups = [g.model_dump() for g in groups or []]
    await db.flush()
    audit("grading.policy_updated", actor=actor, code=code, fields=",".join(sorted(changes)))
    return row


# ---------------------------------------------------------------- weighting templates


def _components(data: WeightingIn) -> list[dict[str, Any]]:
    try:
        engines.check_weights([engines.Component(c.source, c.w) for c in data.components])
    except ValueError as exc:
        raise ProblemError(422, "invalid_weights", str(exc)) from exc
    return [{"source": c.source, "w": str(c.w)} for c in data.components]


async def list_weightings(db: AsyncSession) -> list[WeightingTemplate]:
    return list((await db.scalars(select(WeightingTemplate).order_by(WeightingTemplate.name))).all())


async def create_weighting(db: AsyncSession, actor: uuid.UUID, data: WeightingIn) -> WeightingTemplate:
    row = WeightingTemplate(name=data.name, components=_components(data))
    db.add(row)
    await _flush(db, f"A weighting template named {data.name} already exists")
    audit("grading.weighting_created", actor=actor, weighting_id=row.id)
    return row


async def update_weighting(db: AsyncSession, actor: uuid.UUID, weighting_id: uuid.UUID, data: WeightingIn) -> WeightingTemplate:
    row = await db.get(WeightingTemplate, weighting_id, with_for_update=True)
    if row is None:
        raise ProblemError(404, "weighting_not_found", "No such weighting template")
    row.name, row.components = data.name, _components(data)
    await _flush(db, f"A weighting template named {data.name} already exists")
    audit("grading.weighting_updated", actor=actor, weighting_id=row.id)
    return row


async def delete_weighting(db: AsyncSession, actor: uuid.UUID, weighting_id: uuid.UUID) -> None:
    row = await db.get(WeightingTemplate, weighting_id)
    if row is None:
        raise ProblemError(404, "weighting_not_found", "No such weighting template")
    await db.delete(row)
    audit("grading.weighting_deleted", actor=actor, weighting_id=weighting_id)
