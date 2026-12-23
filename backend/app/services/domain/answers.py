"""Deterministic checking and normalization of student answers.

Pure functions only: no ORM, no network, no I/O.  User input is treated as
untrusted text: malformed answers never raise (only an unknown
``answer_format`` does, because that is a configuration/programming error).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from typing import Any

__all__ = [
    "CheckResult",
    "normalize_answer",
    "evaluate_answer",
    "display_answer",
]

_SUPPORTED_FORMATS = frozenset({"decimal", "integer", "text", "choice"})

# Unicode minus/dash signs that users may type instead of ASCII "-".
_DASH_TRANSLATION = str.maketrans(
    {
        "\u2212": "-",  # minus sign
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
        "\u2012": "-",  # figure dash
        "\u2010": "-",  # hyphen
        "\u2011": "-",  # non-breaking hyphen
        "\ufe63": "-",  # small hyphen-minus
        "\uff0d": "-",  # fullwidth hyphen-minus
    }
)

_WHITESPACE_RE = re.compile(r"\s+", re.UNICODE)

_QUOTE_PAIRS = (
    ('"', '"'),
    ("'", "'"),
    ("«", "»"),
    ("“", "”"),
    ("„", "“"),
    ("‘", "’"),
    ("‚", "‘"),
)

_EPS = Decimal("1e-9")
_DEFAULT_TOLERANCE = Decimal("0.01")
# Нормальные школьные ответы никогда не имеют такого порядка.  Ограничение
# защищает от `format(Decimal('1e999999999'), 'f')`, который съел бы память.
_MAX_ADJUSTED_EXPONENT = 1000


@dataclass(frozen=True)
class CheckResult:
    """Result of checking one answer against the reference answer."""

    is_correct: bool
    score: float
    normalized_answer: str
    correct_answer: str
    error_type: str | None
    feedback: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _require_format(answer_format: Any) -> str:
    fmt = answer_format.strip().lower() if isinstance(answer_format, str) else ""
    if fmt not in _SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported answer_format: {answer_format!r}")
    return fmt


def _strip_unit(text: str, unit: str | None) -> str:
    """Remove a trailing unit if it matches (case-insensitively).

    A unit that starts with a letter is treated as a standalone token: it is
    not stripped when it is merely the tail of another word ("5 км" with unit
    "м" must stay "5 км").  A trailing full stop after the unit is tolerated
    ("5 см." with unit "см").
    """
    if not text or unit is None:
        return text
    u = _coerce_text(unit).strip()
    if not u:
        return text
    pattern = re.compile(re.escape(u) + r"\.?\s*$", re.IGNORECASE | re.UNICODE)
    match = pattern.search(text)
    if match is None:
        return text
    start = match.start()
    if start > 0 and u[0].isalpha():
        previous = text[start - 1]
        if previous.isalpha() or previous in "/_.-":
            # The "unit" is just the ending of another word or compound unit.
            return text
    return text[:start].rstrip()


def _clean_numeric(text: str) -> str:
    """Normalize signs, whitespace and the decimal comma of a numeric token."""
    cleaned = text.translate(_DASH_TRANSLATION)
    cleaned = _WHITESPACE_RE.sub("", cleaned)
    return cleaned.replace(",", ".")


def _parse_decimal_token(token: str) -> Decimal | None:
    """Parse a plain decimal token; return None for garbage/NaN/Infinity."""
    if not token:
        return None
    try:
        value = Decimal(token)
    except (InvalidOperation, ValueError, TypeError, ArithmeticError):
        return None
    if not value.is_finite():
        return None
    if value != 0 and abs(value.adjusted()) > _MAX_ADJUSTED_EXPONENT:
        return None
    return value


def _canonical_decimal(value: Decimal) -> str | None:
    """Canonical fixed-point string: no exponent, no trailing fractional zeros."""
    if value == 0:
        return "0"
    if abs(value.adjusted()) > _MAX_ADJUSTED_EXPONENT:
        return None
    try:
        text = format(value, "f")
    except (InvalidOperation, ValueError, OverflowError):
        return None
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("", "-0", "-"):
        return "0"
    return text


def _parse_numeric(text: str) -> tuple[str, Decimal | None]:
    """Parse cleaned numeric text into (normalized, value).

    ``normalized`` is the canonical decimal for a valid number, the cleaned
    input for an unparseable non-empty value, and "" for an empty value.
    """
    cleaned = _clean_numeric(text)
    if not cleaned:
        return "", None

    if "/" in cleaned:
        if cleaned.count("/") != 1:
            return cleaned, None
        numerator_text, denominator_text = cleaned.split("/", 1)
        numerator = _parse_decimal_token(numerator_text)
        denominator = _parse_decimal_token(denominator_text)
        if numerator is None or denominator is None or denominator == 0:
            return cleaned, None
        try:
            value = numerator / denominator
        except (ArithmeticError, ValueError):
            return cleaned, None
        if not value.is_finite():
            return cleaned, None
    else:
        value = _parse_decimal_token(cleaned)
        if value is None:
            return cleaned, None

    canonical = _canonical_decimal(value)
    if canonical is None:
        return cleaned, None
    return canonical, value


def _normalize_numeric(answer: Any, unit: str | None) -> tuple[str, Decimal | None]:
    text = _coerce_text(answer)
    text = _strip_unit(text, unit)
    return _parse_numeric(text)


def _strip_wrapping(text: str) -> str:
    """Strip wrapping quotes and a trailing full stop (repeatedly)."""
    current = text
    changed = True
    while changed and current:
        changed = False
        current = current.strip()
        for left, right in _QUOTE_PAIRS:
            if len(current) >= 2 and current.startswith(left) and current.endswith(right):
                current = current[len(left) : len(current) - len(right)].strip()
                changed = True
                break
        if current.endswith("."):
            current = current[:-1].rstrip()
            changed = True
    return current


def _normalize_text(answer: Any, unit: str | None) -> str:
    text = _coerce_text(answer)
    text = _strip_unit(text, unit)
    text = text.translate(_DASH_TRANSLATION)
    text = _WHITESPACE_RE.sub("", text)
    text = text.casefold().replace("ё", "е")
    return _strip_wrapping(text)


def _normalize_choice(answer: Any) -> str:
    text = _coerce_text(answer).strip().casefold()
    text = _WHITESPACE_RE.sub("", text)
    pairs = {"(": ")", "[": "]", "{": "}"}
    changed = True
    while changed and len(text) >= 2:
        changed = False
        if text[0] in pairs and text[-1] == pairs[text[0]]:
            text = text[1:-1].strip()
            changed = True
    return text


def _tolerance_value(tolerance: Any) -> Decimal:
    """Convert tolerance to a non-negative Decimal (default 0.01)."""
    if tolerance is None:
        return _DEFAULT_TOLERANCE
    try:
        value = Decimal(str(tolerance))
    except (InvalidOperation, ValueError, TypeError, ArithmeticError):
        return _DEFAULT_TOLERANCE
    if not value.is_finite():
        return _DEFAULT_TOLERANCE
    if value < 0:
        return Decimal(0)
    return value


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def normalize_answer(answer: str, *, answer_format: str, unit: str | None = None) -> str:
    """Return the canonical form of an answer for the given format.

    Unknown ``answer_format`` raises ValueError.  Any other input (garbage,
    NaN, None, ...) is handled without exceptions.
    """
    fmt = _require_format(answer_format)
    if fmt == "decimal":
        normalized, _value = _normalize_numeric(answer, unit)
        return normalized
    if fmt == "integer":
        normalized, value = _normalize_numeric(answer, unit)
        if value is not None and value == value.to_integral_value():
            whole = value.to_integral_value()
            canonical = _canonical_decimal(whole)
            if canonical is not None:
                return canonical
        return normalized
    if fmt == "text":
        return _normalize_text(answer, unit)
    return _normalize_choice(answer)


def display_answer(correct_answer: str, answer_format: str) -> str:
    """Format the reference answer for humans (decimal dot -> comma)."""
    fmt = _require_format(answer_format)
    text = _coerce_text(correct_answer)
    if fmt == "decimal":
        return text.replace(".", ",")
    return text


def evaluate_answer(
    answer: str,
    *,
    answer_format: str,
    correct_answer: str,
    tolerance: float | None = None,
    unit: str | None = None,
) -> CheckResult:
    """Check a student's answer against the reference answer.

    ``score`` is always 1.0 or 0.0.  ``error_type`` is None for a correct
    answer, "incomplete" for an empty answer and "unknown" otherwise.
    """
    fmt = _require_format(answer_format)
    reference = _coerce_text(correct_answer)
    display = display_answer(reference, fmt)
    normalized = normalize_answer(answer, answer_format=fmt, unit=unit)
    reference_normalized = normalize_answer(reference, answer_format=fmt, unit=unit)

    is_correct = False
    if normalized and reference_normalized:
        if fmt == "decimal":
            _answer_norm, answer_value = _normalize_numeric(answer, unit)
            _reference_norm, reference_value = _normalize_numeric(reference, unit)
            if answer_value is not None and reference_value is not None:
                tolerance_value = _tolerance_value(tolerance)
                is_correct = abs(answer_value - reference_value) <= tolerance_value + _EPS
        elif fmt == "integer":
            _answer_norm, answer_value = _normalize_numeric(answer, unit)
            _reference_norm, reference_value = _normalize_numeric(reference, unit)
            if answer_value is not None and reference_value is not None:
                answer_is_integer = answer_value == answer_value.to_integral_value()
                reference_is_integer = reference_value == reference_value.to_integral_value()
                is_correct = (
                    answer_is_integer
                    and reference_is_integer
                    and answer_value == reference_value
                )
        else:
            is_correct = normalized == reference_normalized

    if is_correct:
        error_type: str | None = None
        score = 1.0
        if fmt in ("decimal", "integer"):
            feedback = f"Верно! Ответ {display}."
        else:
            feedback = "Верно!"
    else:
        score = 0.0
        error_type = "unknown" if normalized else "incomplete"
        feedback = f"Неверно. Правильный ответ: {display}."

    return CheckResult(
        is_correct=is_correct,
        score=score,
        normalized_answer=normalized,
        correct_answer=reference,
        error_type=error_type,
        feedback=feedback,
    )
