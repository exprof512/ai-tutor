"""Детерминированный scripted-провайдер (ТОЛЬКО для тестов/локального E2E).

Включается исключительно явно: ``AI_PROVIDER=scripted``. Никогда не
выбирается автоматически при отсутствии ключа и не является production-
провайдером. Он не вызывает сеть, не тратит деньги и не является языковой
моделью: ответы строятся по состоянию (переменным роли), а не по
захардкоженным заданиям.

Честность:
* tutor/evaluator/explainer получают состояние из ``request.context``;
  формулировки — шаблонные, но зависят от темы, режима, оценки, подсказки,
  эталона и т.п.;
* evaluator НИКОГДА не признаёт ответ верным: корректность определяет
  детерминированный чекер; scripted лишь эвристически классифицирует ошибку;
* объяснение строится из проверенного ``concept_explanation``;
* в usage пишется provider=scripted, model=scripted-deterministic-v1,
  стоимость 0. В UI/доках такие ответы помечаются как non-production.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from app.services.ai.errors import AIInvalidResponse
from app.services.ai.providers.base import (
    LLMProvider,
    LLMRequest,
    LLMResponse,
    LLMUsage,
)

SCRIPTED_MODEL = "scripted-deterministic-v1"
_NUM_RE = re.compile(r"[-−–]?\d+(?:[.,]\d+)?")


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).lower().replace("ё", "е")


def _num(value: Any) -> float | None:
    raw = str(value or "").strip().replace("−", "-").replace("–", "-").replace(",", ".")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _extract_nums(text: str) -> list[float]:
    result: list[float] = []
    for match in _NUM_RE.findall(text or ""):
        num = _num(match)
        if num is not None:
            result.append(num)
    return result


def _short(text: Any, limit: int = 240) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


# --------------------------------------------------------------------------- tutor
def scripted_tutor(v: dict[str, Any]) -> dict[str, Any]:
    mode = str(v.get("mode") or "learning")
    topic = _short(v.get("topic_title") or "математике", 120)
    required_status = str(v.get("required_status") or "in_progress")
    required_progress = int(v.get("required_progress") or 10)
    evaluation = v.get("evaluation") if isinstance(v.get("evaluation"), dict) else None
    feedback = _short((evaluation or {}).get("feedback") or "", 240)
    next_hint = _short(v.get("next_hint") or "", 800)
    concept = str(v.get("concept_explanation") or "").strip()
    solution = str(v.get("solution") or "").strip()
    correct = str(v.get("correct_answer") or "").strip()
    practice_offer = bool(v.get("practice_offer_solution"))

    if v.get("is_welcome"):
        if mode == "practice":
            message = (
                f"Привет! Начинаем практику по теме «{topic}». "
                "Прочитай условие и предложи свой первый шаг."
            )
        else:
            message = (
                f"Привет! Давай разберём задачу по теме «{topic}». "
                "Сначала внимательно прочитаем условие — что в нём дано и что нужно найти?"
            )
        return {
            "message": message,
            "hint": None,
            "explanation": None,
            "next_question": "С чего, по-твоему, стоит начать? Что известно из условия?",
            "status": "in_progress",
            "progress": required_progress,
            "step_goal": "Понять условие и выбрать первый шаг",
            "evaluation": None,
        }

    if v.get("is_correct") or required_status == "solved":
        fb = (feedback or "").strip()
        message = fb if fb.lower().startswith("верно") else ("Верно! " + (fb or "Ответ совпадает с эталоном."))
        if correct and "Ответ" not in message:
            message += f" Ответ: {correct}."
        return {
            "message": message,
            "hint": None,
            "explanation": "Ответ совпадает с проверенным эталоном — задача решена.",
            "next_question": None,
            "status": "solved",
            "progress": 100,
            "step_goal": "Задача решена",
            "evaluation": None,
        }

    if required_status == "solution_shown":
        message = "Попытки закончились — давай разберём решение по шагам."
        if solution:
            message += f"\n\n{solution}"
        if correct:
            message += f"\n\nОтвет: {correct}."
        return {
            "message": message,
            "hint": None,
            "explanation": _short(concept, 900) or None,
            "next_question": "Разбери решение по шагам и попробуй применить этот способ в похожей задаче.",
            "status": "solution_shown",
            "progress": 100,
            "step_goal": "Разобрать решение до конца",
            "evaluation": None,
        }

    # Неверный ответ, сессия продолжается.
    lead = "Пока не совсем верно."
    if feedback and not _norm(feedback).startswith(("пока", "неверно", "ответ не")):
        lead = f"Пока не совсем верно. {feedback}"
    elif feedback:
        lead = feedback if feedback[0].isupper() else feedback[0].upper() + feedback[1:]

    if mode == "learning" and next_hint:
        message = f"{lead} Давай подумаем вместе: {next_hint}"
        return {
            "message": message,
            "hint": next_hint,
            "explanation": None,
            "next_question": "Как это применить к нашему заданию?",
            "status": "in_progress",
            "progress": required_progress,
            "step_goal": "Сделать следующий шаг по подсказке",
            "evaluation": None,
        }
    if mode == "practice" and practice_offer:
        message = (
            f"{lead} Можно разобрать решение или перейти к другому заданию. "
            "Как поступим?"
        )
        return {
            "message": message,
            "hint": None,
            "explanation": None,
            "next_question": "Разобрать решение или попробовать ещё раз?",
            "status": "in_progress",
            "progress": required_progress,
            "step_goal": "Выбрать следующий шаг",
            "evaluation": None,
        }
    if mode == "practice":
        message = f"{lead} Перечитай условие и проверь следующий шаг."
        return {
            "message": message,
            "hint": None,
            "explanation": None,
            "next_question": "Какой следующий шаг ты выберешь?",
            "status": "in_progress",
            "progress": required_progress,
            "step_goal": "Проверить следующий шаг",
            "evaluation": None,
        }
    message = f"{lead} Давай подумаем, какой следующий шаг сделать."
    return {
        "message": message,
        "hint": None,
        "explanation": None,
        "next_question": "Что нужно найти в задаче и какие данные для этого есть?",
        "status": "in_progress",
        "progress": required_progress,
        "step_goal": "Наметить следующий шаг",
        "evaluation": None,
    }


# ----------------------------------------------------------------------- evaluator
def scripted_evaluator(v: dict[str, Any]) -> dict[str, Any]:
    """Эвристическая классификация ошибки; is_correct всегда False.

    Вызывается только когда детерминированный чекер уже признал ответ
    неверным, поэтому возвращать is_correct=True здесь нельзя.
    """
    student = str(v.get("student_answer") or "").strip()
    correct = str(v.get("correct_answer") or "").strip()
    fmt = str(v.get("answer_format") or "text")
    base = _norm(student)

    if not student:
        return {
            "is_correct": False,
            "score": 0.0,
            "error_type": "incomplete",
            "feedback": "Ответ пустой. Запиши итоговое значение или вывод.",
            "detected_step": None,
            "confidence": 0.3,
        }

    if fmt in {"integer", "decimal"}:
        nums = _extract_nums(student)
        target = _num(correct)
        if not nums:
            return {
                "is_correct": False,
                "score": 0.0,
                "error_type": "incomplete",
                "feedback": "В ответе нет числа. Запиши итоговое значение ещё раз.",
                "detected_step": None,
                "confidence": 0.3,
            }
        if target is not None and any(abs(n - target) < 1e-9 for n in nums):
            return {
                "is_correct": False,
                "score": 0.5,
                "error_type": "inattention",
                "feedback": "В ответе есть верное число, но запись не совпала с эталоном. Проверь оформление.",
                "detected_step": "Запись ответа",
                "confidence": 0.35,
            }
        if target is not None and any(abs(abs(n) - abs(target)) < 1e-9 for n in nums):
            return {
                "is_correct": False,
                "score": 0.4,
                "error_type": "inattention",
                "feedback": "Проверь знак числа в ответе.",
                "detected_step": "Знак ответа",
                "confidence": 0.35,
            }
        if target is not None and len(nums) >= 2:
            return {
                "is_correct": False,
                "score": 0.35,
                "error_type": "incomplete",
                "feedback": "В ответе несколько чисел. Убедись, что записана именно искомая величина.",
                "detected_step": "Выбор итогового значения",
                "confidence": 0.35,
            }
        return {
            "is_correct": False,
            "score": 0.2,
            "error_type": "calculation",
            "feedback": "Вычисления пока не совпадают с верным результатом. Перепроверь арифметику.",
            "detected_step": "Вычисления",
            "confidence": 0.35,
        }

    correct_norm = _norm(correct)
    if correct_norm and (base in correct_norm or correct_norm in base):
        return {
            "is_correct": False,
            "score": 0.4,
            "error_type": "incomplete",
            "feedback": "Ответ близок к верному, но записан не полностью. Проверь формулировку.",
            "detected_step": "Формулировка ответа",
            "confidence": 0.35,
        }
    return {
        "is_correct": False,
        "score": 0.1,
        "error_type": "unknown",
        "feedback": "Ответ не совпадает с верным. Перечитай условие и проверь, что именно требуется найти.",
        "detected_step": None,
        "confidence": 0.3,
    }


# ---------------------------------------------------------------------- diagnostic
def _titles(items: Any) -> list[str]:
    result: list[str] = []
    if not isinstance(items, list):
        return result
    for item in items:
        if isinstance(item, dict):
            title = item.get("title") or item.get("topic") or ""
        else:
            title = str(item)
        title = _short(title, 140)
        if title:
            result.append(title)
    return result


def scripted_diagnostic(v: dict[str, Any]) -> dict[str, Any]:
    correct = int(v.get("correct_count") or 0)
    answered = int(v.get("answered_count") or 0)
    level = str(v.get("readiness_level") or "low")
    percent = v.get("readiness_percent")
    strengths = _titles(v.get("strengths"))[:4]
    weaknesses = _titles(v.get("weaknesses"))[:4]
    gaps = v.get("gaps") if isinstance(v.get("gaps"), list) else []

    level_ru = {"low": "низкий", "medium": "средний", "high": "высокий"}.get(level, level)
    if answered:
        summary = (
            f"По результатам диагностики верно {correct} из {answered} заданий; "
            f"индикатор готовности — {percent if percent is not None else '—'}% ({level_ru} уровень). "
        )
    else:
        summary = "Ответов в диагностике пока нет, поэтому выводы о готовности делать рано. "
    if strengths:
        summary += "Сильные стороны: " + "; ".join(strengths) + ". "
    if weaknesses:
        summary += "Зоны роста: " + "; ".join(weaknesses) + ". "
    if weaknesses:
        summary += "Начни с повторения правил по темам зон роста и выполни по ним 2–3 тренировочных задания."
    else:
        summary += "Продолжай тренироваться по всем темам и следи за точностью вычислений."

    recommendations: list[dict[str, str]] = []
    for gap in gaps:
        if not isinstance(gap, dict):
            continue
        title = _short(gap.get("title") or gap.get("topic") or "", 140)
        if not title:
            continue
        error_types = gap.get("error_types") or []
        err_note = ""
        if isinstance(error_types, list) and error_types:
            err_note = " Обрати внимание на типичные ошибки: " + ", ".join(
                _short(e, 40) for e in error_types if e
            ) + "."
        recommendations.append(
            {
                "topic": title,
                "recommendation": "Повторить ключевые правила темы и выполнить 2–3 тренировочных задания." + err_note,
            }
        )
    return {
        "summary": summary[:1900],
        "strengths": strengths,
        "weaknesses": weaknesses,
        "gap_recommendations": recommendations[:12],
    }


# ------------------------------------------------------------------------- planner
def scripted_planner(v: dict[str, Any]) -> dict[str, Any]:
    items = v.get("items") if isinstance(v.get("items"), list) else []
    weak = _titles(v.get("weak_topics"))
    focus: list[str] = []
    for title in weak:
        if title not in focus:
            focus.append(title)
    for item in items:
        if isinstance(item, dict):
            title = _short(item.get("topic_title") or item.get("title") or "", 140)
            if title and title not in focus:
                focus.append(title)
    focus = focus[:6]

    daily = v.get("daily_minutes")
    target = v.get("target_score")
    exam_date = v.get("exam_date")
    parts = ["План составлен по результатам диагностики и текущей карте знаний."]
    if focus:
        parts.append(
            "Сначала закрываем темы с наименьшим освоением: " + "; ".join(focus[:4]) + "."
        )
    if daily:
        parts.append(f"Ориентир по нагрузке — {daily} минут в день.")
    if target:
        parts.append(f"Цель по первичным баллам — {target}.")
    if exam_date:
        parts.append(f"Дата экзамена: {exam_date}.")
    parts.append("После каждой попытки план пересчитывается: освоенные темы закрываются, а ошибки добавляют шаги на повторение.")
    rationale = " ".join(parts)

    notes: list[str] = []
    for item in items[:20]:
        if not isinstance(item, dict):
            continue
        position = item.get("position")
        title = _short(item.get("title") or item.get("topic_title") or "", 160)
        if not title:
            continue
        prefix = f"Шаг {position}: " if position is not None else ""
        notes.append(f"{prefix}{title} — сначала разобрать правило, затем выполнить тренировочные задания.")
    return {"rationale": rationale[:1900], "focus_topics": focus, "item_notes": notes or None}


# ----------------------------------------------------------------------- explainer
def scripted_explainer(v: dict[str, Any]) -> dict[str, Any]:
    concept = str(v.get("concept_explanation") or "").strip()
    topic = _short(v.get("topic_title") or "этой теме", 120)
    next_hint = _short(v.get("next_hint") or "", 600)
    if concept:
        explanation = concept
    else:
        explanation = (
            f"Проверенного краткого объяснения по теме «{topic}» пока нет. "
            "Перечитай условие и вспомни определение или правило из учебника, "
            "которое связывает данные задачи с искомой величиной."
        )
    if next_hint:
        check_question = (
            f"Попробуй применить правило к нашей задаче: {next_hint} "
            "Какой следующий шаг у тебя получится?"
        )
    else:
        check_question = (
            "Какой первый шаг ты сделаешь, опираясь на это правило? "
            "Запиши его и проверь, что он ведёт к искомой величине."
        )
    return {"explanation": explanation, "check_question": check_question, "hint": None}


_ROLE_HANDLERS = {
    "tutor": scripted_tutor,
    "evaluator": scripted_evaluator,
    "diagnostic": scripted_diagnostic,
    "planner": scripted_planner,
    "explainer": scripted_explainer,
}


def _estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 4 + 1)


class ScriptedProvider(LLMProvider):
    """Детерминированный non-production провайдер (только AI_PROVIDER=scripted)."""

    name = "scripted"

    def __init__(self, model: str = SCRIPTED_MODEL) -> None:
        self._model = model

    async def complete(self, request: LLMRequest) -> LLMResponse:
        role = (request.role or "").strip().lower()
        handler = _ROLE_HANDLERS.get(role)
        if handler is None:
            raise AIInvalidResponse(
                "Scripted-провайдер не поддерживает эту роль.",
                detail=f"scripted_unknown_role:{role}",
            )
        variables = request.context.get("variables") if isinstance(request.context, dict) else {}
        if not isinstance(variables, dict):
            variables = {}
        try:
            payload = handler(variables)
            content = json.dumps(payload, ensure_ascii=False)
        except Exception as exc:  # pragma: no cover - защита от неожиданных данных
            raise AIInvalidResponse(
                "Scripted-провайдер не смог построить ответ.",
                detail=f"scripted_error:{type(exc).__name__}",
            ) from exc

        prompt_text = "\n".join(str(m.get("content") or "") for m in request.messages)
        prompt_tokens = _estimate_tokens(prompt_text) + 8 * len(request.messages)
        completion_tokens = _estimate_tokens(content)
        usage = LLMUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            prompt_cache_hit_tokens=0,
            prompt_cache_miss_tokens=prompt_tokens,
        )
        digest = hashlib.sha256(
            (role + "|" + content + "|" + prompt_text[:500]).encode("utf-8")
        ).hexdigest()[:12]
        return LLMResponse(
            content=content,
            usage=usage,
            model=self._model,
            request_id=f"scripted-{digest}",
            finish_reason="stop",
            latency_ms=0,
            provider=self.name,
        )


__all__ = [
    "SCRIPTED_MODEL",
    "ScriptedProvider",
    "scripted_diagnostic",
    "scripted_evaluator",
    "scripted_explainer",
    "scripted_planner",
    "scripted_tutor",
]
