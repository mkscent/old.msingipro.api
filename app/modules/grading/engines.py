"""Grading engines as pure functions: no I/O and no ORM, so they are easy to test and
cheap to run inside the publish worker over a whole school.

    bands = engine_bands("KCSE_12", rows)        # validated, highest band first
    band = grade_pct(Decimal("79.5"), bands)     # 80 after rounding -> A
    agg = aggregate(policy, [Graded("121", Decimal(12), Decimal(88)), ...])
    mean_grade(agg.mean_points, bands)           # A- for 10.57 (rounds to 11)

Percentages are rounded half-up to a whole number before grading, the way Kenyan
schools read mark sheets, so bands are whole-number ranges that must cover 0-100
with no gaps or overlaps.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

ENGINES = ("KCSE_12", "CBE_8", "KPSEA_4", "PERCENT")
STATUS_CODES = ("PRESENT", "ABSENT", "EXEMPT", "IRREGULAR", "WITHHELD")
AGGREGATION_METHODS = ("NONE", "ALL_SUBJECTS", "BEST_N")

# Fixed engines: codes from the highest band down, and the points each band carries.
ENGINE_CODES: dict[str, tuple[str, ...]] = {
    "KCSE_12": ("A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-", "E"),
    "CBE_8": ("EE1", "EE2", "ME1", "ME2", "AE1", "AE2", "BE1", "BE2"),
    "KPSEA_4": ("EE", "ME", "AE", "BE"),
}
# Engines whose marks can be entered as a performance level instead of a score.
LEVEL_ENGINES = frozenset({"CBE_8", "KPSEA_4"})

ONE = Decimal(1)
HUNDRED = Decimal(100)
CENT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Band:
    code: str
    points: Decimal | None
    min_pct: int
    max_pct: int
    descriptor: str | None = None
    rollup_code: str | None = None


@dataclass(frozen=True, slots=True)
class SubjectGroup:
    """At least `min_count` of the counted subjects must come from `codes`."""

    name: str
    codes: frozenset[str]
    min_count: int


@dataclass(frozen=True, slots=True)
class Policy:
    code: str
    method: str
    best_n: int | None = None
    groups: tuple[SubjectGroup, ...] = ()
    show_mean: bool = True
    show_rank: bool = True


@dataclass(frozen=True, slots=True)
class Graded:
    """One graded subject of one learner, as input to aggregation."""

    subject_code: str
    points: Decimal
    pct: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Aggregate:
    counted: tuple[str, ...]
    total_points: Decimal
    # None when the learner sat too few subjects (or missed a required group).
    mean_points: Decimal | None
    mean_pct: Decimal | None
    complete: bool


class BandError(ValueError):
    pass


def round_pct(pct: Decimal) -> int:
    value = int(pct.quantize(ONE, ROUND_HALF_UP))
    return min(100, max(0, value))


def _points_for(engine: str, code: str) -> Decimal:
    codes = ENGINE_CODES[engine]
    return Decimal(len(codes) - codes.index(code))


def engine_bands(engine: str, rows: Iterable[Band]) -> list[Band]:
    """Validate a scheme's bands and return them highest first.

    Fixed engines must use exactly their own codes in their own order; their points
    and (for CBE) the EE/ME/AE/BE roll-up are derived here, not trusted from input.
    """
    if engine not in ENGINES:
        raise BandError(f"Unknown engine {engine}")
    bands = sorted(rows, key=lambda b: b.min_pct, reverse=True)
    if not bands:
        raise BandError("A scheme needs at least one band")
    codes = [b.code for b in bands]
    if len(set(codes)) != len(codes):
        raise BandError("Band codes must be unique")
    for b in bands:
        if not 0 <= b.min_pct <= b.max_pct <= 100:
            raise BandError(f"Band {b.code}: need 0 <= min_pct <= max_pct <= 100")
    if bands[0].max_pct != 100 or bands[-1].min_pct != 0:
        raise BandError("Bands must cover 0 to 100")
    for upper, lower in zip(bands, bands[1:]):
        if lower.max_pct != upper.min_pct - 1:
            raise BandError(f"Bands {upper.code} and {lower.code} must meet with no gap or overlap")

    if engine in ENGINE_CODES:
        if tuple(codes) != ENGINE_CODES[engine]:
            raise BandError(f"{engine} bands must be, from the top: {', '.join(ENGINE_CODES[engine])}")
        return [
            Band(
                code=b.code,
                points=_points_for(engine, b.code),
                min_pct=b.min_pct,
                max_pct=b.max_pct,
                descriptor=b.descriptor,
                rollup_code=b.code[:2] if engine == "CBE_8" else None,
            )
            for b in bands
        ]

    points = [b.points for b in bands]
    if any(p is not None for p in points):
        if any(p is None for p in points):
            raise BandError("Give points for every band or for none")
        if any(hi <= lo for hi, lo in zip(points, points[1:])):  # type: ignore[operator]
            raise BandError("Points must fall from the highest band to the lowest")
    return bands


def grade_pct(pct: Decimal, bands: Sequence[Band]) -> Band:
    """The band a percentage falls in. CBE never awards zero: 0% is the bottom band (BE2)."""
    value = round_pct(pct)
    for band in bands:
        if band.min_pct <= value <= band.max_pct:
            return band
    raise BandError(f"No band covers {value}%")  # unreachable for validated bands


def band_for_code(code: str, bands: Sequence[Band]) -> Band | None:
    """For marks entered directly as a performance level (CBE rubric)."""
    return next((b for b in bands if b.code == code), None)


def subject_pct(papers: Iterable[tuple[Decimal, Decimal]]) -> Decimal:
    """Percentage over a subject's papers as (score, max_score): total scored over total possible."""
    scored = possible = Decimal(0)
    for score, max_score in papers:
        scored += score
        possible += max_score
    if possible <= 0:
        raise ValueError("A subject needs at least one paper with a maximum score")
    return (scored * HUNDRED / possible).quantize(CENT, ROUND_HALF_UP)


# Non-graded paper statuses, strongest first: one such paper decides the subject's status.
_STATUS_PRECEDENCE = ("WITHHELD", "IRREGULAR", "ABSENT", "EXEMPT")


def subject_status(statuses: Iterable[str | None], paper_count: int) -> str:
    """Status of a subject from its papers' mark statuses (None = no mark entered).

    PRESENT only when every paper has a present mark; MISSING when any paper has no
    mark at all. Non-present codes are never turned into a zero.
    """
    seen = list(statuses)
    if len(seen) < paper_count or any(s is None for s in seen):
        return "MISSING"
    for status in _STATUS_PRECEDENCE:
        if status in seen:
            return status
    return "PRESENT"


def aggregate(policy: Policy, graded: Sequence[Graded]) -> Aggregate | None:
    """Total and mean for one learner, or None when the policy hides them (NONE)."""
    if policy.method == "NONE":
        return None
    ranked = sorted(graded, key=lambda g: (g.points, g.pct if g.pct is not None else Decimal(-1)), reverse=True)

    if policy.method == "ALL_SUBJECTS":
        chosen = ranked
        divisor = len(chosen)
        complete = bool(chosen)
    else:
        n = policy.best_n or 0
        chosen: list[Graded] = []
        complete = True
        for group in policy.groups:
            in_group = [g for g in ranked if g.subject_code in group.codes and g not in chosen]
            picked = in_group[: group.min_count]
            if len(picked) < group.min_count:
                complete = False
            chosen.extend(picked)
        chosen.extend([g for g in ranked if g not in chosen][: max(0, n - len(chosen))])
        chosen = chosen[:n] if len(chosen) > n else chosen
        divisor = n
        complete = complete and len(chosen) == n

    total = sum((g.points for g in chosen), Decimal(0))
    pcts = [g.pct for g in chosen if g.pct is not None]
    mean_points = (total / divisor).quantize(Decimal("0.001"), ROUND_HALF_UP) if complete and divisor else None
    mean_pct = (sum(pcts, Decimal(0)) / len(pcts)).quantize(CENT, ROUND_HALF_UP) if complete and pcts else None
    return Aggregate(
        counted=tuple(g.subject_code for g in chosen),
        total_points=total,
        mean_points=mean_points,
        mean_pct=mean_pct,
        complete=complete,
    )


def mean_grade(mean_points: Decimal, bands: Sequence[Band]) -> Band | None:
    """Grade for a mean: points rounded half-up, e.g. KCSE 10.57 -> 11 -> A-.

    For schemes whose points are not whole steps, the highest band at or below the
    rounded mean. None when the scheme has no points.
    """
    with_points = [b for b in bands if b.points is not None]
    if not with_points:
        return None
    target = mean_points.quantize(ONE, ROUND_HALF_UP)
    for band in sorted(with_points, key=lambda b: b.points, reverse=True):  # type: ignore[arg-type, return-value]
        if band.points <= target:  # type: ignore[operator]
            return band
    return min(with_points, key=lambda b: b.points)  # type: ignore[arg-type, return-value]


@dataclass(frozen=True, slots=True)
class Component:
    source: str
    weight: Decimal


def check_weights(components: Sequence[Component]) -> None:
    sources = [c.source for c in components]
    if not components or len(set(sources)) != len(sources):
        raise ValueError("Give each source once")
    if any(c.weight <= 0 for c in components):
        raise ValueError("Weights must be positive")
    if abs(sum((c.weight for c in components), Decimal(0)) - ONE) > Decimal("0.0001"):
        raise ValueError("Weights must add up to 1")


def weighted_pct(components: Sequence[Component], pct_by_source: dict[str, Decimal | None]) -> Decimal | None:
    """Combine component percentages, e.g. KJSEA 0.2 KPSEA + 0.2 SBA + 0.6 KJSEA.
    None if any component is missing: a partial weighted score would mislead."""
    total = Decimal(0)
    for c in components:
        pct = pct_by_source.get(c.source)
        if pct is None:
            return None
        total += pct * c.weight
    return total.quantize(CENT, ROUND_HALF_UP)
