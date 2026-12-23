"""Unit tests for app.services.domain.diagnostics (adaptive selection, ability)."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
import math

import pytest

from app.services.domain.diagnostics import (
    TaskCandidate,
    confidence_level,
    diagnostic_readiness,
    initial_ability,
    normalized_ability,
    select_next_task,
    update_ability,
)


def _candidate(task_id: str, topic_id: int, difficulty: int, exam_number: int = 1) -> TaskCandidate:
    return TaskCandidate(
        task_id=task_id,
        topic_id=topic_id,
        difficulty=difficulty,
        exam_number=exam_number,
    )


# ---------------------------------------------------------------------------
# ability
# ---------------------------------------------------------------------------


def test_update_ability_correct_easy_mid_and_hard_tasks():
    # target difficulty b = (difficulty - 3) * 0.8, p = sigmoid(theta - b)
    assert update_ability(0.0, is_correct=True, score=1.0, difficulty=1) == 0.1512
    assert update_ability(0.0, is_correct=True, score=1.0, difficulty=3) == 0.45
    assert update_ability(0.0, is_correct=True, score=1.0, difficulty=5) == 0.7488
    assert update_ability(0.0, is_correct=False, score=0.0, difficulty=3) == -0.45
    assert update_ability(0.0, is_correct=False, score=0.0, difficulty=1) == -0.7488


def test_update_ability_uses_score_and_clamps_score_and_difficulty():
    # wrong is_correct but score=0.5 on a middle task -> no change
    assert update_ability(0.0, is_correct=False, score=0.5, difficulty=3) == 0.0
    # score drives the formula, not is_correct
    assert update_ability(0.0, is_correct=True, score=0.0, difficulty=3) == -0.45
    assert update_ability(0.0, is_correct=False, score=1.0, difficulty=3) == 0.45
    # score is clamped to 0..1, difficulty to 1..5
    assert update_ability(0.0, is_correct=True, score=5.0, difficulty=3) == update_ability(
        0.0, is_correct=True, score=1.0, difficulty=3
    )
    assert update_ability(0.0, is_correct=False, score=-3.0, difficulty=3) == update_ability(
        0.0, is_correct=False, score=0.0, difficulty=3
    )
    assert update_ability(0.0, is_correct=True, score=1.0, difficulty=0) == update_ability(
        0.0, is_correct=True, score=1.0, difficulty=1
    )
    assert update_ability(0.0, is_correct=True, score=1.0, difficulty=99) == update_ability(
        0.0, is_correct=True, score=1.0, difficulty=5
    )
    # ability estimate itself is clamped to [-2.5, 2.5]
    assert update_ability(2.5, is_correct=True, score=1.0, difficulty=5) == 2.5
    assert update_ability(-2.5, is_correct=False, score=0.0, difficulty=1) == -2.5
    assert update_ability(3.0, is_correct=True, score=1.0, difficulty=1) == 2.5
    assert update_ability(-3.0, is_correct=False, score=0.0, difficulty=5) == -2.5


def test_initial_ability_and_normalized_ability():
    assert initial_ability() == 0.0
    assert isinstance(initial_ability(), float)
    assert normalized_ability(0.0) == 0.5
    assert normalized_ability(0.62) == 0.65
    assert normalized_ability(-0.62) == 0.35
    assert normalized_ability(2.5) == 0.92
    assert normalized_ability(-2.5) == 0.08
    assert normalized_ability(100.0) == 1.0
    assert normalized_ability(-100.0) == 0.0
    assert math.isclose(normalized_ability(1.0), 0.73, abs_tol=1e-9)


# ---------------------------------------------------------------------------
# adaptive selection
# ---------------------------------------------------------------------------


def test_select_next_task_covers_least_asked_topic_first():
    candidates = [
        _candidate("t1-a", 1, 3, 1),
        _candidate("t1-b", 1, 3, 2),
        _candidate("t2-a", 2, 3, 1),
        _candidate("t2-b", 2, 3, 2),
        _candidate("t3-a", 3, 3, 1),
        _candidate("t3-b", 3, 3, 2),
    ]
    chosen = select_next_task(candidates, ["t1-a", "t1-b", "t2-a"], 0.0)
    assert chosen is not None
    assert chosen.topic_id == 3
    # topics 1 and 3 are both unasked -> lower topic_id wins the tie
    assert select_next_task(candidates, ["t2-a", "t2-b"], 0.0).topic_id == 1
    # topic 1 fully asked (excluded), topic 2 has one asked, topic 3 none
    chosen = select_next_task(candidates, ["t1-a", "t1-b", "t2-a"], -2.0)
    assert chosen.topic_id == 3


def test_select_next_task_skips_asked_and_exhausted_topics():
    candidates = [
        _candidate("a", 1, 1, 1),
        _candidate("b", 1, 3, 2),
        _candidate("c", 1, 5, 3),
        _candidate("d", 2, 3, 1),
    ]
    chosen = select_next_task(candidates, ["a", "b"], 0.0)
    assert chosen.task_id == "d"
    chosen = select_next_task(candidates, ["a", "b", "d"], 0.0)
    assert chosen.task_id == "c"  # topic 2 exhausted, only topic 1 remains

    # exhaustion / empty input -> None
    small = [_candidate("a", 1, 1), _candidate("b", 2, 2)]
    assert select_next_task(small, ["a", "b"], 0.0) is None
    assert select_next_task(small, ["a", "b", "unknown-id"], 0.0) is None
    assert select_next_task([], [], 0.0) is None
    assert select_next_task([], ["a"], 1.0) is None

    # unknown asked ids must not crash or change topic counts; duplicates count once
    pool = [
        _candidate("a", 1, 3),
        _candidate("b", 1, 3),
        _candidate("c", 2, 3),
        _candidate("d", 2, 3),
    ]
    assert select_next_task(pool, ["ghost-1", "ghost-2"], 0.0).topic_id == 1
    assert select_next_task(pool, ["ghost-1", "ghost-2"], 0.0).task_id == "a"
    chosen = select_next_task(pool, ["a", "a", "a"], 0.0)
    assert chosen.topic_id == 2


def test_select_next_task_targets_difficulty_closest_to_theta():
    candidates = [_candidate(f"t-{d}", 1, d, d) for d in (1, 2, 3, 4, 5)]
    assert select_next_task(candidates, [], 0.0).difficulty == 3
    # 3 + 1.2 / 0.8 = 4.5 -> Python round(4.5) == 4
    assert select_next_task(candidates, [], 1.2).difficulty == 4
    # 3 - 1.2 / 0.8 = 1.5 -> round(1.5) == 2
    assert select_next_task(candidates, [], -1.2).difficulty == 2
    # target is clamped to 1..5
    assert select_next_task(candidates, [], -10.0).difficulty == 1
    assert select_next_task(candidates, [], 10.0).difficulty == 5
    # an already asked nearest task is skipped in favour of the next closest
    assert select_next_task(candidates, ["t-3"], 0.0).difficulty == 2
    assert select_next_task(candidates, ["t-3", "t-2"], 0.0).difficulty == 4


def test_select_next_task_tie_breaks_by_difficulty_exam_number_task_id():
    candidates = [
        _candidate("b", 1, 2, 2),
        _candidate("a", 1, 2, 2),
        _candidate("c", 1, 2, 1),
        _candidate("z", 1, 4, 1),
    ]
    # target 3: difficulty 2 and 4 are equally close; lower difficulty wins.
    chosen = select_next_task(candidates, [], 0.0)
    assert chosen.task_id == "c"  # exam_number 1 beats exam_number 2
    same_exam = [_candidate("b", 1, 2, 1), _candidate("a", 1, 2, 1), _candidate("z", 1, 4, 1)]
    assert select_next_task(same_exam, [], 0.0).task_id == "a"  # task_id tie-break


# ---------------------------------------------------------------------------
# diagnostic readiness / confidence
# ---------------------------------------------------------------------------


def test_diagnostic_readiness_formula_and_levels():
    # normalized_ability(0.62) == 0.65; 0.75*0.65 + 0.25*0.6 = 0.6375 -> 64
    assert diagnostic_readiness(6, 10, 0.62) == (64, "medium")
    assert diagnostic_readiness(10, 10, 2.5) == (94, "high")
    assert diagnostic_readiness(0, 10, -2.5) == (6, "low")
    assert diagnostic_readiness(0, 0, 0.0) == (38, "low")  # 0.75 * 0.5 = 0.375
    assert diagnostic_readiness(2, 4, 0.0) == (50, "medium")


def test_diagnostic_readiness_level_boundaries():
    # ability 0.0 -> 0.5: 37.5 + 25*ratio
    assert diagnostic_readiness(1, 4, 0.0) == (44, "low")  # 43.75 -> 44
    assert diagnostic_readiness(3, 10, 0.0) == (45, "medium")  # exactly 45
    # ability 2.5 -> 0.92: 69 + 25*ratio
    assert diagnostic_readiness(1, 5, 2.5) == (74, "medium")  # 74.0
    assert diagnostic_readiness(1, 4, 2.5) == (75, "high")  # 75.25 -> 75


def test_diagnostic_readiness_clamps_counts_and_extreme_ability():
    assert diagnostic_readiness(20, 10, 100.0) == (100, "high")
    assert diagnostic_readiness(-5, 0, -100.0) == (0, "low")
    assert diagnostic_readiness(0, 0, 100.0) == (75, "high")  # 0.75 * 1.0 = 75


def test_confidence_level_thresholds():
    for n in (0, 1, 4):
        assert confidence_level(n) == "low"
    for n in (5, 6, 7):
        assert confidence_level(n) == "medium"
    for n in (8, 10, 50):
        assert confidence_level(n) == "high"


def test_task_candidate_is_frozen():
    candidate = _candidate("a", 1, 3, 2)
    with pytest.raises(FrozenInstanceError):
        candidate.difficulty = 4  # type: ignore[misc]
