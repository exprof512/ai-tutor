"""Adaptive diagnostic algorithms (simplified Rasch model).

Pure functions: no ORM, no database, no network.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import exp, isfinite
from typing import Any, Sequence

__all__ = [
    "TaskCandidate",
    "initial_ability",
    "update_ability",
    "normalized_ability",
    "select_next_task",
    "diagnostic_readiness",
    "confidence_level",
]

_ABILITY_MIN = -2.5
_ABILITY_MAX = 2.5
_DIFFICULTY_MIN = 1.0
_DIFFICULTY_MAX = 5.0


@dataclass(frozen=True)
class TaskCandidate:
    """A task that may be selected for the next diagnostic question."""

    task_id: str
    topic_id: int
    difficulty: int
    exam_number: int


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not isfinite(result):
        return default
    return result


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _sigmoid(x: float) -> float:
    """Numerically stable logistic function."""
    if x >= 0:
        return 1.0 / (1.0 + exp(-x))
    z = exp(x)
    return z / (1.0 + z)


def initial_ability() -> float:
    """Starting ability estimate before any diagnostic answer."""
    return 0.0


def update_ability(theta: float, *, is_correct: bool, score: float, difficulty: int) -> float:
    """Update the ability estimate after one answer.

    Rasch-style update: ``theta += 0.9 * (score - sigmoid(theta - b))`` with
    ``b = (difficulty - 3) * 0.8``; clamped to [-2.5, 2.5], rounded to 4 digits.
    """
    current = _to_float(theta, 0.0)
    fallback = 1.0 if is_correct else 0.0
    raw_score = _to_float(score, fallback)
    score_value = _clamp(raw_score, 0.0, 1.0)
    difficulty_value = _clamp(_to_float(difficulty, 3.0), _DIFFICULTY_MIN, _DIFFICULTY_MAX)
    b = (difficulty_value - 3.0) * 0.8
    probability = _sigmoid(current - b)
    updated = _clamp(current + 0.9 * (score_value - probability), _ABILITY_MIN, _ABILITY_MAX)
    rounded = round(updated, 4)
    return 0.0 if rounded == 0 else rounded


def normalized_ability(theta: float) -> float:
    """Map the ability estimate to 0..1 (logistic), rounded to 2 digits."""
    return round(_sigmoid(_to_float(theta, 0.0)), 2)


def _candidate_task_id(candidate: TaskCandidate) -> str:
    return str(candidate.task_id)


def select_next_task(
    candidates: Sequence[TaskCandidate],
    asked_task_ids: Sequence[str],
    theta: float,
) -> TaskCandidate | None:
    """Pick the next diagnostic task.

    A topic with fewer *asked* tasks (among the candidate pool) is covered
    first; ties go to the lower topic_id.  Inside the chosen topic the
    unasked task whose difficulty is closest to the target
    ``clamp(round(3 + theta / 0.8), 1, 5)`` wins; remaining ties are broken by
    (difficulty, exam_number, task_id) ascending.

    Asked ids that are not present in ``candidates`` are simply ignored.
    """
    candidate_list = list(candidates) if candidates is not None else []
    if not candidate_list:
        return None

    asked = {str(task_id) for task_id in (asked_task_ids or ())}

    asked_count: dict[int, int] = {}
    unasked_by_topic: dict[int, list[TaskCandidate]] = {}
    for candidate in candidate_list:
        topic_id = candidate.topic_id
        asked_count.setdefault(topic_id, 0)
        if _candidate_task_id(candidate) in asked:
            asked_count[topic_id] += 1
        else:
            unasked_by_topic.setdefault(topic_id, []).append(candidate)

    if not unasked_by_topic:
        return None

    best_topic = min(
        unasked_by_topic,
        key=lambda topic_id: (asked_count.get(topic_id, 0), topic_id),
    )

    target = round(3.0 + _to_float(theta, 0.0) / 0.8)
    target = int(_clamp(target, 1.0, 5.0))

    return min(
        unasked_by_topic[best_topic],
        key=lambda candidate: (
            abs(_to_float(candidate.difficulty, 3.0) - target),
            _to_float(candidate.difficulty, 3.0),
            _to_float(candidate.exam_number, 0.0),
            _candidate_task_id(candidate),
        ),
    )


def diagnostic_readiness(
    correct_count: int,
    answered_count: int,
    ability_estimate: float,
) -> tuple[int, str]:
    """Return (readiness percent 0..100, readiness level) after diagnostics.

    ``percent = round(100 * (0.75 * normalized_ability + 0.25 * correct_ratio))``
    where ``correct_ratio = correct / answered`` (0 when nothing answered).
    Levels: low < 45, medium < 75, high otherwise.
    """
    answered = _to_float(answered_count, 0.0)
    correct = _to_float(correct_count, 0.0)
    if answered > 0:
        correct_ratio = _clamp(correct / answered, 0.0, 1.0)
    else:
        correct_ratio = 0.0

    ability = normalized_ability(ability_estimate)
    percent = round(100.0 * (0.75 * ability + 0.25 * correct_ratio))
    percent = int(_clamp(float(percent), 0.0, 100.0))

    if percent < 45:
        level = "low"
    elif percent < 75:
        level = "medium"
    else:
        level = "high"
    return percent, level


def confidence_level(n: int) -> str:
    """Confidence in the diagnostic estimate based on the number of answers."""
    count = _to_float(n, 0.0)
    if count < 5:
        return "low"
    if count < 8:
        return "medium"
    return "high"
