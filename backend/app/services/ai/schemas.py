"""Pydantic-схемы структурированных ответов LLM.

Эти схемы — контракт между промптом, валидацией и бизнес-логикой.
Модель обязана вернуть JSON, проходящий соответствующую схему; иначе
``AIService`` делает ограниченный повтор, а затем бросает
``AIInvalidResponse``.

Серверные инварианты (не доверяем модели):
* ``TutorTurn.status``/``progress`` переопределяются сервером по состоянию
  сессии (см. ``app/services/tutor/state.py``);
* ``TutorTurn.sources`` в схеме отсутствует — источники формируются только
  сервером из RAG-метаданных;
* ``EvaluatorResult.is_correct`` не может «поднять» неверный ответ:
  детерминированный чекер авторитетен (см. ``agents.EvaluatorAgent``);
* ответы Evaluator/Tutor/Explainer проходят answer-leak guard.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ErrorType = Literal[
    "concept",
    "calculation",
    "formula",
    "logic",
    "inattention",
    "incomplete",
    "unknown",
]
TutorStatus = Literal["in_progress", "solved", "solution_shown"]


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class EvaluatorResult(BaseModel):
    """Результат проверки ответа/рассуждения ученика.

    ``is_correct`` в реальном потоке тьютора всегда совпадает с
    детерминированным чекером; EvaluatorAgent классифицирует ошибку и даёт
    обратную связь. Для самостоятельных попыток (exam) эта схема не
    используется.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    is_correct: bool
    score: float = Field(ge=0.0, le=1.0)
    error_type: ErrorType | None = None
    feedback: str = Field(min_length=1, max_length=800)
    detected_step: str | None = Field(default=None, max_length=400)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)

    @field_validator("detected_step", mode="after")
    @classmethod
    def _strip_step(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @model_validator(mode="after")
    def _normalize_consistency(self) -> "EvaluatorResult":
        if self.is_correct:
            # Верный ответ не может быть частично верным и не имеет типа ошибки.
            self.error_type = None
            self.score = 1.0
        else:
            if self.error_type is None:
                self.error_type = "unknown"
            # Неверный ответ не может иметь score=1.0; допускаем частичный
            # прогресс вплоть до 0.99 (обычно EvaluatorAgent ограничивает 0.49).
            if self.score >= 1.0:
                self.score = 0.99
        return self


class TutorTurn(BaseModel):
    """Один ход тьютора (welcome / ответ на сообщение / разбор)."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=6000)
    hint: str | None = Field(default=None, max_length=1500)
    explanation: str | None = Field(default=None, max_length=6000)
    next_question: str | None = Field(default=None, max_length=1200)
    status: TutorStatus
    progress: int = Field(ge=0, le=100)
    step_goal: str | None = Field(default=None, max_length=400)
    evaluation: EvaluatorResult | None = None

    @field_validator("hint", "explanation", "next_question", "step_goal", mode="after")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class GapRecommendation(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    topic: str = Field(min_length=1, max_length=200)
    recommendation: str = Field(min_length=1, max_length=600)


class DiagnosticSummary(BaseModel):
    """Нарративная часть результата диагностики (без чисел/баллов)."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    summary: str = Field(min_length=1, max_length=2000)
    strengths: list[str] = Field(default_factory=list, max_length=12)
    weaknesses: list[str] = Field(default_factory=list, max_length=12)
    gap_recommendations: list[GapRecommendation] = Field(default_factory=list, max_length=12)

    @field_validator("strengths", "weaknesses", mode="after")
    @classmethod
    def _clean_lists(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in values:
            item = (item or "").strip()[:200]
            if item:
                cleaned.append(item)
        return cleaned[:12]


class PlanNarrative(BaseModel):
    """Нарратив плана: rationale/акценты. Структуру плана строит backend-core."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    rationale: str = Field(min_length=1, max_length=2000)
    focus_topics: list[str] = Field(default_factory=list, max_length=12)
    item_notes: list[str] | None = Field(default=None, max_length=20)

    @field_validator("focus_topics", mode="after")
    @classmethod
    def _clean_focus(cls, values: list[str]) -> list[str]:
        return [v.strip()[:200] for v in values if v and v.strip()][:12]

    @field_validator("item_notes", mode="after")
    @classmethod
    def _clean_notes(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        cleaned = [v.strip()[:400] for v in values if v and v.strip()]
        return cleaned or None


class ExplainerResponse(BaseModel):
    """Объяснение концепции без финального ответа + проверочный вопрос."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    explanation: str = Field(min_length=1, max_length=4000)
    check_question: str = Field(min_length=1, max_length=1000)
    hint: str | None = Field(default=None, max_length=1000)

    @field_validator("hint", mode="after")
    @classmethod
    def _strip_hint(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


__all__ = [
    "DiagnosticSummary",
    "ErrorType",
    "EvaluatorResult",
    "ExplainerResponse",
    "GapRecommendation",
    "PlanNarrative",
    "TutorStatus",
    "TutorTurn",
]
