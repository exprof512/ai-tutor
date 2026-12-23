"""Проверка ответа диагностики: обёртка над детерминированным чекером.

Переиспользует ``app.services.domain.answers`` (AnswerChecker/AnswerUtils):
числа с запятой/точкой, unicode-минусы, регистр, дроби, варианты выбора.
Дополнительно распознаёт *множество корней* в текстовом формате ``2;3``
(порядок корней не важен, пробелы и десятичная запятая допускаются).

Важно: результат ``evaluate_diagnostic_answer`` **не содержит** правильного
ответа, решения или feedback с эталоном — до завершения диагностики ученик
не должен видеть эталон. ``Evaluation`` содержит только вердикт, score,
нормализованный ответ ученика и тип ошибки.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.answers import normalize_answer as _normalize_answer

#: Типы ошибок, допустимые в diagnostic_answers.error_type.
DIAGNOSTIC_ERROR_TYPES = frozenset(
    {"concept", "calculation", "formula", "logic", "inattention", "incomplete", "unknown"}
)


@dataclass(frozen=True)
class Evaluation:
    """Безопасный результат проверки ответа (без эталона и решения)."""

    is_correct: bool
    score: float
    normalized_answer: str
    error_type: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_correct": self.is_correct,
            "score": self.score,
            "normalized_answer": self.normalized_answer,
            "error_type": self.error_type,
        }


# ---------------------------------------------------------------------------
# Корни: «2;3»
# ---------------------------------------------------------------------------
def _normalize_root_token(token: str) -> tuple[str, Decimal] | None:
    """Нормализовать один корень (число/дробь/десятичная с запятой)."""
    raw = token.strip()
    if not raw:
        return None
    # normalize_answer("decimal") обрабатывает запятую, unicode-минус, дроби,
    # пробелы и возвращает каноническую десятичную строку.
    try:
        normalized = _normalize_answer(raw, answer_format="decimal")
    except ValueError:
        return None
    if not normalized:
        return None
    try:
        value = Decimal(normalized)
    except (InvalidOperation, ValueError, ArithmeticError):
        return None
    if not value.is_finite():
        return None
    return normalized, value


def _looks_like_roots(reference: str) -> bool:
    parts = [part for part in reference.split(";") if part.strip()]
    if len(parts) < 2:
        return False
    return all(_normalize_root_token(part) is not None for part in parts)


def _evaluate_roots(answer: str, reference: str) -> Evaluation:
    """Сравнить множество корней (порядок не важен, лишние/недостающие — ошибка)."""
    ref_parts = [part for part in reference.split(";") if part.strip()]
    ref_norm = [_normalize_root_token(part) for part in ref_parts]
    if any(item is None for item in ref_norm):
        # Эталон не является списком чисел — не рискуем, отдаём обычному чекеру.
        return _fallback_text_check(answer, reference)
    ref_values = sorted(item[1] for item in ref_norm if item is not None)
    ref_strings = [item[0] for item in ref_norm if item is not None]
    canonical_reference = ";".join(ref_strings)

    raw_answer = (answer or "").strip()
    ans_parts = [part for part in raw_answer.split(";") if part.strip()]
    ans_norm = [_normalize_root_token(part) for part in ans_parts]
    if not ans_parts or any(item is None for item in ans_norm):
        normalized = (
            _normalize_answer(raw_answer, answer_format="text") if raw_answer else ""
        )
        return Evaluation(
            is_correct=False,
            score=0.0,
            normalized_answer=normalized,
            error_type="incomplete" if not raw_answer else "unknown",
        )
    ans_values = sorted(item[1] for item in ans_norm if item is not None)
    ans_strings = [item[0] for item in ans_norm if item is not None]
    if ans_values == ref_values:
        return Evaluation(
            is_correct=True,
            score=1.0,
            normalized_answer=canonical_reference,
            error_type=None,
        )
    if len(ans_values) != len(ref_values):
        error_type = "incomplete"
    else:
        error_type = "calculation"
    return Evaluation(
        is_correct=False,
        score=0.0,
        normalized_answer=";".join(sorted(ans_strings, key=lambda s: Decimal(s))),
        error_type=error_type,
    )


def _fallback_text_check(answer: str, reference: str) -> Evaluation:
    normalized_answer = _normalize_answer(answer, answer_format="text")
    normalized_reference = _normalize_answer(reference, answer_format="text")
    correct = bool(normalized_answer) and normalized_answer == normalized_reference
    return Evaluation(
        is_correct=correct,
        score=1.0 if correct else 0.0,
        normalized_answer=normalized_answer,
        error_type=None if correct else ("incomplete" if not normalized_answer else "unknown"),
    )


# ---------------------------------------------------------------------------
# Публичный API
# ---------------------------------------------------------------------------
def check_answer(
    answer: str,
    *,
    answer_format: str,
    correct_answer: str,
    tolerance: float | None = None,
    unit: str | None = None,
) -> Evaluation:
    """Проверить ответ по формату/эталону (чистая функция, без БД и без утечки эталона)."""
    fmt = (answer_format or "").strip().lower()
    reference = str(correct_answer or "")
    raw_answer = "" if answer is None else str(answer)

    if fmt == "text" and ";" in reference and _looks_like_roots(reference):
        return _evaluate_roots(raw_answer, reference)

    # Переиспользуем существующий детерминированный чекер (он же — в попытках).
    from app.services.domain.answers import evaluate_answer as _domain_evaluate

    check = _domain_evaluate(
        raw_answer,
        answer_format=fmt,
        correct_answer=reference,
        tolerance=tolerance,
        unit=unit,
    )
    if check.is_correct:
        return Evaluation(
            is_correct=True,
            score=1.0,
            normalized_answer=check.normalized_answer,
            error_type=None,
        )
    error_type = _classify_error(fmt, raw_answer, check.normalized_answer, check.error_type)
    return Evaluation(
        is_correct=False,
        score=0.0,
        normalized_answer=check.normalized_answer,
        error_type=error_type,
    )


def _classify_error(
    answer_format: str,
    raw_answer: str,
    normalized_answer: str,
    fallback: str | None,
) -> str:
    """Понятный тип ошибки: пусто/неполно → incomplete, числовая → calculation."""
    if not raw_answer.strip() or not normalized_answer:
        return "incomplete"
    if answer_format in ("decimal", "integer"):
        # Если ответ ученика — число, но не совпал с эталоном, это вычислительная ошибка.
        return "calculation"
    if fallback in DIAGNOSTIC_ERROR_TYPES:
        return fallback
    return "unknown"


def evaluate_diagnostic_answer(task: Any, answer: str) -> Evaluation:
    """Проверить ответ на задание диагностики (ORM Task или объект с полями).

    Принимает задание с ``answer_format``, ``unit`` и ``answer`` (TaskAnswer с
    ``correct_answer``/``tolerance``). Возвращает безопасный ``Evaluation``.
    """
    answer_row = getattr(task, "answer", None)
    if answer_row is None:
        raise ValueError(
            f"У задания {getattr(task, 'id', '?')} отсутствует эталон (task_answers)."
        )
    return check_answer(
        answer,
        answer_format=getattr(task, "answer_format", "text"),
        correct_answer=getattr(answer_row, "correct_answer", ""),
        tolerance=getattr(answer_row, "tolerance", None),
        unit=getattr(task, "unit", None),
    )


__all__ = [
    "DIAGNOSTIC_ERROR_TYPES",
    "Evaluation",
    "check_answer",
    "evaluate_diagnostic_answer",
]
