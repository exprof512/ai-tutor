"""Детерминированные fallback-ходы тьютора (без утечки ответа).

Используются, когда LLM-ответ нарушил answer-leak guard, не показал
полный разбор после порога или когда недоступен Explainer Agent. Тексты
строятся только из проверенных данных задания и безопасного feedback.
"""

from __future__ import annotations

import re

from app.services.ai.context import TaskContext
from app.services.ai.guards import leaks_answer
from app.services.ai.schemas import TutorTurn

_WORD_RE = re.compile(r"[0-9a-zA-Zа-яА-ЯёЁ]+")
_STOPWORDS = {
    "и", "в", "во", "на", "с", "со", "к", "по", "из", "за", "для", "не", "что",
    "это", "как", "то", "же", "или", "а", "но", "да", "нет", "мы", "ты", "вы",
    "он", "она", "они", "так", "вот", "при", "если", "то", "будет", "равно",
}


def fallback_welcome(mode: str, topic_title: str) -> TutorTurn:
    topic = (topic_title or "математике").strip()
    if mode == "practice":
        message = (
            f"Привет! Начинаем практику по теме «{topic}». "
            "Прочитай условие и предложи свой первый шаг."
        )
    else:
        message = (
            f"Привет! Давай разберём задачу по теме «{topic}». "
            "Сначала внимательно прочитаем условие: что в нём дано и что нужно найти?"
        )
    return TutorTurn(
        message=message,
        hint=None,
        explanation=None,
        next_question="С чего, по-твоему, стоит начать? Что известно из условия?",
        status="in_progress",
        progress=10,
        step_goal="Понять условие и выбрать первый шаг",
        evaluation=None,
    )


def fallback_wrong_turn(
    *,
    mode: str,
    next_hint: str | None = None,
    feedback: str | None = None,
    practice_offer_solution: bool = False,
    task: TaskContext | None = None,
    progress: int = 25,
) -> TutorTurn:
    """Безопасный ход после неверного ответа (без эталона/решения)."""
    fb = (feedback or "").strip()
    if fb and task is not None and leaks_answer(fb, task):
        fb = ""
    hint = (next_hint or "").strip() or None
    if hint and task is not None and leaks_answer(hint, task):
        hint = None
    lead = "Пока не совсем верно."
    if fb and not fb.lower().startswith(("пока", "неверно", "ответ не")):
        lead = f"Пока не совсем верно. {fb}"
    elif fb:
        lead = fb
    if mode == "learning" and hint:
        return TutorTurn(
            message=f"{lead} Давай подумаем вместе: {hint}",
            hint=hint,
            explanation=None,
            next_question="Как это применить к нашему заданию?",
            status="in_progress",
            progress=progress,
            step_goal="Сделать следующий шаг по подсказке",
            evaluation=None,
        )
    if mode == "practice" and practice_offer_solution:
        return TutorTurn(
            message=f"{lead} Можно разобрать решение или перейти к другому заданию. Как поступим?",
            hint=None,
            explanation=None,
            next_question="Разобрать решение или попробовать ещё раз?",
            status="in_progress",
            progress=progress,
            step_goal="Выбрать следующий шаг",
            evaluation=None,
        )
    if mode == "practice":
        return TutorTurn(
            message=f"{lead} Перечитай условие и проверь следующий шаг.",
            hint=None,
            explanation=None,
            next_question="Какой следующий шаг ты выберешь?",
            status="in_progress",
            progress=progress,
            step_goal="Проверить следующий шаг",
            evaluation=None,
        )
    return TutorTurn(
        message=f"{lead} Перечитай условие и подумай, какой следующий шаг сделать.",
        hint=None,
        explanation=None,
        next_question="Что известно из условия и что нужно найти?",
        status="in_progress",
        progress=progress,
        step_goal="Наметить следующий шаг",
        evaluation=None,
    )


def fallback_solution_turn(task: TaskContext, *, opened_by_user: bool = False) -> TutorTurn:
    """Полный разбор из проверенного solution.

    ``opened_by_user=True`` — ученик сам нажал «Разобрать решение»/подтвердил
    показ разбора; иначе разбор открыт после 3 неверных попыток.
    """
    if opened_by_user:
        message = "Ты открыл разбор. Давай разберём решение по шагам."
    else:
        message = "Попытки закончились — давай разберём решение по шагам."
    if task.solution:
        message += f"\n\n{task.solution}"
    if task.correct_answer:
        message += f"\n\nОтвет: {task.correct_answer}."
    return TutorTurn(
        message=message,
        hint=None,
        explanation=(task.concept_explanation or None),
        next_question=(
            "Разбери решение по шагам и попробуй применить этот способ в похожей задаче."
        ),
        status="solution_shown",
        progress=100,
        step_goal="Разобрать решение до конца",
        evaluation=None,
    )


def fallback_solved_turn(task: TaskContext, feedback: str | None = None) -> TutorTurn:
    fb = (feedback or "").strip()
    message = "Верно! " + (fb if fb and not fb.lower().startswith("верно") else "Ответ совпадает с эталоном.")
    if task.correct_answer and task.correct_answer not in message:
        message += f" Ответ: {task.correct_answer}."
    return TutorTurn(
        message=message,
        hint=None,
        explanation="Ответ совпадает с проверенным эталоном — задача решена.",
        next_question=None,
        status="solved",
        progress=100,
        step_goal="Задача решена",
        evaluation=None,
    )


def _tokens(text: str) -> set[str]:
    return {
        token.lower().replace("ё", "е")
        for token in _WORD_RE.findall(text or "")
        if token.lower() not in _STOPWORDS and len(token) > 1
    }


def solution_turn_adequate(turn: TutorTurn, task: TaskContext) -> bool:
    """Проверяет, что модель реально показала разбор, а не одну подсказку.

    Критерии: message непустой, содержит эталонный ответ, достаточно длинный
    и лексически пересекается с проверенным решением.
    """
    message = (turn.message or "").strip()
    if not message:
        return False
    if task.correct_answer and not leaks_answer(message, task):
        return False
    minimum = min(200, max(90, len(task.solution or "") // 3))
    if len(message) < minimum:
        return False
    sol_tokens = _tokens(task.solution or "")
    if not sol_tokens:
        return len(message) >= 120
    msg_tokens = _tokens(message)
    overlap = len(sol_tokens & msg_tokens) / max(1, len(sol_tokens))
    return overlap >= 0.2


__all__ = [
    "fallback_solution_turn",
    "fallback_solved_turn",
    "fallback_welcome",
    "fallback_wrong_turn",
    "solution_turn_adequate",
]
