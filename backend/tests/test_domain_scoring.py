"""Unit tests for app.services.domain.scoring (mastery, dynamics, readiness)."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta

import pytest

from app.services.domain.scoring import (
    DISCLAIMER,
    MIN_ATTEMPTS,
    MIN_TOPICS,
    DynamicsPoint,
    MasteryEvidence,
    MasterySnapshot,
    ReadinessResult,
    accuracy_percent,
    build_dynamics,
    compute_mastery,
    compute_readiness,
    compute_streak,
    statement_preview,
    status_for_mastery,
)


def _dt(day: int, hour: int = 10) -> datetime:
    return datetime(2026, 1, day, hour)


# ---------------------------------------------------------------------------
# mastery
# ---------------------------------------------------------------------------


def test_compute_mastery_empty_evidence():
    result = compute_mastery([])
    assert result == MasterySnapshot(
        attempts=0,
        correct=0,
        mastery=0.0,
        confidence=0.0,
        status="not_assessed",
        last_attempt_at=None,
    )


def test_compute_mastery_single_correct_and_incorrect():
    correct = compute_mastery([MasteryEvidence(1.0, True, _dt(1))])
    assert correct.attempts == 1
    assert correct.correct == 1
    assert correct.mastery == 0.67  # (1 + 1) / (1 + 2)
    assert correct.confidence == 0.39  # 1 - exp(-0.5)
    assert correct.status == "developing"
    assert correct.last_attempt_at == _dt(1)

    incorrect = compute_mastery([MasteryEvidence(0.0, False, _dt(1))])
    assert incorrect.attempts == 1
    assert incorrect.correct == 0
    assert incorrect.mastery == 0.33  # (0 + 1) / (1 + 2)
    assert incorrect.status == "weak"


def test_compute_mastery_decay_and_confidence_growth():
    evidence = [
        MasteryEvidence(1.0, True, _dt(1)),
        MasteryEvidence(1.0, True, _dt(2)),
        MasteryEvidence(1.0, True, _dt(3)),
    ]
    result = compute_mastery(evidence)
    assert result.attempts == 3
    assert result.correct == 3
    # total = 2.5725, weighted = 2.5725 -> (2.5725 + 1) / (2.5725 + 2) = 0.7813
    assert result.mastery == 0.78
    assert result.confidence == 0.78  # 1 - exp(-1.5)
    assert result.status == "strong"
    assert result.last_attempt_at == _dt(3)


def test_compute_mastery_weights_recent_evidence_more_and_sorts_ascending():
    old_wrong = MasteryEvidence(0.0, False, _dt(1))
    new_right = MasteryEvidence(1.0, True, _dt(2))
    old_right = MasteryEvidence(1.0, True, _dt(1))
    new_wrong = MasteryEvidence(0.0, False, _dt(2))

    # old wrong -> new right: total 1.85, weighted 1.0 -> 2 / 3.85 = 0.5195 -> 0.52
    assert compute_mastery([old_wrong, new_right]).mastery == 0.52
    # old right -> new wrong: total 1.85, weighted 0.85 -> 1.85 / 3.85 = 0.4805 -> 0.48
    assert compute_mastery([old_right, new_wrong]).mastery == 0.48
    # input order is irrelevant: sorting is by created_at ascending
    assert compute_mastery([new_right, old_wrong]).mastery == 0.52
    assert compute_mastery([new_wrong, old_right]).mastery == 0.48
    assert compute_mastery([new_right, old_wrong]).last_attempt_at == _dt(2)
    # equal timestamps keep the input order (stable sort)
    same = _dt(1)
    assert compute_mastery(
        [MasteryEvidence(0.0, False, same), MasteryEvidence(1.0, True, same)]
    ).mastery == 0.52
    assert compute_mastery(
        [MasteryEvidence(1.0, True, same), MasteryEvidence(0.0, False, same)]
    ).mastery == 0.48


def test_compute_mastery_uses_score_and_clamps_it_to_unit_interval():
    result = compute_mastery([MasteryEvidence(0.5, False, _dt(1))])
    assert result.mastery == 0.5  # (0.5 + 1) / 3
    assert result.correct == 0  # correct counts is_correct, formula uses score
    assert result.status == "developing"
    clamped = compute_mastery([MasteryEvidence(5.0, True, _dt(1))])
    assert clamped.mastery == 0.67  # score clamped to 1.0
    clamped_low = compute_mastery([MasteryEvidence(-3.0, True, _dt(1))])
    assert clamped_low.mastery == 0.33  # score clamped to 0.0


def test_status_for_mastery_thresholds_and_accuracy_percent():
    cases = [
        (1.0, "strong"),
        (0.75, "strong"),
        (0.7499, "developing"),
        (0.45, "developing"),
        (0.4499, "weak"),
        (0.0, "weak"),
        (-1.0, "weak"),
    ]
    for mastery, expected in cases:
        assert status_for_mastery(mastery) == expected, mastery
    assert accuracy_percent(2, 3) == 66.7
    assert accuracy_percent(5, 5) == 100.0
    assert accuracy_percent(0, 5) == 0.0
    assert accuracy_percent(0, 0) == 0.0
    assert accuracy_percent(3, 0) == 0.0
    assert accuracy_percent(1, 6) == 16.7


def test_compute_streak_today_yesterday_and_gaps():
    today = date(2026, 12, 23)
    today_1 = today - timedelta(days=1)
    today_2 = today - timedelta(days=2)
    today_3 = today - timedelta(days=3)

    assert compute_streak([today, today_1, today_2], today) == 3
    assert compute_streak([today_1, today_2, today_3], today) == 3  # can end yesterday
    assert compute_streak([today], today) == 1
    assert compute_streak([today_1], today) == 1
    assert compute_streak([today, today_1, today_3], today) == 2  # gap stops the streak
    assert compute_streak([today_2], today) == 0  # neither today nor yesterday
    assert compute_streak([], today) == 0
    assert compute_streak([today + timedelta(days=2)], today) == 0  # future dates ignored
    # duplicates are collapsed and datetimes are normalized to dates
    dates = [
        datetime(2026, 12, 23, 9, 0),
        datetime(2026, 12, 23, 23, 59),
        datetime(2026, 12, 22, 8, 0),
        date(2026, 12, 22),
        datetime(2026, 12, 24, 0, 1),  # future
    ]
    assert compute_streak(dates, today) == 2


# ---------------------------------------------------------------------------
# dynamics / preview
# ---------------------------------------------------------------------------


def test_build_dynamics_groups_sorts_and_filters_period():
    today = date(2026, 12, 23)
    attempts = [
        (today, True),
        (today, False),
        (today, True),
        (today - timedelta(days=1), False),
        (today - timedelta(days=6), True),  # first day of the 7-day window
        (today - timedelta(days=7), True),  # outside the window
        (today + timedelta(days=1), True),  # future
    ]
    points = build_dynamics(attempts, days=7, today=today)
    assert [p.date for p in points] == [
        today - timedelta(days=6),
        today - timedelta(days=1),
        today,
    ]
    assert points[0] == DynamicsPoint(today - timedelta(days=6), 1, 1, 100.0)
    assert points[1] == DynamicsPoint(today - timedelta(days=1), 1, 0, 0.0)
    assert points[2] == DynamicsPoint(today, 3, 2, 66.7)
    assert all(isinstance(p, DynamicsPoint) for p in points)
    # days <= 0 -> [], days == 1 -> only today, datetimes in tuples are accepted
    short = [
        (datetime(2026, 12, 23, 12, 0), True),
        (datetime(2026, 12, 22, 12, 0), False),
    ]
    assert build_dynamics(short, days=0, today=today) == []
    assert build_dynamics(short, days=-3, today=today) == []
    one_day = build_dynamics(short, days=1, today=today)
    assert [p.date for p in one_day] == [today]
    assert one_day[0].attempts == 1
    assert one_day[0].correct == 1
    assert one_day[0].accuracy_percent == 100.0
    assert build_dynamics([], days=30, today=today) == []


def test_statement_preview_collapses_whitespace_and_respects_limit():
    text = "  Найдите   значение\n выражения\t$5{,}2 \\cdot 3{,}1$.  "
    assert statement_preview(text) == "Найдите значение выражения $5{,}2 \\cdot 3{,}1$."
    assert statement_preview(text, limit=20) == "Найдите значение вы…"
    assert len(statement_preview(text, limit=20)) == 20
    assert statement_preview("abcdefghij", limit=10) == "abcdefghij"  # exact fit, no ellipsis
    assert statement_preview("abcdefghij", limit=11) == "abcdefghij"
    assert statement_preview("abcdefghij", limit=5) == "abcd…"
    assert statement_preview("abc", limit=1) == "…"
    assert statement_preview("abc", limit=0) == ""
    assert statement_preview("", limit=140) == ""
    assert statement_preview(None, limit=140) == ""


# ---------------------------------------------------------------------------
# readiness gating
# ---------------------------------------------------------------------------


def test_readiness_insufficient_when_too_few_attempts():
    result = compute_readiness(
        attempts_count=6,
        correct_attempts=4,
        topics_covered=4,
        diagnostic_completed=True,
        diagnostic_percent=60,
        topic_masteries=[0.5, 0.6, 0.7, 0.8],
    )
    assert isinstance(result, ReadinessResult)
    assert result.status == "insufficient_data"
    assert result.percent is None
    assert result.level is None
    assert result.confidence == "low"
    assert result.data_points == 6
    assert result.min_data_points == 10
    assert result.topics_covered == 4
    assert result.min_topics == 3
    assert result.diagnostic_completed is True
    assert "Нужно ещё 4 попытки" in result.basis
    assert "диагностик" not in result.basis.lower()


def test_readiness_insufficient_topics_diagnostic_and_plural_forms():
    topics_diag = compute_readiness(
        attempts_count=10,
        correct_attempts=4,
        topics_covered=1,
        diagnostic_completed=False,
    )
    assert topics_diag.status == "insufficient_data"
    assert "Нужно ещё 2 темы" in topics_diag.basis
    assert "пройти диагностику" in topics_diag.basis
    assert "попыт" not in topics_diag.basis

    diag_only = compute_readiness(
        attempts_count=12,
        correct_attempts=7,
        topics_covered=4,
        diagnostic_completed=False,
        diagnostic_percent=80,
    )
    assert diag_only.status == "insufficient_data"
    assert diag_only.percent is None
    assert diag_only.basis == (
        "Пока недостаточно данных для оценки готовности. Нужно пройти диагностику."
    )

    one_attempt = compute_readiness(
        attempts_count=9, correct_attempts=4, topics_covered=3, diagnostic_completed=True
    )
    assert "Нужно ещё 1 попытка" in one_attempt.basis
    one_topic = compute_readiness(
        attempts_count=10, correct_attempts=4, topics_covered=2, diagnostic_completed=True
    )
    assert "Нужно ещё 1 тема" in one_topic.basis
    everything = compute_readiness(
        attempts_count=0, correct_attempts=0, topics_covered=0, diagnostic_completed=False
    )
    assert "Нужно ещё 10 попыток и 3 темы" in everything.basis
    assert "пройти диагностику" in everything.basis


def test_readiness_available_formula_basis_and_confidence():
    result = compute_readiness(
        attempts_count=12,
        correct_attempts=7,
        topics_covered=4,
        diagnostic_completed=True,
        diagnostic_percent=60,
        topic_masteries=[0.6, 0.8, 0.5, 0.7],
    )
    # avg mastery 0.65; accuracy 7/12; diagnostic 0.60
    # 0.45*0.65 + 0.35*(7/12) + 0.20*0.60 = 0.61667 -> 62
    assert result.status == "available"
    assert result.percent == 62
    assert result.level == "medium"
    assert result.confidence == "medium"  # attempts >= 12, topics < 5
    assert result.data_points == 12
    assert result.min_data_points == 10
    assert result.topics_covered == 4
    assert result.min_topics == 3
    assert result.diagnostic_completed is True
    assert result.basis == (
        "12 попыток по 4 темам; 7 верных; диагностика: 60%. "
        "Это ориентир по текущим результатам, а не гарантия балла на экзамене."
    )


def test_readiness_high_level_and_high_confidence():
    result = compute_readiness(
        attempts_count=24,
        correct_attempts=24,
        topics_covered=5,
        diagnostic_completed=True,
        diagnostic_percent=100,
        topic_masteries=[1.0] * 5,
    )
    assert result.status == "available"
    assert result.percent == 100
    assert result.level == "high"
    assert result.confidence == "high"  # attempts >= 24 AND topics >= 5
    assert result.basis.startswith("24 попыток по 5 темам; 24 верных; диагностика: 100%.")
    assert result.basis.endswith("Это ориентир по текущим результатам, а не гарантия балла на экзамене.")


def test_readiness_confidence_rules_and_missing_diagnostic_percent():
    # diagnostic_completed=True but diagnostic_percent=None -> treated as 0
    result = compute_readiness(
        attempts_count=10,
        correct_attempts=10,
        topics_covered=3,
        diagnostic_completed=True,
        topic_masteries=[1.0, 1.0, 1.0],
    )
    # 0.45 + 0.35 + 0 = 0.80 -> 80, but attempts 10 -> low confidence
    assert result.status == "available"
    assert result.percent == 80
    assert result.level == "high"
    assert result.confidence == "low"
    assert "диагностика: 0%." in result.basis

    # high confidence needs BOTH attempts >= 24 AND topics >= 5
    medium = compute_readiness(
        attempts_count=24,
        correct_attempts=10,
        topics_covered=4,
        diagnostic_completed=True,
        diagnostic_percent=50,
    )
    assert medium.confidence == "medium"  # not high: only 4 topics
    low = compute_readiness(
        attempts_count=11,
        correct_attempts=10,
        topics_covered=5,
        diagnostic_completed=True,
        diagnostic_percent=50,
    )
    assert low.confidence == "low"  # attempts < 12
    high = compute_readiness(
        attempts_count=24,
        correct_attempts=10,
        topics_covered=5,
        diagnostic_completed=True,
        diagnostic_percent=50,
    )
    assert high.confidence == "high"


def test_readiness_clamps_out_of_range_inputs_and_constants():
    high = compute_readiness(
        attempts_count=10,
        correct_attempts=99,
        topics_covered=3,
        diagnostic_completed=True,
        diagnostic_percent=150,
        topic_masteries=[5.0, 5.0, 5.0],
    )
    assert high.percent == 100
    assert high.level == "high"
    low = compute_readiness(
        attempts_count=10,
        correct_attempts=0,
        topics_covered=3,
        diagnostic_completed=True,
        diagnostic_percent=-20,
        topic_masteries=[-1.0],
    )
    assert low.percent == 0
    assert low.level == "low"

    assert MIN_ATTEMPTS == 10
    assert MIN_TOPICS == 3
    assert DISCLAIMER == "Прогноз готовности не является прогнозом экзаменационного балла."
    with pytest.raises(FrozenInstanceError):
        high.percent = 50  # type: ignore[misc]
