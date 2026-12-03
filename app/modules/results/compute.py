"""Turning one exam's marks into results. Pure: the publish job loads everything,
calls `compute`, and writes the rows it returns.

Per learner and subject: the papers' statuses decide the subject status (a non-present
code is never a zero); present subjects are graded on their percentage (or the level
entered); the aggregation policy picks the counted subjects and the mean; positions
are competition ranks (1, 2, 2, 4) among complete learners, by mean points, then mean %.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.modules.grading import engines
from app.modules.grading.engines import Band, Graded, Policy


@dataclass(frozen=True, slots=True)
class Slot:
    """One subject of one class in the exam, with the scheme version that grades it."""

    grade_level_id: uuid.UUID
    subject_id: uuid.UUID
    subject_code: str
    is_compulsory: bool
    entry_mode: str
    papers: tuple[tuple[uuid.UUID, Decimal | None], ...]
    version_id: uuid.UUID
    bands: tuple[Band, ...]


@dataclass(frozen=True, slots=True)
class LearnerIn:
    id: uuid.UUID
    stream_id: uuid.UUID
    grade_level_id: uuid.UUID
    optional_subjects: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class MarkIn:
    score: Decimal | None
    level_code: str | None
    status: str


@dataclass
class Computed:
    results: list[dict[str, Any]] = field(default_factory=list)
    subject_results: list[dict[str, Any]] = field(default_factory=list)


# pct for (learner, subject) in a composite exam, from the components' published results.
CompositePct = Callable[[uuid.UUID, uuid.UUID], Decimal | None]


def competition_ranks(keys: dict[uuid.UUID, tuple[Decimal, Decimal]]) -> dict[uuid.UUID, int]:
    """1, 2, 2, 4: equal keys share a position."""
    ordered = sorted(keys.items(), key=lambda kv: kv[1], reverse=True)
    ranks: dict[uuid.UUID, int] = {}
    previous: tuple[Decimal, Decimal] | None = None
    for i, (learner_id, key) in enumerate(ordered, start=1):
        if key != previous:
            position, previous = i, key
        ranks[learner_id] = position
    return ranks


def _grade_subject(
    slot: Slot, learner_id: uuid.UUID, marks: dict[tuple[uuid.UUID, uuid.UUID], MarkIn], composite: CompositePct | None
) -> dict[str, Any]:
    row: dict[str, Any] = {"status": "MISSING", "pct": None, "band": None}
    if composite is not None:
        pct = composite(learner_id, slot.subject_id)
        if pct is not None:
            row.update(status="PRESENT", pct=pct, band=engines.grade_pct(pct, slot.bands))
        return row

    entered = [marks.get((paper_id, learner_id)) for paper_id, _ in slot.papers]
    row["status"] = engines.subject_status([m.status if m else None for m in entered], len(slot.papers))
    if row["status"] != "PRESENT":
        return row
    if slot.entry_mode == "level":
        row["band"] = engines.band_for_code(entered[0].level_code or "", slot.bands)  # type: ignore[union-attr]
        if row["band"] is None:  # level code no longer in the scheme
            row["status"] = "MISSING"
        return row
    pct = engines.subject_pct((m.score, max_score) for m, (_, max_score) in zip(entered, slot.papers))  # type: ignore[union-attr, misc]
    row.update(pct=pct, band=engines.grade_pct(pct, slot.bands))
    return row


def compute(
    exam_id: uuid.UUID,
    policy: Policy,
    slots: Iterable[Slot],
    learners: Iterable[LearnerIn],
    marks: dict[tuple[uuid.UUID, uuid.UUID], MarkIn],
    mean_bands: dict[uuid.UUID, tuple[Band, ...]],
    previous: dict[uuid.UUID, tuple[uuid.UUID, Decimal]],
    composite: CompositePct | None = None,
) -> Computed:
    """`mean_bands`: per class, the bands that turn a mean into a mean grade.
    `previous`: per learner, (exam id, mean points) of their last published exam."""
    by_level: dict[uuid.UUID, list[Slot]] = defaultdict(list)
    for slot in slots:
        by_level[slot.grade_level_id].append(slot)

    out = Computed()
    rank_keys: dict[str, dict[uuid.UUID, dict[uuid.UUID, tuple[Decimal, Decimal]]]] = {
        "stream": defaultdict(dict), "class": defaultdict(dict)
    }
    sizes: dict[str, dict[uuid.UUID, int]] = {"stream": defaultdict(int), "class": defaultdict(int)}
    for learner in learners:
        taken = [
            s for s in by_level.get(learner.grade_level_id, [])
            if s.is_compulsory or s.subject_id in learner.optional_subjects
        ]
        if not taken:
            continue
        graded: list[Graded] = []
        subject_rows: list[dict[str, Any]] = []
        for slot in taken:
            g = _grade_subject(slot, learner.id, marks, composite)
            band: Band | None = g["band"]
            subject_rows.append({
                "exam_id": exam_id, "learner_id": learner.id, "subject_id": slot.subject_id,
                "scheme_version_id": slot.version_id, "status": g["status"], "pct": g["pct"],
                "grade_code": band.code if band else None, "points": band.points if band else None,
                "rollup_code": band.rollup_code if band else None, "descriptor": band.descriptor if band else None,
                "counted": False, "_code": slot.subject_code,
            })
            if band is not None and band.points is not None:
                graded.append(Graded(slot.subject_code, band.points, g["pct"]))

        agg = engines.aggregate(policy, graded)
        counted = set(agg.counted) if agg else set()
        for row in subject_rows:
            row["counted"] = row.pop("_code") in counted
        out.subject_results.extend(subject_rows)

        mean_points = agg.mean_points if agg else None
        grade = engines.mean_grade(mean_points, mean_bands.get(learner.grade_level_id, ())) if mean_points is not None else None
        prev = previous.get(learner.id)
        result = {
            "exam_id": exam_id, "learner_id": learner.id, "stream_id": learner.stream_id,
            "grade_level_id": learner.grade_level_id,
            "subjects_sat": sum(1 for r in subject_rows if r["status"] == "PRESENT"),
            "subjects_counted": len(counted),
            "complete": bool(agg and agg.complete),
            "total_points": agg.total_points if agg and policy.show_mean else None,
            "mean_points": mean_points if policy.show_mean else None,
            "mean_pct": agg.mean_pct if agg and policy.show_mean else None,
            "mean_grade": grade.code if grade and policy.show_mean else None,
            "stream_position": None, "stream_size": None, "class_position": None, "class_size": None,
            "previous_exam_id": prev[0] if prev and mean_points is not None and policy.show_mean else None,
            "deviation": mean_points - prev[1] if prev and mean_points is not None and policy.show_mean else None,
        }
        out.results.append(result)
        if policy.show_rank and agg and agg.complete and mean_points is not None:
            key = (mean_points, agg.mean_pct or Decimal(0))
            rank_keys["stream"][learner.stream_id][learner.id] = key
            rank_keys["class"][learner.grade_level_id][learner.id] = key

    if policy.show_rank:
        positions: dict[str, dict[uuid.UUID, int]] = {"stream": {}, "class": {}}
        for scope in ("stream", "class"):
            for group, keys in rank_keys[scope].items():
                positions[scope].update(competition_ranks(keys))
                sizes[scope][group] = len(keys)
        for r in out.results:
            if r["learner_id"] in positions["stream"]:
                r["stream_position"] = positions["stream"][r["learner_id"]]
                r["stream_size"] = sizes["stream"][r["stream_id"]]
                r["class_position"] = positions["class"][r["learner_id"]]
                r["class_size"] = sizes["class"][r["grade_level_id"]]
    return out
