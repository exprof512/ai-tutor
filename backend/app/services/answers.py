"""Обёртка над чистым детерминированным чекером ответов (domain.answers)."""

from __future__ import annotations

from app.models import Task
from app.services.domain.answers import (
    CheckResult,
    display_answer,
    evaluate_answer as _evaluate_answer,
    normalize_answer,
)


def evaluate_answer(task: Task, answer: str) -> CheckResult:
    """Проверить ответ ученика по эталону задания. Без записи в БД."""
    answer_row = task.answer
    if answer_row is None:
        raise ValueError(f"У задания {task.id} отсутствует эталон (task_answers).")
    return _evaluate_answer(
        answer,
        answer_format=task.answer_format,
        correct_answer=answer_row.correct_answer,
        tolerance=answer_row.tolerance,
        unit=task.unit,
    )


__all__ = ["CheckResult", "display_answer", "evaluate_answer", "normalize_answer"]
