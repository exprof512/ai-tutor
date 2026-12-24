"""Чистая логика состояния тьютора: progress, пороги, snapshot, rewind.

Не зависит от БД — покрывается unit-тестами.

Семантика (docs/API.md §6; Release 1.0 learning-flow):
* порог полного разбора — 3 неудачные СОДЕРЖАТЕЛЬНЫЕ попытки в обоих режимах;
  в practice после 2-й ошибки разбор только предлагается, показывается после 3-й;
* ``attempts`` инкрементируется ТОЛЬКО содержательным ответом (``answer``);
  вопрос/просьба о помощи, ``hint``, ``explain``, ``solve`` — не попытки;
* ``hints_used`` — счётчик шагов помощи: ``hint``, ``explain`` и бесплатный
  вопрос-помощь; лимит помощи: learning — 3 шага, practice — 2 (1 подсказка +
  1 объяснение); авто-подсказка после ошибки входит в hint_index, но не в
  hints_used (это не отдельный запрос помощи);
* ``help_level``: 0 — без помощи; 1 — наводящий вопрос после ошибки; 2 — подсказка/
  объяснение; 3 — разбор;
* ``progress``: 10 на приветствии; далее 10 + 15*attempts + 5*hints_used +
  5*max(0, help_level-1), но не выше 70, пока сессия активна; 100 — solved/
  solution_shown.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable

SOLUTION_THRESHOLD = 3
LEARNING_HELP_LIMIT = 3
PRACTICE_HELP_LIMIT = 2
MAX_EXPLAINS = 1
INITIAL_PROGRESS = 10
ACTIVE_PROGRESS_CAP = 70
MAX_PRACTICE_HINTS = 1
MAX_PRACTICE_EXPLAINS = 1
RECENT_HISTORY_LIMIT = 16


def help_limit_for(mode: str) -> int:
    """Лимит шагов помощи: learning — 3, practice — 2."""
    return PRACTICE_HELP_LIMIT if mode == "practice" else LEARNING_HELP_LIMIT


@dataclass(slots=True)
class TutorState:
    """Снимок счётчиков сессии (session.snapshot / message.snapshot)."""

    attempts: int = 0
    hints_used: int = 0
    help_level: int = 0
    progress: int = INITIAL_PROGRESS
    status: str = "active"  # active | solved | solution_shown
    current_step: int = 1
    hint_index: int = 0
    explain_count: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TutorState":
        data = data or {}
        def _int(key: str, default: int) -> int:
            try:
                return int(data.get(key, default))
            except (TypeError, ValueError):
                return default
        status = str(data.get("status") or "active")
        if status not in {"active", "solved", "solution_shown"}:
            status = "active"
        return cls(
            attempts=max(0, _int("attempts", 0)),
            hints_used=max(0, _int("hints_used", 0)),
            help_level=min(3, max(0, _int("help_level", 0))),
            progress=min(100, max(0, _int("progress", INITIAL_PROGRESS))),
            status=status,
            current_step=max(1, _int("current_step", 1)),
            hint_index=max(0, _int("hint_index", 0)),
            explain_count=max(0, _int("explain_count", 0)),
        )


def progress_for(
    attempts: int,
    hints_used: int,
    help_level: int,
    *,
    status: str = "active",
) -> int:
    """Формула progress (см. модульный docstring)."""
    if status in {"solved", "solution_shown"}:
        return 100
    attempts = max(0, int(attempts))
    hints_used = max(0, int(hints_used))
    help_level = min(3, max(0, int(help_level)))
    value = (
        INITIAL_PROGRESS
        + 15 * attempts
        + 5 * hints_used
        + 5 * max(0, help_level - 1)
    )
    return int(min(ACTIVE_PROGRESS_CAP, max(0, value)))


def turn_status_for(session_status: str) -> str:
    """Статус сообщения ассистента: active → in_progress."""
    return "in_progress" if session_status == "active" else session_status


def session_status_for(turn_status: str) -> str:
    return "active" if turn_status == "in_progress" else turn_status


def state_from_session(session: Any) -> TutorState:
    """Текущее состояние из ORM-сессии (snapshot + колонки-счётчики)."""
    snapshot = getattr(session, "snapshot", None)
    state = TutorState.from_dict(snapshot if isinstance(snapshot, dict) else None)
    # Колонки — источник истины для счётчиков, snapshot — для совместимости.
    state.attempts = max(0, int(getattr(session, "attempts", 0) or 0))
    state.hints_used = max(0, int(getattr(session, "hints_used", 0) or 0))
    state.help_level = min(3, max(0, int(getattr(session, "help_level", 0) or 0)))
    state.progress = min(100, max(0, int(getattr(session, "progress", 0) or 0)))
    raw_status = str(getattr(session, "status", "active") or "active")
    state.status = raw_status if raw_status in {"active", "solved", "solution_shown"} else "active"
    state.current_step = max(1, int(getattr(session, "current_step", 1) or 1))
    state.hint_index = max(0, int(getattr(session, "hint_index", 0) or 0))
    state.explain_count = max(0, int(getattr(session, "explain_count", 0) or 0))
    return state


def apply_state_to_session(session: Any, state: TutorState) -> None:
    """Пишет состояние в ORM-сессию и snapshot."""
    session.attempts = state.attempts
    session.hints_used = state.hints_used
    session.help_level = state.help_level
    session.progress = state.progress
    session.status = state.status
    session.current_step = state.current_step
    session.hint_index = state.hint_index
    session.explain_count = state.explain_count
    session.snapshot = state.as_dict()


def _assistant_messages(messages: Iterable[Any]) -> list[Any]:
    return [m for m in messages if getattr(m, "role", None) == "assistant"]


def derive_state_from_messages(
    messages: Iterable[Any], *, ladder_len: int = 0, threshold: int = SOLUTION_THRESHOLD
) -> TutorState:
    """Восстанавливает счётчики из истории (fallback для rewind без snapshot).

    Стабильно работает для активной сессии и для rewind терминального хода:
    ``solved``/``solution_shown`` определяются по последнему assistant-сообщению.
    """
    assistant = _assistant_messages(messages)
    attempts = 0
    hints_used = 0
    explicit_hints = 0
    auto_hints = 0
    explain_count = 0
    has_wrong = False
    last_turn_status = "in_progress"
    for msg in assistant:
        kind = getattr(msg, "kind", "text")
        evaluation = getattr(msg, "evaluation", None)
        if evaluation is not None:
            attempts += 1
            is_correct = (
                bool(evaluation.get("is_correct"))
                if isinstance(evaluation, dict)
                else bool(getattr(evaluation, "is_correct", False))
            )
            if not is_correct:
                has_wrong = True
        if kind == "hint":
            hints_used += 1
            explicit_hints += 1
        elif kind == "explanation":
            hints_used += 1
            explain_count += 1
        elif kind == "text":
            if getattr(msg, "hint", None):
                auto_hints += 1
        if getattr(msg, "status", None):
            last_turn_status = str(msg.status)
    status = session_status_for(last_turn_status)
    if last_turn_status not in {"solved", "solution_shown"}:
        status = "active"
    help_level = 0
    if status == "solution_shown":
        help_level = 3
    elif hints_used > 0:
        help_level = 2
    elif has_wrong:
        help_level = 1
    hint_index = min(ladder_len, explicit_hints + auto_hints) if ladder_len > 0 else 0
    state = TutorState(
        attempts=attempts,
        hints_used=hints_used,
        help_level=help_level,
        progress=0,
        status=status,
        current_step=1 + attempts + hints_used,
        hint_index=hint_index,
        explain_count=explain_count,
    )
    if status == "active" and attempts >= threshold and last_turn_status == "in_progress":
        # Защита от несогласованной истории: порог достигнут, но разбор не показан.
        pass
    state.progress = progress_for(
        state.attempts, state.hints_used, state.help_level, status=state.status
    )
    return state


def find_rewind_pair(messages: Iterable[Any]) -> tuple[int, int] | None:
    """Индексы (user_idx, assistant_idx) последней пары ход-ответ.

    Возвращает None, если откатывать нечего (только welcome / нет пар).
    Приветствие не удаляется никогда.
    """
    items = list(messages)
    last_assistant_idx: int | None = None
    for idx in range(len(items) - 1, -1, -1):
        if getattr(items[idx], "role", None) == "assistant":
            last_assistant_idx = idx
            break
    if last_assistant_idx is None:
        return None
    last_assistant = items[last_assistant_idx]
    if getattr(last_assistant, "kind", "text") == "welcome":
        return None
    user_idx: int | None = None
    for idx in range(last_assistant_idx - 1, -1, -1):
        if getattr(items[idx], "role", None) == "user":
            user_idx = idx
            break
    if user_idx is None:
        return None
    # Между user и assistant не должно быть других assistant (нормальный поток —
    # ровно пара). Если есть — значит, история нестандартная; откатываем пару
    # (последний user перед assistant).
    return user_idx, last_assistant_idx


def can_rewind(messages: Iterable[Any]) -> bool:
    return find_rewind_pair(messages) is not None


def next_hint_for(state: TutorState, ladder: list[str]) -> tuple[str | None, bool]:
    """Следующая ступень лестницы и флаг «лестница исчерпана».

    Возвращает (hint, exhausted). Когда лестница исчерпана — повторяем
    последнюю подсказку с предложением разобрать шаги (по API).
    """
    if not ladder:
        return None, True
    index = state.hint_index
    if index < len(ladder):
        return ladder[index], False
    return ladder[-1], True


__all__ = [
    "ACTIVE_PROGRESS_CAP",
    "LEARNING_HELP_LIMIT",
    "PRACTICE_HELP_LIMIT",
    "MAX_EXPLAINS",
    "INITIAL_PROGRESS",
    "MAX_PRACTICE_EXPLAINS",
    "MAX_PRACTICE_HINTS",
    "RECENT_HISTORY_LIMIT",
    "SOLUTION_THRESHOLD",
    "TutorState",
    "apply_state_to_session",
    "can_rewind",
    "derive_state_from_messages",
    "find_rewind_pair",
    "help_limit_for",
    "next_hint_for",
    "progress_for",
    "session_status_for",
    "state_from_session",
    "turn_status_for",
]
