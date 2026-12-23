"""Серверные guard-ы для AI-ответов: утечка эталонного ответа.

Модели нельзя доверять. Пока сессия не завершена (``solved`` /
``solution_shown``), поля ответа тьютора и feedback оценщика не должны
содержать эталонный ответ — ни числом (в любой записи: ``16.12``,
``16,12``, ``$16{,}12$``), ни строкой/ключом выбора.

Guard намеренно консервативен: ложное срабатывание приводит к безопасному
fallback-сообщению (без ответа), а не к утечке. Для choice-заданий ключ
варианта («1») сам по себе не считается утечкой (иначе любое «1 шаг»
срабатывало бы); проверяется текст варианта и конструкции «ответ/вариант 1».
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from app.services.ai.context import TaskContext

_NUM_TOKEN_RE = re.compile(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)?(?![\w])")
_FRACTION_RE = re.compile(r"\\(?:d|t)?frac\s*\{\s*([-+]?\d+(?:[.,]\d+)?)\s*\}\s*\{\s*([-+]?\d+(?:[.,]\d+)?)\s*\}")
_SUPERSCRIPT_MINUS = "\u2212\u2013\u2014"


def normalize_for_guard(text: Any) -> str:
    """Нормализация текста для поиска ответа (не для показа пользователю)."""
    s = unicodedata.normalize("NFKC", str(text or ""))
    for ch in _SUPERSCRIPT_MINUS:
        s = s.replace(ch, "-")
    s = s.replace("{,}", ",").replace("\\,", "").replace("\\ ", " ")
    s = re.sub(r"\\text\s*\{([^{}]*)\}", r" \1 ", s)
    s = re.sub(r"\\mathrm\s*\{([^{}]*)\}", r" \1 ", s)
    s = s.replace("$", " ").replace("\\(", " ").replace("\\)", " ")
    s = s.replace("\\[", " ").replace("\\]", " ")
    s = re.sub(r"\\[a-zA-Z]+", " ", s)
    s = s.replace("{", " ").replace("}", " ").replace("~", " ")
    s = s.replace("«", " ").replace("»", " ").replace("“", " ").replace("”", " ")
    s = re.sub(r"\s+", " ", s).strip().lower().replace("ё", "е")
    return s


def _to_float(value: str) -> float | None:
    try:
        return float(value.replace(",", ".").replace("−", "-"))
    except (TypeError, ValueError):
        return None


def canonical_numeric(answer: str) -> float | None:
    """Числовой эталон, если ответ — просто число (integer/decimal)."""
    raw = str(answer or "").strip()
    if not raw:
        return None
    raw = raw.replace("−", "-").replace("–", "-").replace(" ", "")
    if not re.fullmatch(r"[-+]?\d+(?:[.,]\d+)?", raw):
        return None
    return _to_float(raw)


def _numeric_leak(text: str, target: float) -> bool:
    raw = str(text or "")
    # Проверяем \frac{a}{b}: 1/2 может раскрывать 0.5.
    for m in _FRACTION_RE.finditer(raw):
        a = _to_float(m.group(1))
        b = _to_float(m.group(2))
        if a is not None and b not in (None, 0) and abs(a / b - target) <= 1e-9:
            return True
    normalized = normalize_for_guard(raw)
    for token in _NUM_TOKEN_RE.findall(normalized):
        num = _to_float(token)
        if num is not None and abs(num - target) <= 1e-9:
            return True
    return False


def _text_leak(text_norm: str, answer_norm: str) -> bool:
    if not answer_norm:
        return False
    if len(answer_norm) <= 2:
        pattern = r"(?<![\w])" + re.escape(answer_norm) + r"(?![\w])"
        return re.search(pattern, text_norm) is not None
    return answer_norm in text_norm


def _choice_texts(task: TaskContext) -> list[str]:
    texts: list[str] = []
    for choice in task.choices or []:
        if isinstance(choice, dict):
            text = str(choice.get("text") or "").strip()
            if text:
                texts.append(text)
        elif isinstance(choice, str) and choice.strip():
            texts.append(choice.strip())
    return texts


def _choice_leak(text_norm: str, task: TaskContext) -> bool:
    key = str(task.correct_answer or "").strip().lower()
    if not key:
        return False
    for choice in task.choices or []:
        if isinstance(choice, dict) and str(choice.get("key") or "").strip().lower() == key:
            choice_text = normalize_for_guard(choice.get("text") or "")
            if len(choice_text) >= 2 and choice_text in text_norm:
                return True
    # Ключ варианта опасен только в конструкциях, где он выдаётся за ответ.
    key_re = re.escape(key)
    patterns = (
        r"(?:ответ|вариант|выбор|правильн\w*)\s*(?:—|–|-|:|=)?\s*[«\"']?\s*" + key_re + r"(?![\w])",
        r"(?:это|будет|равно)\s+(?:вариант\s+)?" + key_re + r"(?![\w])",
    )
    return any(re.search(p, text_norm) for p in patterns)


def leaks_answer(
    text: Any,
    task: TaskContext,
    *,
    correct_answer: str | None = None,
    answer_format: str | None = None,
) -> bool:
    """Содержит ли ``text`` эталонный ответ (в любой нормализованной записи)."""
    if text is None:
        return False
    raw_text = str(text)
    if not raw_text.strip():
        return False
    answer = (correct_answer if correct_answer is not None else task.correct_answer) or ""
    answer = str(answer).strip()
    if not answer:
        return False
    fmt = (answer_format or task.answer_format or "").strip().lower()
    text_norm = normalize_for_guard(raw_text)

    if fmt == "choice":
        return _choice_leak(text_norm, task)
    if fmt in {"integer", "decimal"}:
        target = canonical_numeric(answer)
        if target is not None:
            if _numeric_leak(raw_text, target):
                return True
            # На случай, если ответ записан и как текст (например, «−3»).
            # Числовой guard уже покрывает; строковый — только для нечисловых
            # эталонов, чтобы не ловить подстроки вроде «5» в «2027».
        # Если эталон не число, падаем в строковый guard ниже.
        if target is not None:
            return False
    answer_norm = normalize_for_guard(answer)
    return _text_leak(text_norm, answer_norm)


def leaking_tutor_fields(
    turn: Any, task: TaskContext, *, allow_answer: bool
) -> list[str]:
    """Поля TutorTurn, содержащие эталон (для лога/fallback)."""
    if allow_answer:
        return []
    fields = ("message", "hint", "explanation", "next_question")
    return [name for name in fields if leaks_answer(getattr(turn, name, None), task)]


_SAFE_FEEDBACK_BY_TYPE = {
    "concept": "Похоже, пока не хватает понимания понятия или правила. Вспомни определение и проверь, как оно связано с условием.",
    "calculation": "Ответ пока не совпадает с верным. Проверь вычисления на каждом шаге.",
    "formula": "Проверь, верную ли формулу или преобразование ты применяешь.",
    "logic": "Проверь ход рассуждения: все ли условия задачи учтены.",
    "inattention": "Будь внимательнее к записи ответа: проверь знаки и числа.",
    "incomplete": "Ответ неполный: проверь, что именно требуется найти и всё ли найдено.",
    "unknown": "Ответ пока не совпадает с верным. Перечитай условие и проверь следующий шаг.",
}


def safe_evaluator_feedback(
    task: TaskContext, is_correct: bool, error_type: str | None, feedback: str | None
) -> str:
    """Возвращает feedback, гарантированно не раскрывающий ответ при ошибке."""
    if is_correct:
        return (feedback or "").strip() or "Верно! Ответ совпадает с эталоном."
    fb = (feedback or "").strip()
    if fb and not leaks_answer(fb, task):
        return fb
    return _SAFE_FEEDBACK_BY_TYPE.get(error_type or "unknown", _SAFE_FEEDBACK_BY_TYPE["unknown"])


__all__ = [
    "canonical_numeric",
    "leaking_tutor_fields",
    "leaks_answer",
    "normalize_for_guard",
    "safe_evaluator_feedback",
]
