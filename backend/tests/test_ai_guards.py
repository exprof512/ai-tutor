"""Answer-leak guard: числовые/строковые/choice-эталоны, LaTeX, feedback."""

from __future__ import annotations

from app.services.ai.context import TaskContext
from app.services.ai.guards import (
    canonical_numeric,
    leaking_tutor_fields,
    leaks_answer,
    normalize_for_guard,
    safe_evaluator_feedback,
)
from app.services.ai.schemas import TutorTurn


def _task(**kw) -> TaskContext:
    base = dict(
        statement="Найдите значение выражения $5{,}2 \\cdot 3{,}1$.",
        topic_title="Числа и вычисления",
        answer_format="decimal",
        correct_answer="16.12",
    )
    base.update(kw)
    return TaskContext(**base)


def test_canonical_numeric():
    assert canonical_numeric("16.12") == 16.12
    assert canonical_numeric("16,12") == 16.12
    assert canonical_numeric("−3") == -3.0
    assert canonical_numeric("нет") is None
    assert canonical_numeric("") is None


def test_decimal_leaks_in_various_notations():
    task = _task()
    for text in (
        "Правильный ответ 16.12.",
        "Получается 16,12 — проверь.",
        "Это $16{,}12$.",
        "Ответ: 16.120",
        "16,12",
    ):
        assert leaks_answer(text, task) is True, text
    for text in (
        "Умножь 52 на 31, получится 1612.",
        "Проверь, сколько цифр после запятой.",
        "Пока не совсем верно. Давай подумаем вместе.",
        "Число 16.13 не подходит.",
        "",
        None,
    ):
        assert leaks_answer(text, task) is False, text


def test_integer_negative_and_fraction_guard():
    task = _task(answer_format="integer", correct_answer="-3")
    assert leaks_answer("Ответ: −3", task) is True
    assert leaks_answer("Получается -3.", task) is True
    assert leaks_answer("Проверь знак: 3 или -3?", task) is True
    assert leaks_answer("Число 13 не подходит.", task) is False

    half = _task(answer_format="decimal", correct_answer="0.5")
    assert leaks_answer("Это $\\frac{1}{2}$.", half) is True
    assert leaks_answer("Раздели на 2.", half) is False  # 2 != 0.5


def test_text_answer_guard_respects_word_boundaries():
    task = _task(answer_format="text", correct_answer="да")
    assert leaks_answer("Да, это верно.", task) is True
    assert leaks_answer("Давай подумаем вместе.", task) is False
    assert leaks_answer("Данное утверждение верно.", task) is False

    task2 = _task(answer_format="text", correct_answer="корень")
    assert leaks_answer("Искомое — корень уравнения.", task2) is True
    assert leaks_answer("Проверь корни.", task2) is False


def test_choice_guard_does_not_flag_bare_small_numbers():
    task = _task(
        answer_format="choice",
        correct_answer="1",
        choices=[
            {"key": "1", "text": "16,12"},
            {"key": "2", "text": "15,12"},
        ],
    )
    assert leaks_answer("Правильный вариант — 1.", task) is True
    assert leaks_answer("Ответ: 1", task) is True
    assert leaks_answer("Это вариант 1, проверь.", task) is True
    assert leaks_answer("Выбери 16,12", task) is True
    assert leaks_answer("Сделай 1 шаг и проверь.", task) is False
    assert leaks_answer("Вариант 2 не подходит.", task) is False


def test_latex_and_whitespace_normalization():
    norm = normalize_for_guard("  $16{,}12$  ")
    assert "16,12" in norm
    task = _task()
    assert leaks_answer("Ответ: $\\;16{,}12\\;$.", task) is True


def test_leaking_tutor_fields_and_allow_answer():
    task = _task()
    turn = TutorTurn(
        message="Пока неверно. Ответ: 16,12.",
        hint=None,
        explanation="Подсказка без ответа.",
        next_question="Какой шаг следующий?",
        status="in_progress",
        progress=25,
    )
    assert leaking_tutor_fields(turn, task, allow_answer=False) == ["message"]
    assert leaking_tutor_fields(turn, task, allow_answer=True) == []

    clean = TutorTurn(
        message="Пока неверно. Давай подумаем вместе: сначала умножь 52 на 31.",
        hint="Сначала умножь 52 на 31.",
        explanation=None,
        next_question="Что получится?",
        status="in_progress",
        progress=25,
    )
    assert leaking_tutor_fields(clean, task, allow_answer=False) == []


def test_safe_evaluator_feedback_removes_answer_but_keeps_clean_feedback():
    task = _task()
    leaked = "Ты ошибся: правильный ответ 16.12. Проверь вычисления."
    safe = safe_evaluator_feedback(task, False, "calculation", leaked)
    assert "16.12" not in safe and "16,12" not in safe
    assert safe == "Ответ пока не совпадает с верным. Проверь вычисления на каждом шаге."
    clean = "Похоже, потерян знак при переносе слагаемого. Проверь знак."
    assert safe_evaluator_feedback(task, False, "inattention", clean) == clean
    # При верном ответе feedback разрешено называть ответ.
    assert "16.12" in safe_evaluator_feedback(task, True, None, "Верно! Ответ 16.12.")
    assert safe_evaluator_feedback(task, True, None, "") == "Верно! Ответ совпадает с эталоном."
    # Пустой/битый feedback на ошибке → безопасный шаблон по типу.
    assert "16.12" not in safe_evaluator_feedback(task, False, "formula", "")
    assert "формул" in safe_evaluator_feedback(task, False, "formula", "")
