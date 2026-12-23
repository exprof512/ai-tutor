"""Unit tests for app.services.domain.answers (pure functions, no DB/network)."""
from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from app.services.domain.answers import (
    CheckResult,
    display_answer,
    evaluate_answer,
    normalize_answer,
)


# ---------------------------------------------------------------------------
# decimal: normalization
# ---------------------------------------------------------------------------


def test_decimal_normalization_comma_spaces_minus_and_canonical_form():
    assert normalize_answer("16,12", answer_format="decimal") == "16.12"
    assert normalize_answer(" 16.120 ", answer_format="decimal") == "16.12"
    assert normalize_answer("+3.50", answer_format="decimal") == "3.5"
    assert normalize_answer("3", answer_format="decimal") == "3"
    assert normalize_answer("1 234,5", answer_format="decimal") == "1234.5"
    assert normalize_answer("1\u00a0234,5", answer_format="decimal") == "1234.5"
    assert normalize_answer("1\u202f234,5", answer_format="decimal") == "1234.5"
    assert normalize_answer("\u22120,5", answer_format="decimal") == "-0.5"
    assert normalize_answer("\u20131.5", answer_format="decimal") == "-1.5"
    assert normalize_answer("\u20142", answer_format="decimal") == "-2"
    assert normalize_answer("-0.0", answer_format="decimal") == "0"


def test_decimal_fractions_are_converted_to_decimals():
    assert normalize_answer("-1/2", answer_format="decimal") == "-0.5"
    assert normalize_answer("3/4", answer_format="decimal") == "0.75"
    assert normalize_answer(" 2 / 4 ", answer_format="decimal") == "0.5"
    assert normalize_answer("1/-2", answer_format="decimal") == "-0.5"
    thirds = normalize_answer("1/3", answer_format="decimal")
    assert thirds.startswith("0.3333333333")
    assert "e" not in thirds.lower()


def test_decimal_empty_garbage_invalid_fractions_and_non_finite():
    assert normalize_answer("", answer_format="decimal") == ""
    assert normalize_answer("   \u00a0 ", answer_format="decimal") == ""
    assert normalize_answer("abc", answer_format="decimal") == "abc"
    assert normalize_answer("1/0", answer_format="decimal") == "1/0"
    assert normalize_answer("1/2/3", answer_format="decimal") == "1/2/3"
    assert normalize_answer("NaN", answer_format="decimal") == "NaN"
    assert normalize_answer("Infinity", answer_format="decimal") == "Infinity"
    assert normalize_answer("\u2212", answer_format="decimal") == "-"


def test_decimal_garbage_is_wrong_without_exception():
    for bad in ("NaN", "Infinity", "abc", "1/0", "1.2.3"):
        result = evaluate_answer(bad, answer_format="decimal", correct_answer="16.12")
        assert isinstance(result, CheckResult)
        assert result.is_correct is False, bad
        assert result.score == 0.0, bad
        assert result.error_type == "unknown", bad
        assert result.normalized_answer != "", bad
        assert result.feedback == "Неверно. Правильный ответ: 16,12.", bad


# ---------------------------------------------------------------------------
# decimal: evaluation / tolerance
# ---------------------------------------------------------------------------


def test_decimal_correct_feedback_and_fields():
    result = evaluate_answer("16,12", answer_format="decimal", correct_answer="16.12")
    assert result.is_correct is True
    assert result.score == 1.0
    assert result.normalized_answer == "16.12"
    assert result.correct_answer == "16.12"
    assert result.error_type is None
    assert result.feedback == "Верно! Ответ 16,12."


def test_decimal_default_tolerance_boundaries():
    assert evaluate_answer("16.13", answer_format="decimal", correct_answer="16.12").is_correct is True
    assert evaluate_answer("16.14", answer_format="decimal", correct_answer="16.12").is_correct is False
    assert evaluate_answer("16.130", answer_format="decimal", correct_answer="16.12").is_correct is True


def test_decimal_custom_zero_and_negative_tolerance():
    assert evaluate_answer("16.16", answer_format="decimal", correct_answer="16.12", tolerance=0.05).is_correct is True
    assert evaluate_answer("16.18", answer_format="decimal", correct_answer="16.12", tolerance=0.05).is_correct is False
    assert evaluate_answer("16.1200000001", answer_format="decimal", correct_answer="16.12", tolerance=0).is_correct is True
    assert evaluate_answer("16.1201", answer_format="decimal", correct_answer="16.12", tolerance=0).is_correct is False
    assert evaluate_answer("16.13", answer_format="decimal", correct_answer="16.12", tolerance=-1).is_correct is False
    assert evaluate_answer("16.12", answer_format="decimal", correct_answer="16.12", tolerance=-1).is_correct is True


def test_decimal_wrong_answer_fields():
    result = evaluate_answer("15", answer_format="decimal", correct_answer="16.12")
    assert result.is_correct is False
    assert result.score == 0.0
    assert result.normalized_answer == "15"
    assert result.error_type == "unknown"
    assert result.feedback == "Неверно. Правильный ответ: 16,12."


def test_decimal_unit_is_stripped_when_matching():
    assert evaluate_answer("16,12 %", answer_format="decimal", correct_answer="16.12", unit="%").is_correct is True
    assert evaluate_answer("16,12%", answer_format="decimal", correct_answer="16.12", unit="%").is_correct is True
    assert evaluate_answer("5 см", answer_format="decimal", correct_answer="5", unit="см").is_correct is True
    assert evaluate_answer("5см", answer_format="decimal", correct_answer="5", unit="см").is_correct is True
    assert evaluate_answer("5 СМ", answer_format="decimal", correct_answer="5", unit="см").is_correct is True
    assert evaluate_answer("5 см.", answer_format="decimal", correct_answer="5", unit="см").is_correct is True
    assert evaluate_answer("60 км/ч", answer_format="decimal", correct_answer="60", unit="км/ч").is_correct is True
    # mismatching unit is kept (and makes the answer wrong)
    wrong = evaluate_answer("5 кг", answer_format="decimal", correct_answer="5", unit="см")
    assert wrong.is_correct is False
    assert wrong.normalized_answer == "5кг"
    # unit "м" must not eat the "м" inside "км"
    result = evaluate_answer("5 км", answer_format="decimal", correct_answer="5", unit="м")
    assert result.is_correct is False
    assert result.normalized_answer == "5км"


# ---------------------------------------------------------------------------
# empty answers
# ---------------------------------------------------------------------------


def test_empty_answer_is_incomplete_and_never_correct():
    result = evaluate_answer("", answer_format="decimal", correct_answer="16.12")
    assert result.is_correct is False
    assert result.score == 0.0
    assert result.normalized_answer == ""
    assert result.error_type == "incomplete"
    assert result.feedback == "Неверно. Правильный ответ: 16,12."
    assert evaluate_answer("   ", answer_format="integer", correct_answer="3").error_type == "incomplete"
    assert evaluate_answer("см", answer_format="decimal", correct_answer="5", unit="см").error_type == "incomplete"
    assert evaluate_answer("", answer_format="choice", correct_answer="1").error_type == "incomplete"
    assert evaluate_answer(None, answer_format="text", correct_answer="да").error_type == "incomplete"


# ---------------------------------------------------------------------------
# integer
# ---------------------------------------------------------------------------


def test_integer_normalization_and_evaluation():
    assert normalize_answer(" 3,0 ", answer_format="integer") == "3"
    assert normalize_answer("\u22124", answer_format="integer") == "-4"
    assert normalize_answer("+5", answer_format="integer") == "5"
    assert normalize_answer(" 1 000 ", answer_format="integer") == "1000"
    assert normalize_answer("3.5", answer_format="integer") == "3.5"
    assert normalize_answer("abc", answer_format="integer") == "abc"

    ok = evaluate_answer("3,0", answer_format="integer", correct_answer="3")
    assert ok.is_correct is True
    assert ok.normalized_answer == "3"
    assert ok.score == 1.0
    assert ok.error_type is None
    assert ok.feedback == "Верно! Ответ 3."
    assert evaluate_answer("\u22124", answer_format="integer", correct_answer="-4").is_correct is True
    wrong = evaluate_answer("3.5", answer_format="integer", correct_answer="3")
    assert wrong.is_correct is False
    assert wrong.error_type == "unknown"
    assert wrong.feedback == "Неверно. Правильный ответ: 3."


def test_integer_tolerance_is_ignored_and_incomplete_is_reported():
    result = evaluate_answer("4", answer_format="integer", correct_answer="3", tolerance=10)
    assert result.is_correct is False
    assert result.error_type == "unknown"
    assert evaluate_answer("", answer_format="integer", correct_answer="3").error_type == "incomplete"


# ---------------------------------------------------------------------------
# text
# ---------------------------------------------------------------------------


def test_text_normalization_rules():
    assert normalize_answer("  Ёжик   в  тумане ", answer_format="text") == "ежиквтумане"
    assert normalize_answer("«Ответ».", answer_format="text") == "ответ"
    assert normalize_answer('"Ответ."', answer_format="text") == "ответ"
    assert normalize_answer("“Ответ”", answer_format="text") == "ответ"
    assert normalize_answer("A\u00a0B", answer_format="text") == "ab"
    assert normalize_answer("Москва — столица", answer_format="text") == "москва-столица"
    assert normalize_answer("  ...  ", answer_format="text") == ""


def test_text_evaluation_feedback_error_types_and_units():
    ok = evaluate_answer("  ЁЖИК ", answer_format="text", correct_answer="ёжик")
    assert ok.is_correct is True
    assert ok.score == 1.0
    assert ok.normalized_answer == "ежик"
    assert ok.error_type is None
    assert ok.feedback == "Верно!"
    wrong = evaluate_answer("заяц", answer_format="text", correct_answer="ёжик")
    assert wrong.is_correct is False
    assert wrong.error_type == "unknown"
    assert wrong.feedback == "Неверно. Правильный ответ: ёжик."
    empty = evaluate_answer(" ... ", answer_format="text", correct_answer="ёжик")
    assert empty.is_correct is False
    assert empty.error_type == "incomplete"
    assert empty.normalized_answer == ""

    assert evaluate_answer("5 км", answer_format="text", correct_answer="5", unit="км").is_correct is True
    assert evaluate_answer("5км", answer_format="text", correct_answer="5", unit="км").is_correct is True
    assert evaluate_answer("5 КМ", answer_format="text", correct_answer="5", unit="км").is_correct is True
    wrong_unit = evaluate_answer("5 кг", answer_format="text", correct_answer="5", unit="км")
    assert wrong_unit.is_correct is False
    assert wrong_unit.normalized_answer == "5кг"


# ---------------------------------------------------------------------------
# choice
# ---------------------------------------------------------------------------


def test_choice_normalization_and_evaluation():
    assert normalize_answer(" 1 ", answer_format="choice") == "1"
    assert normalize_answer("(1)", answer_format="choice") == "1"
    assert normalize_answer("[ 2 ]", answer_format="choice") == "2"
    assert normalize_answer("{A}", answer_format="choice") == "a"
    assert normalize_answer("  A  ", answer_format="choice") == "a"
    assert normalize_answer("   ", answer_format="choice") == ""

    ok = evaluate_answer("(1)", answer_format="choice", correct_answer="1")
    assert ok.is_correct is True
    assert ok.score == 1.0
    assert ok.normalized_answer == "1"
    assert ok.feedback == "Верно!"
    assert ok.error_type is None

    wrong = evaluate_answer("2", answer_format="choice", correct_answer="1")
    assert wrong.is_correct is False
    assert wrong.error_type == "unknown"
    assert wrong.feedback == "Неверно. Правильный ответ: 1."
    assert evaluate_answer("a", answer_format="choice", correct_answer="A").is_correct is True


# ---------------------------------------------------------------------------
# display / format handling / safety
# ---------------------------------------------------------------------------


def test_display_answer_formats():
    assert display_answer("16.12", "decimal") == "16,12"
    assert display_answer("-0.5", "decimal") == "-0,5"
    assert display_answer("3", "integer") == "3"
    assert display_answer("Ёжик", "text") == "Ёжик"
    assert display_answer("1", "choice") == "1"
    # format names are case-insensitive and surrounding spaces are tolerated
    assert normalize_answer("1,5", answer_format=" DECIMAL ") == "1.5"
    assert evaluate_answer("1", answer_format="Choice", correct_answer="1").is_correct is True
    # fractions are compared numerically
    assert evaluate_answer("3/4", answer_format="decimal", correct_answer="0.75").is_correct is True
    assert evaluate_answer("-1/2", answer_format="decimal", correct_answer="-0.5").is_correct is True
    assert evaluate_answer("1/0", answer_format="decimal", correct_answer="0").is_correct is False


def test_unknown_answer_format_raises_value_error():
    for bad_format in ("", "number", "float", None, "DECIMAL!"):
        with pytest.raises(ValueError):
            normalize_answer("1", answer_format=bad_format)
        with pytest.raises(ValueError):
            evaluate_answer("1", answer_format=bad_format, correct_answer="1")
        with pytest.raises(ValueError):
            display_answer("1", bad_format)


def test_check_result_is_frozen_scores_are_binary_and_huge_exponent_is_safe():
    result = evaluate_answer("3", answer_format="integer", correct_answer="3")
    assert result.score == 1.0
    with pytest.raises(FrozenInstanceError):
        result.is_correct = False  # type: ignore[misc]
    wrong = evaluate_answer("4", answer_format="integer", correct_answer="3")
    assert wrong.score == 0.0
    huge = evaluate_answer("1e999999999", answer_format="decimal", correct_answer="1")
    assert huge.is_correct is False
    assert huge.error_type == "unknown"
    assert len(huge.normalized_answer) <= 1000
