"""Mastery, dynamics, streak and exam-readiness calculations.

Pure domain logic: only standard library, no ORM / SQLAlchemy / network.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import exp, isfinite
import re
from typing import Any, Iterable, Sequence

__all__ = [
    "MIN_ATTEMPTS",
    "MIN_TOPICS",
    "DISCLAIMER",
    "MasteryEvidence",
    "MasterySnapshot",
    "compute_mastery",
    "status_for_mastery",
    "accuracy_percent",
    "compute_streak",
    "DynamicsPoint",
    "build_dynamics",
    "statement_preview",
    "ReadinessResult",
    "compute_readiness",
]

MIN_ATTEMPTS = 10
MIN_TOPICS = 3
DISCLAIMER = "Прогноз готовности не является прогнозом экзаменационного балла."

_WHITESPACE_RE = re.compile(r"\s+", re.UNICODE)

_MASTERY_DECAY = 0.85


@dataclass(frozen=True)
class MasteryEvidence:
    """One piece of evidence about a topic: an attempt's score."""

    score: float
    is_correct: bool
    created_at: datetime


@dataclass(frozen=True)
class MasterySnapshot:
    """Aggregated mastery for one topic."""

    attempts: int
    correct: int
    mastery: float
    confidence: float
    status: str
    last_attempt_at: datetime | None


@dataclass(frozen=True)
class DynamicsPoint:
    """Activity/accuracy for one day."""

    date: date
    attempts: int
    correct: int
    accuracy_percent: float


@dataclass(frozen=True)
class ReadinessResult:
    """Exam readiness indicator or a gated "not enough data" state."""

    status: str
    percent: int | None
    level: str | None
    confidence: str
    data_points: int
    min_data_points: int
    topics_covered: int
    min_topics: int
    diagnostic_completed: bool
    basis: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not isfinite(result):
        return default
    return result


def _as_date(value: Any) -> date | None:
    """Normalize a date/datetime to a date; return None for other values."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _plural_ru(number: int, one: str, few: str, many: str) -> str:
    """Russian plural form for the given count (1 попытка, 2 попытки, 5 попыток)."""
    n = abs(int(number))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _format_number(value: float) -> str:
    """Human-friendly number: 60.0 -> "60", 58.5 -> "58.5"."""
    number = _to_float(value, 0.0)
    if number.is_integer():
        return str(int(number))
    return f"{number:g}"


# ---------------------------------------------------------------------------
# Mastery / status / accuracy
# ---------------------------------------------------------------------------


def status_for_mastery(mastery: float) -> str:
    """Map mastery (0..1) to strong / developing / weak."""
    value = _to_float(mastery, 0.0)
    if value >= 0.75:
        return "strong"
    if value >= 0.45:
        return "developing"
    return "weak"


def compute_mastery(evidence: Sequence[MasteryEvidence]) -> MasterySnapshot:
    """Compute an exponentially weighted mastery snapshot.

    Evidence is ordered by ``created_at`` ascending (stable for equal
    timestamps).  Each step: ``total = total * 0.85 + 1`` and
    ``weighted = weighted * 0.85 + score``; the final mastery is
    ``(weighted + 1) / (total + 2)`` rounded to 2 digits (Bayesian prior 0.5
    with weight 2).  Empty evidence yields ``not_assessed``.
    """
    items = list(evidence) if evidence is not None else []
    if not items:
        return MasterySnapshot(
            attempts=0,
            correct=0,
            mastery=0.0,
            confidence=0.0,
            status="not_assessed",
            last_attempt_at=None,
        )

    ordered = sorted(items, key=lambda item: item.created_at)

    total = 0.0
    weighted = 0.0
    correct = 0
    for item in ordered:
        default_score = 1.0 if item.is_correct else 0.0
        score = _to_float(item.score, default_score)
        score = min(1.0, max(0.0, score))
        total = total * _MASTERY_DECAY + 1.0
        weighted = weighted * _MASTERY_DECAY + score
        if item.is_correct:
            correct += 1

    count = len(ordered)
    mastery = round((weighted + 1.0) / (total + 2.0), 2)
    confidence = round(1.0 - exp(-count / 2.0), 2)
    return MasterySnapshot(
        attempts=count,
        correct=correct,
        mastery=mastery,
        confidence=confidence,
        status=status_for_mastery(mastery),
        last_attempt_at=ordered[-1].created_at,
    )


def accuracy_percent(correct: int, attempts: int) -> float:
    """Accuracy in percent rounded to 1 digit; 0.0 when there are no attempts."""
    try:
        good = float(correct)
        total = float(attempts)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not isfinite(good) or not isfinite(total) or total <= 0:
        return 0.0
    return round(100.0 * good / total, 1)


def compute_streak(activity_dates: Iterable[date], today: date) -> int:
    """Count consecutive active days ending today (or yesterday).

    Future dates are ignored; duplicates are collapsed.  If neither today nor
    yesterday has activity the streak is 0.
    """
    today_date = _as_date(today)
    if today_date is None:
        return 0

    active: set[date] = set()
    for value in activity_dates or ():
        day = _as_date(value)
        if day is not None and day <= today_date:
            active.add(day)
    if not active:
        return 0

    if today_date in active:
        cursor = today_date
    elif (today_date - timedelta(days=1)) in active:
        cursor = today_date - timedelta(days=1)
    else:
        return 0

    streak = 0
    while cursor in active:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


# ---------------------------------------------------------------------------
# Dynamics / preview
# ---------------------------------------------------------------------------


def build_dynamics(
    attempts: Sequence[tuple[date, bool]],
    *,
    days: int,
    today: date,
) -> list[DynamicsPoint]:
    """Aggregate attempts per day for the last ``days`` days (inclusive).

    Only days with at least one attempt are returned, ascending.  Attempts
    outside ``[today - days + 1, today]`` (including future ones) are ignored.
    ``days <= 0`` yields an empty list.
    """
    try:
        day_count = int(days)
    except (TypeError, ValueError, OverflowError):
        return []
    if day_count <= 0:
        return []
    today_date = _as_date(today)
    if today_date is None:
        return []

    try:
        start = today_date - timedelta(days=day_count - 1)
    except (OverflowError, ValueError):
        start = date.min

    buckets: dict[date, list[int]] = {}
    for entry in attempts or ():
        try:
            raw_date, is_correct = entry
        except (TypeError, ValueError):
            continue
        day = _as_date(raw_date)
        if day is None or day < start or day > today_date:
            continue
        bucket = buckets.setdefault(day, [0, 0])
        bucket[0] += 1
        if is_correct:
            bucket[1] += 1

    return [
        DynamicsPoint(
            date=day,
            attempts=buckets[day][0],
            correct=buckets[day][1],
            accuracy_percent=accuracy_percent(buckets[day][1], buckets[day][0]),
        )
        for day in sorted(buckets)
    ]


def statement_preview(text: str, limit: int = 140) -> str:
    """Collapse whitespace and cut to at most ``limit`` characters.

    When the text does not fit, the last character is an ellipsis "…"
    (``text[:limit - 1].rstrip() + "…"``); the result never exceeds ``limit``.
    """
    raw = "" if text is None else str(text)
    collapsed = _WHITESPACE_RE.sub(" ", raw).strip()
    try:
        max_length = int(limit)
    except (TypeError, ValueError, OverflowError):
        max_length = 140
    if max_length <= 0:
        return ""
    if len(collapsed) <= max_length:
        return collapsed
    if max_length == 1:
        return "…"
    return collapsed[: max_length - 1].rstrip() + "…"


# ---------------------------------------------------------------------------
# Readiness
# ---------------------------------------------------------------------------


def _count(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _insufficient_basis(attempts: int, topics: int, diagnostic_completed: bool) -> str:
    need_attempts = max(0, MIN_ATTEMPTS - attempts)
    need_topics = max(0, MIN_TOPICS - topics)
    pieces: list[str] = []
    if need_attempts > 0:
        pieces.append(
            f"{need_attempts} {_plural_ru(need_attempts, 'попытка', 'попытки', 'попыток')}"
        )
    if need_topics > 0:
        pieces.append(f"{need_topics} {_plural_ru(need_topics, 'тема', 'темы', 'тем')}")

    if pieces:
        clause = "Нужно ещё " + " и ".join(pieces)
        if not diagnostic_completed:
            clause += ", а также пройти диагностику"
    else:
        clause = "Нужно пройти диагностику"
    return f"Пока недостаточно данных для оценки готовности. {clause}."


def compute_readiness(
    *,
    attempts_count: int,
    correct_attempts: int,
    topics_covered: int,
    diagnostic_completed: bool,
    diagnostic_percent: float | None = None,
    topic_masteries: Sequence[float] = (),
) -> ReadinessResult:
    """Compute the gated exam-readiness indicator.

    Available only when there are at least 10 attempts, at least 3 topics and
    the diagnostic is completed.  Otherwise ``insufficient_data`` with
    ``percent=None`` / ``level=None`` and a human-readable ``basis`` that says
    what is still missing.

    Available formula:
    ``percent = round(100 * (0.45 * mean(topic_masteries) + 0.35 * accuracy + 0.20 * diagnostic_percent / 100))``
    clamped to 0..100.  Levels: low < 45, medium < 75, high otherwise.
    Confidence: high when attempts >= 24 and topics >= 5; medium when
    attempts >= 12; low otherwise.
    """
    attempts = _count(attempts_count)
    topics = _count(topics_covered)
    correct = _count(correct_attempts)
    diagnostic_done = bool(diagnostic_completed)

    if not (attempts >= MIN_ATTEMPTS and topics >= MIN_TOPICS and diagnostic_done):
        return ReadinessResult(
            status="insufficient_data",
            percent=None,
            level=None,
            confidence="low",
            data_points=attempts,
            min_data_points=MIN_ATTEMPTS,
            topics_covered=topics,
            min_topics=MIN_TOPICS,
            diagnostic_completed=diagnostic_done,
            basis=_insufficient_basis(attempts, topics, diagnostic_done),
        )

    masteries: list[float] = []
    if topic_masteries is not None:
        for value in topic_masteries:
            masteries.append(min(1.0, max(0.0, _to_float(value, 0.0))))
    average_mastery = (sum(masteries) / len(masteries)) if masteries else 0.0

    accuracy = min(1.0, max(0.0, correct / attempts)) if attempts > 0 else 0.0
    diagnostic_value = (
        _to_float(diagnostic_percent, 0.0) if diagnostic_percent is not None else 0.0
    )
    diagnostic_for_formula = min(1.0, max(0.0, diagnostic_value / 100.0))

    percent = round(
        100.0
        * (
            0.45 * average_mastery
            + 0.35 * accuracy
            + 0.20 * diagnostic_for_formula
        )
    )
    percent = int(min(100, max(0, percent)))

    if percent >= 75:
        level = "high"
    elif percent >= 45:
        level = "medium"
    else:
        level = "low"

    if attempts >= 24 and topics >= 5:
        confidence = "high"
    elif attempts >= 12:
        confidence = "medium"
    else:
        confidence = "low"

    diagnostic_for_basis = min(100.0, max(0.0, diagnostic_value))
    basis = (
        f"{attempts} попыток по {topics} темам; {correct} верных; "
        f"диагностика: {_format_number(diagnostic_for_basis)}%. "
        "Это ориентир по текущим результатам, а не гарантия балла на экзамене."
    )

    return ReadinessResult(
        status="available",
        percent=percent,
        level=level,
        confidence=confidence,
        data_points=attempts,
        min_data_points=MIN_ATTEMPTS,
        topics_covered=topics,
        min_topics=MIN_TOPICS,
        diagnostic_completed=diagnostic_done,
        basis=basis,
    )
