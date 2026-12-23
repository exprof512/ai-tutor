"""Чистая логика тьютора: progress, пороги, snapshot, rewind, fallbacks."""

from __future__ import annotations

from types import SimpleNamespace

from app.services.ai.context import TaskContext
from app.services.ai.schemas import EvaluatorResult, TutorTurn
from app.services.tutor import fallbacks
from app.services.tutor.state import (
    SOLUTION_THRESHOLD,
    TutorState,
    can_rewind,
    derive_state_from_messages,
    find_rewind_pair,
    next_hint_for,
    progress_for,
    session_status_for,
    turn_status_for,
)


def test_progress_formula_and_cap():
    assert progress_for(0, 0, 0, status="active") == 10
    assert progress_for(1, 0, 1, status="active") == 25
    assert progress_for(1, 1, 2, status="active") == 35
    assert progress_for(2, 1, 2, status="active") == 50
    assert progress_for(2, 2, 2, status="active") == 55
    # cap 70 пока сессия активна
    assert progress_for(10, 10, 3, status="active") == 70
    assert progress_for(3, 0, 3, status="solved") == 100
    assert progress_for(3, 0, 3, status="solution_shown") == 100
    # монотонность по attempts/hints
    assert progress_for(2, 1, 2) > progress_for(1, 1, 2)


def test_status_mapping():
    assert turn_status_for("active") == "in_progress"
    assert turn_status_for("solved") == "solved"
    assert turn_status_for("solution_shown") == "solution_shown"
    assert session_status_for("in_progress") == "active"
    assert session_status_for("solved") == "solved"


def test_threshold_is_three_for_both_modes():
    assert SOLUTION_THRESHOLD == 3


def _msg(role, kind="text", *, status=None, evaluation=None, hint=None, content="x"):
    return SimpleNamespace(
        role=role,
        kind=kind,
        status=status,
        evaluation=evaluation,
        hint=hint,
        content=content,
        snapshot=None,
    )


def test_next_hint_ladder_progression_and_exhaustion():
    ladder = ["h1", "h2", "h3"]
    state = TutorState()
    assert next_hint_for(state, ladder) == ("h1", False)
    state.hint_index = 1
    assert next_hint_for(state, ladder) == ("h2", False)
    state.hint_index = 2
    assert next_hint_for(state, ladder) == ("h3", False)
    state.hint_index = 3
    assert next_hint_for(state, ladder) == ("h3", True)
    state.hint_index = 99
    assert next_hint_for(state, ladder) == ("h3", True)
    assert next_hint_for(state, []) == (None, True)


def test_derive_state_from_messages_reconstructs_counters():
    messages = [
        _msg("assistant", "welcome", status="in_progress"),
        _msg("user", "text", content="15.12"),
        _msg(
            "assistant",
            "text",
            status="in_progress",
            evaluation={"is_correct": False},
            hint="h1",
        ),
        _msg("user", "hint", content="Подсказка"),
        _msg("assistant", "hint", status="in_progress", hint="h2"),
        _msg("user", "explanation", content="Объясни тему"),
        _msg("assistant", "explanation", status="in_progress"),
    ]
    state = derive_state_from_messages(messages, ladder_len=4)
    assert state.attempts == 1
    assert state.hints_used == 2  # hint + explanation (авто-подсказка не в счётчике)
    assert state.hint_index == 2  # авто-подсказка h1 + явная h2
    assert state.explain_count == 1
    assert state.status == "active"
    assert state.help_level == 2
    assert state.current_step == 1 + 1 + 2
    assert state.progress == progress_for(1, 2, 2, status="active") == 40


def test_derive_state_after_solution():
    messages = [
        _msg("assistant", "welcome", status="in_progress"),
        _msg("assistant", "text", status="in_progress", evaluation={"is_correct": False}, hint="h1"),
        _msg("assistant", "text", status="in_progress", evaluation={"is_correct": False}, hint="h2"),
        _msg("assistant", "solution", status="solution_shown", evaluation={"is_correct": False}),
    ]
    state = derive_state_from_messages(messages, ladder_len=3)
    assert state.attempts == 3 and state.status == "solution_shown"
    assert state.help_level == 3 and state.progress == 100


def test_find_rewind_pair_and_can_rewind():
    welcome = _msg("assistant", "welcome", status="in_progress")
    assert find_rewind_pair([welcome]) is None
    assert can_rewind([welcome]) is False

    user1 = _msg("user", "text")
    a1 = _msg("assistant", "text", status="in_progress", evaluation={"is_correct": False})
    user2 = _msg("user", "hint")
    a2 = _msg("assistant", "hint", status="in_progress")
    messages = [welcome, user1, a1, user2, a2]
    assert find_rewind_pair(messages) == (3, 4)
    assert can_rewind(messages) is True
    assert find_rewind_pair(messages[:3]) == (1, 2)
    # без welcome: пара всё равно находится
    assert find_rewind_pair([user1, a1]) == (0, 1)
    # "осиротевшее" assistant без user — не откатываем
    assert find_rewind_pair([welcome, a1]) is None
    # только user без assistant — нечего откатывать
    assert find_rewind_pair([welcome, user1]) is None


def test_fallbacks_never_leak_answer_and_solution_is_complete():
    task = TaskContext(
        statement="Найдите 5,2 · 3,1.",
        topic_title="Числа и вычисления",
        answer_format="decimal",
        correct_answer="16.12",
        solution="5,2 · 3,1 = 16,12. Умножаем 52 на 31, получаем 1612, отделяем две цифры справа.",
        concept_explanation="При умножении десятичных дробей отделяют запятой столько цифр, сколько их после запятой в множителях.",
        hint_ladder=["Сначала умножь 52 на 31.", "Отдели две цифры справа."],
    )
    welcome = fallbacks.fallback_welcome("learning", "Числа и вычисления")
    assert welcome.status == "in_progress" and welcome.progress == 10
    assert "16.12" not in welcome.message and "?" in welcome.message
    short_welcome = fallbacks.fallback_welcome("practice", "Числа и вычисления")
    assert len(short_welcome.message) < len(welcome.message) + 40

    wrong = fallbacks.fallback_wrong_turn(
        mode="learning",
        next_hint=task.hint_ladder[0],
        feedback="Проверь вычисления. Правильный ответ 16.12.",
        task=task,
        progress=25,
    )
    assert wrong.hint == task.hint_ladder[0]
    assert "16.12" not in wrong.message and "16,12" not in wrong.message
    assert wrong.status == "in_progress" and wrong.progress == 25

    offer = fallbacks.fallback_wrong_turn(
        mode="practice", feedback="Неверно.", practice_offer_solution=True, task=task, progress=55
    )
    assert "разобрать решение" in offer.message.lower()
    assert "16.12" not in offer.message and offer.hint is None
    practice_wrong = fallbacks.fallback_wrong_turn(
        mode="practice", feedback="Неверно.", task=task, progress=40
    )
    assert practice_wrong.hint is None and "16.12" not in practice_wrong.message

    solved = fallbacks.fallback_solved_turn(task, "Верно! Ответ совпадает с эталоном.")
    assert solved.status == "solved" and solved.progress == 100
    assert "16.12" in solved.message

    solution = fallbacks.fallback_solution_turn(task)
    assert solution.status == "solution_shown" and solution.progress == 100
    assert task.solution in solution.message and "16.12" in solution.message
    assert solution.hint is None


def test_solution_turn_adequacy_requires_full_solution_not_hint():
    task = TaskContext(
        statement="x",
        answer_format="integer",
        correct_answer="3",
        solution="x^2 - 5x + 6 = 0. По теореме Виета корни 2 и 3. Больший корень равен 3. Ответ: 3.",
        concept_explanation="Сумма корней равна 5, произведение 6.",
    )
    hint_only = TutorTurn(
        message="Пока неверно. Попробуй вспомнить теорему Виета и найди два числа.",
        status="solution_shown",
        progress=100,
    )
    assert fallbacks.solution_turn_adequate(hint_only, task) is False
    full = TutorTurn(
        message="Попытки закончились. x^2 - 5x + 6 = 0. По теореме Виета корни 2 и 3. Больший корень равен 3. Ответ: 3.",
        status="solution_shown",
        progress=100,
    )
    assert fallbacks.solution_turn_adequate(full, task) is True
    # Разбор без эталонного ответа — недостаточен.
    no_answer = TutorTurn(
        message="Попытки закончились. x^2 - 5x + 6 = 0. По теореме Виета корни 2 и 3. Больший корень равен 3. Ответ: 3.",
        status="solution_shown",
        progress=100,
    )
    assert fallbacks.solution_turn_adequate(no_answer, task) is True
