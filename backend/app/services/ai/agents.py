"""Роли-агенты поверх единого ``AIService`` (не отдельные сервисы/процессы).

* ``TutorAgent`` — сократический ход тьютора (welcome / после ответа / разбор);
* ``EvaluatorAgent`` — классификация ошибки; НЕ может поднять неверный ответ;
* ``DiagnosticAgent`` — нарратив результата диагностики;
* ``PlannerAgent`` — rationale/акценты плана (структуру строит backend-core);
* ``ExplainerAgent`` — объяснение концепции без финального ответа.

Каждый агент: собирает переменные промпта, выбирает Pydantic-схему,
вызывает ``AIService.complete_structured`` и применяет серверные guard-ы.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app.services.ai.context import TaskContext
from app.services.ai.guards import (
    leaks_answer,
    safe_evaluator_feedback,
)
from app.services.ai.providers.base import LLMUsage
from app.services.ai.schemas import (
    DiagnosticSummary,
    EvaluatorResult,
    ExplainerResponse,
    PlanNarrative,
    TutorTurn,
)
from app.services.ai.service import (
    AIResultMeta,
    AIService,
    StructuredCompletion,
    get_ai_service,
)

logger = logging.getLogger("app.ai.agents")


def sanitize_untrusted(text: Any, *, limit: int = 1500) -> str:
    """Готовит недоверенный текст для вставки в промпт.

    Убирает управляющие символы, экранирует угловые скобки (чтобы нельзя было
    закрыть тег <student_answer>/<untrusted_source> и «выйти» из данных),
    ограничивает длину.
    """
    raw = str(text or "")
    raw = "".join(
        ch for ch in raw if ch in "\n\t" or ord(ch) >= 32
    )
    raw = raw.replace("<", "‹").replace(">", "›")
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = raw.strip()
    if len(raw) > limit:
        raw = raw[: limit - 1].rstrip() + "…"
    return raw


def format_history(messages: list[dict[str, str]], *, limit: int = 16) -> str:
    """Последние ``limit`` сообщений в виде недоверенного блока диалога."""
    if not messages:
        return "нет предыдущих сообщений"
    lines: list[str] = []
    for msg in messages[-limit:]:
        role = "ученик" if msg.get("role") == "user" else "тьютор"
        content = sanitize_untrusted(msg.get("content"), limit=700)
        if content:
            lines.append(f"[{role}] {content}")
    if not lines:
        return "нет предыдущих сообщений"
    return "<student_dialogue>\n" + "\n".join(lines) + "\n</student_dialogue>"


def _mode_label(mode: str) -> str:
    if mode == "practice":
        return "practice — практика: короткие ответы, не более 1 подсказки и 1 объяснения за сессию; разбор после 3-й ошибки"
    return "learning — обучение: подсказки по одной, разбор после 3 неудачных попыток"


def _task_vars(task: TaskContext) -> dict[str, Any]:
    criteria = task.criteria
    try:
        criteria_block = (
            json.dumps(criteria, ensure_ascii=False, indent=1)
            if criteria not in (None, "", {})
            else "нет"
        )
    except (TypeError, ValueError):
        criteria_block = "нет"
    return {
        "topic_title": task.topic_title or "не указана",
        "task_statement": task.statement,
        "task_type": task.task_type,
        "answer_format": task.answer_format,
        "unit": task.unit or "нет",
        "correct_answer": task.correct_answer or "не указан",
        "criteria_block": criteria_block,
        "concept_note": task.concept_explanation or "нет проверенного примечания",
        "concept_explanation": task.concept_explanation or "нет проверенного примечания",
    }


def _synthetic_meta(role: str, provider: str = "deterministic", model: str = "deterministic-checker") -> AIResultMeta:
    return AIResultMeta(
        role=role,
        provider=provider,
        model=model,
        request_id=None,
        usage=LLMUsage(),
        estimated_cost_usd=0.0,
        latency_ms=0,
        prompt_version="deterministic",
        prompt_fingerprint="deterministic",
        json_attempts=0,
        finish_reason=None,
    )


# =========================================================================== tutor
class TutorAgent:
    """Сократический тьютор. ``sources`` формирует только сервер из RAG."""

    def __init__(self, ai_service: AIService | None = None) -> None:
        self._ai = ai_service

    def _service(self) -> AIService:
        return self._ai or get_ai_service()

    async def welcome(
        self,
        *,
        task: TaskContext,
        mode: str,
        rag_block: str,
        profile_line: str = "не заполнен",
        weak_topics_line: str = "нет данных",
        history_block: str = "",
        user_id: Any | None = None,
        tutor_session_id: Any | None = None,
    ) -> StructuredCompletion[TutorTurn]:
        scenario = (
            "Сейчас ПЕРВЫЙ ход (welcome). Поздоровайся (1–2 предложения), назови тему "
            "и задай первый наводящий вопрос по условию. НЕ давай стратегию/план решения, "
            "не перечисляй шаги и не раскрывай ответ. Поля: message — приветствие + вопрос; "
            "hint=null; explanation=null; next_question — твой наводящий вопрос; "
            "step_goal — короткая цель шага; evaluation=null; status=\"in_progress\"; progress=10."
        )
        if mode == "practice":
            scenario += (
                " В practice приветствие короче (1–2 коротких предложения), без плана решения: "
                "просто предложи прочитать условие и сделать первый шаг."
            )
        variables: dict[str, Any] = {
            **_task_vars(task),
            "mode_label": _mode_label(mode),
            "mode": mode,
            "attempt_count": 0,
            "threshold": 3,
            "hints_used": 0,
            "help_level": 0,
            "required_status": "in_progress",
            "required_progress": 10,
            "scenario_block": scenario,
            "evaluation": None,
            "evaluation_json": "null",
            "student_answer_block": "нет (приветствие)",
            "next_hint_block": "на приветствии подсказка из лестницы не выдаётся — задай свой наводящий вопрос по условию",
            "solution_block": "не разрешён: решения и эталона в ответе быть не должно",
            "profile_line": profile_line or "не заполнен",
            "weak_topics_line": weak_topics_line or "нет данных",
            "history_block": history_block or "нет предыдущих сообщений",
            "rag_block": rag_block,
            "is_welcome": True,
            "is_correct": False,
            "is_wrong": False,
            "practice_offer_solution": False,
            "student_answer": "",
            "next_hint": None,
            "solution": None,
        }
        return await self._service().complete_structured(
            "tutor",
            TutorTurn,
            variables,
            user_id=user_id,
            tutor_session_id=tutor_session_id,
        )

    async def respond(
        self,
        *,
        task: TaskContext,
        mode: str,
        evaluation: EvaluatorResult,
        student_answer: str,
        attempt_count: int,
        threshold: int,
        hints_used: int,
        help_level: int,
        required_status: str,
        required_progress: int,
        next_hint: str | None,
        allowed_to_show_solution: bool,
        practice_offer_solution: bool = False,
        rag_block: str,
        profile_line: str = "не заполнен",
        weak_topics_line: str = "нет данных",
        history_block: str = "",
        user_id: Any | None = None,
        tutor_session_id: Any | None = None,
    ) -> StructuredCompletion[TutorTurn]:
        is_correct = bool(evaluation.is_correct) or required_status == "solved"
        if is_correct:
            required_status = "solved"
            scenario = (
                "Ученик дал ВЕРНЫЙ ответ (подтверждено детерминированным чекером). "
                "Подтверди («Верно!»), кратко объясни, почему ответ верен (эталон можно назвать, "
                "можно опереться на проверенное решение ниже), дай короткий вывод. "
                "status=\"solved\", progress=100, hint=null, next_question=null; "
                "explanation — 1–2 предложения с сутью проверки. Не придумывай новых фактов."
            )
            solution_block = (
                "разрешён (ответ верный): полное проверенное решение — "
                + (task.solution or "не приведено")
            )
            next_hint_block = "не требуется: задача решена"
            next_hint_value: str | None = None
        elif required_status == "solution_shown" or allowed_to_show_solution:
            required_status = "solution_shown"
            scenario = (
                f"Порог исчерпан: это {attempt_count}-я неудачная содержательная попытка, "
                "разбор РАЗРЕШЁН. Обязательно покажи ПОДРОБНОЕ решение из блока «РАЗРЕШЁННЫЙ РАЗБОР» "
                "(дословно или близко к тексту, не сокращая до одной подсказки) и назови итоговый ответ. "
                "message = короткое вступление + полное решение + итоговый ответ; "
                "explanation = ключевая идея/метод (1–2 предложения); hint=null; "
                "next_question = короткий совет, что сделать после разбора; "
                "status=\"solution_shown\", progress=100, evaluation=null."
            )
            solution_block = (
                "РАЗРЕШЁН (порог исчерпан):\n"
                + (task.solution or "проверенное решение не приведено")
                + "\n\nЭталонный ответ: "
                + (task.correct_answer or "не указан")
            )
            next_hint_block = "не требуется: показываем полный разбор"
            next_hint_value = None
        else:
            required_status = "in_progress"
            if mode == "practice" and practice_offer_solution:
                scenario = (
                    f"Это {attempt_count}-я ошибка в practice; порог разбора ({threshold}) ещё НЕ достигнут. "
                    "Показывать решение и эталонный ответ ЗАПРЕЩЕНО. Кратко (1–2 предложения) назови суть "
                    "затруднения по evaluation.feedback и предложи на выбор: разобрать решение или перейти "
                    "к другому заданию. Не давай длинную стратегию. hint=null; "
                    "next_question — короткий вопрос о выборе/следующем шаге; "
                    "status=\"in_progress\", progress="
                    + str(required_progress)
                    + ", evaluation=null."
                )
            elif mode == "practice":
                scenario = (
                    f"Ученик ошибся; это содержательная попытка №{attempt_count} из {threshold} до разбора. "
                    "Разбор и эталонный ответ ЗАПРЕЩЕНЫ. Ответь КРАТКО (1–2 предложения): назови суть "
                    "затруднения по evaluation.feedback и задай ОДИН короткий наводящий вопрос по условию. "
                    "hint=null (в practice подсказка из лестницы не выдаётся); "
                    "next_question — твой вопрос; "
                    "status=\"in_progress\", progress="
                    + str(required_progress)
                    + ", evaluation=null. Не показывай правильный ответ ни в одном поле."
                )
            else:
                scenario = (
                    f"Ученик ошибся; это содержательная попытка №{attempt_count} из {threshold} до разбора. "
                    "Разбор и эталонный ответ ЗАПРЕЩЕНЫ. 1) В message коротко и доброжелательно назови "
                    "суть затруднения по evaluation.feedback (не раскрывая ответ и не пересказывая решение), "
                    "затем дай ОДНУ подсказку или задай ОДИН наводящий вопрос. 2) Если в блоке "
                    "«СЛЕДУЮЩАЯ РАЗРЕШЁННАЯ ПОДСКАЗКА» есть текст — используй его как основу, верни этот "
                    "текст (или его точную суть) в поле hint и подведи к нему в message; не придумывай "
                    "вместо неё другой факт. Если подсказки нет — hint=null и задай свой вопрос по условию. "
                    "3) Не показывай правильный ответ ни в message, ни в hint, ни в explanation, ни в "
                    "next_question. status=\"in_progress\", progress="
                    + str(required_progress)
                    + ", evaluation=null."
                )
            solution_block = "не разрешён: решения и эталонного ответа в ответе быть не должно"
            if mode == "learning" and next_hint:
                next_hint_block = (
                    "используй как основу для hint/message (это следующая ступень лестницы; "
                    "верни её в hint): " + next_hint
                )
                next_hint_value = next_hint
            else:
                next_hint_block = (
                    "нет: подсказка из лестницы на этом ходе не выдаётся — задай свой короткий "
                    "наводящий вопрос по условию"
                )
                next_hint_value = None

        eval_json = (
            json.dumps(evaluation.model_dump(), ensure_ascii=False, indent=1)
            if evaluation is not None
            else "null"
        )
        variables: dict[str, Any] = {
            **_task_vars(task),
            "mode_label": _mode_label(mode),
            "mode": mode,
            "attempt_count": attempt_count,
            "threshold": threshold,
            "hints_used": hints_used,
            "help_level": help_level,
            "required_status": required_status,
            "required_progress": required_progress,
            "scenario_block": scenario,
            "evaluation": evaluation.model_dump() if evaluation is not None else None,
            "evaluation_json": eval_json,
            "student_answer_block": sanitize_untrusted(student_answer, limit=1000) or "нет",
            "next_hint_block": next_hint_block,
            "solution_block": solution_block,
            "profile_line": profile_line or "не заполнен",
            "weak_topics_line": weak_topics_line or "нет данных",
            "history_block": history_block or "нет предыдущих сообщений",
            "rag_block": rag_block,
            "is_welcome": False,
            "is_correct": bool(is_correct),
            "is_wrong": not is_correct,
            "practice_offer_solution": bool(practice_offer_solution),
            "student_answer": student_answer,
            "next_hint": next_hint_value,
            "solution": (task.solution if required_status in {"solved", "solution_shown"} else None),
        }
        return await self._service().complete_structured(
            "tutor",
            TutorTurn,
            variables,
            user_id=user_id,
            tutor_session_id=tutor_session_id,
        )


# ======================================================================= evaluator
class EvaluatorAgent:
    """Проверка ответа: детерминированный чекер авторитетен, AI — классификатор."""

    def __init__(self, ai_service: AIService | None = None) -> None:
        self._ai = ai_service

    def _service(self) -> AIService:
        return self._ai or get_ai_service()

    async def evaluate(
        self,
        *,
        task: TaskContext,
        student_answer: str,
        deterministic: dict[str, Any],
        attempt_number: int = 1,
        mode: str = "learning",
        user_id: Any | None = None,
        tutor_session_id: Any | None = None,
    ) -> StructuredCompletion[EvaluatorResult]:
        det_correct = bool(deterministic.get("is_correct"))
        det_feedback = str(deterministic.get("feedback") or "").strip()

        # Верный ответ не отправляем в LLM: подтверждение детерминированного
        # чекера — это уже EvaluatorResult. Экономия и отсутствие риска.
        if det_correct:
            feedback = det_feedback or "Верно! Ответ совпадает с эталоном."
            if leaks_answer(feedback, task):
                # Верный ответ раскрывать можно (сессия завершается), но
                # feedback не должен содержать случайный мусор; оставляем
                # каноническую формулировку.
                feedback = "Верно! Ответ совпадает с эталоном."
            result = EvaluatorResult(
                is_correct=True,
                score=1.0,
                error_type=None,
                feedback=feedback,
                detected_step=None,
                confidence=1.0,
            )
            return StructuredCompletion(
                data=result, meta=_synthetic_meta("evaluator", "deterministic", "deterministic-checker")
            )

        det_block = {
            "is_correct": False,
            "score": float(deterministic.get("score") or 0.0),
            "feedback": det_feedback,
            "error_type": deterministic.get("error_type"),
            "normalized_answer": deterministic.get("normalized_answer"),
            "correct_answer": deterministic.get("correct_answer") or task.correct_answer,
        }
        variables: dict[str, Any] = {
            **_task_vars(task),
            "solution_block": task.solution or "не приведено",
            "deterministic_block": json.dumps(det_block, ensure_ascii=False, indent=1),
            "deterministic": det_block,
            "mode": mode,
            "attempt_number": attempt_number,
            "student_answer": sanitize_untrusted(student_answer, limit=1200),
            "correct_answer": task.correct_answer,
            "answer_format": task.answer_format,
            "task_statement": task.statement,
        }
        completion = await self._service().complete_structured(
            "evaluator",
            EvaluatorResult,
            variables,
            user_id=user_id,
            tutor_session_id=tutor_session_id,
        )
        result = completion.data

        # Guard №1: детерминированный чекер сказал «неверно» → AI не может
        # поднять ответ до верного.
        if result.is_correct:
            logger.warning(
                "EvaluatorAgent: AI attempted to mark a non-canonical answer correct; guard overrode"
            )
            safe_feedback = safe_evaluator_feedback(task, False, "unknown", None)
            guarded = EvaluatorResult(
                is_correct=False,
                score=0.25,
                error_type="unknown",
                feedback=safe_feedback,
                detected_step=sanitize_untrusted(result.detected_step, limit=200) or None,
                confidence=min(0.5, float(result.confidence or 0.0)),
            )
        else:
            error_type = result.error_type or "unknown"
            feedback = safe_evaluator_feedback(task, False, error_type, result.feedback)
            guarded = EvaluatorResult(
                is_correct=False,
                score=min(0.49, max(0.0, float(result.score))),
                error_type=error_type,
                feedback=feedback,
                detected_step=sanitize_untrusted(result.detected_step, limit=200) or None,
                confidence=min(1.0, max(0.0, float(result.confidence))),
            )
        return StructuredCompletion(data=guarded, meta=completion.meta)


# ====================================================================== diagnostic
class DiagnosticAgent:
    """Нарратив результата диагностики (числа/готовность уже посчитаны)."""

    def __init__(self, ai_service: AIService | None = None) -> None:
        self._ai = ai_service

    def _service(self) -> AIService:
        return self._ai or get_ai_service()

    @staticmethod
    def _variables(context: dict[str, Any]) -> dict[str, Any]:
        strengths = context.get("strengths") or []
        weaknesses = context.get("weaknesses") or []
        gaps = context.get("gaps") or []
        return {
            "exam_type": context.get("exam_type", "oge"),
            "subject_code": context.get("subject_code", "math"),
            "correct_count": context.get("correct_count", 0),
            "answered_count": context.get("answered_count", 0),
            "ability_estimate": context.get("ability_estimate"),
            "readiness_percent": context.get("readiness_percent"),
            "readiness_level": context.get("readiness_level"),
            "basis": context.get("basis") or "не передано",
            "strengths": strengths,
            "weaknesses": weaknesses,
            "gaps": gaps,
            "strengths_json": json.dumps(strengths, ensure_ascii=False, indent=1),
            "weaknesses_json": json.dumps(weaknesses, ensure_ascii=False, indent=1),
            "gaps_json": json.dumps(gaps, ensure_ascii=False, indent=1),
        }

    async def summarize(
        self, context: dict[str, Any], *, user_id: Any | None = None
    ) -> StructuredCompletion[DiagnosticSummary]:
        return await self._service().complete_structured(
            "diagnostic",
            DiagnosticSummary,
            self._variables(context),
            user_id=user_id,
        )


# ========================================================================= planner
class PlannerAgent:
    """Rationale/акценты плана. Состав, порядок и часы плана не меняет."""

    def __init__(self, ai_service: AIService | None = None) -> None:
        self._ai = ai_service

    def _service(self) -> AIService:
        return self._ai or get_ai_service()

    @staticmethod
    def _variables(context: dict[str, Any]) -> dict[str, Any]:
        items = context.get("items") or []
        weak_topics = context.get("weak_topics") or []
        return {
            "exam_type": context.get("exam_type", "oge"),
            "subject_code": context.get("subject_code", "math"),
            "target_score": context.get("target_score"),
            "exam_date": context.get("exam_date") or "не задана",
            "daily_minutes": context.get("daily_minutes"),
            "items": items,
            "weak_topics": weak_topics,
            "items_json": json.dumps(items, ensure_ascii=False, indent=1),
            "weak_topics_json": json.dumps(weak_topics, ensure_ascii=False, indent=1),
        }

    async def narrative(
        self, context: dict[str, Any], *, user_id: Any | None = None
    ) -> StructuredCompletion[PlanNarrative]:
        return await self._service().complete_structured(
            "planner",
            PlanNarrative,
            self._variables(context),
            user_id=user_id,
        )


# ======================================================================= explainer
def fallback_explainer(
    task: TaskContext, *, next_hint: str | None = None, mode: str = "learning"
) -> ExplainerResponse:
    """Детерминированный fallback: только проверенный concept_explanation."""
    concept = (task.concept_explanation or "").strip()
    if not concept:
        concept = (
            "Проверенного краткого объяснения по этой теме пока нет. "
            "Перечитай условие и вспомни определение или правило из учебника, "
            "которое связывает данные задачи с искомой величиной."
        )
    if next_hint:
        check_question = (
            "Попробуй применить правило к нашей задаче: "
            f"{next_hint} Какой следующий шаг у тебя получится?"
        )
    else:
        check_question = (
            "Какой первый шаг ты сделаешь, опираясь на это правило? "
            "Запиши его и проверь, что он ведёт к искомой величине."
        )
    return ExplainerResponse(
        explanation=concept[:3900],
        check_question=check_question[:950],
        hint=None,
    )


class ExplainerAgent:
    """Объяснение концепции без финального ответа + проверочный вопрос."""

    def __init__(self, ai_service: AIService | None = None) -> None:
        self._ai = ai_service

    def _service(self) -> AIService:
        return self._ai or get_ai_service()

    async def explain(
        self,
        *,
        task: TaskContext,
        mode: str = "learning",
        next_hint: str | None = None,
        rag_block: str,
        history_block: str = "",
        user_id: Any | None = None,
        tutor_session_id: Any | None = None,
    ) -> StructuredCompletion[ExplainerResponse]:
        variables: dict[str, Any] = {
            "mode_label": _mode_label(mode),
            "mode": mode,
            "topic_title": task.topic_title or "не указана",
            "task_statement": task.statement,
            "task_type": task.task_type,
            "answer_format": task.answer_format,
            "concept_explanation": task.concept_explanation
            or "проверенного методического примечания нет",
            "next_hint_block": (
                "можно опереться как на подсказку (без финального ответа): " + next_hint
                if next_hint
                else "нет"
            ),
            "history_block": history_block or "нет предыдущих сообщений",
            "rag_block": rag_block,
        }
        completion = await self._service().complete_structured(
            "explainer",
            ExplainerResponse,
            variables,
            user_id=user_id,
            tutor_session_id=tutor_session_id,
        )
        result = completion.data
        leaked = any(
            leaks_answer(value, task)
            for value in (result.explanation, result.check_question, result.hint)
        )
        if leaked:
            logger.warning(
                "ExplainerAgent: answer leak detected; using verified concept fallback"
            )
            fallback = fallback_explainer(task, next_hint=next_hint, mode=mode)
            return StructuredCompletion(data=fallback, meta=completion.meta)
        return completion


__all__ = [
    "DiagnosticAgent",
    "EvaluatorAgent",
    "ExplainerAgent",
    "PlannerAgent",
    "TutorAgent",
    "fallback_explainer",
    "format_history",
    "sanitize_untrusted",
]
