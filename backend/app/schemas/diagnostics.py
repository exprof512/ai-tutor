"""Схемы адаптивной диагностики."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.catalog import ChoiceOut, TopicBrief


class DiagnosticStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exam_type: Literal["oge", "ege"] | None = None
    subject_code: str | None = Field(default=None, min_length=1, max_length=32)

    def normalized_subject_code(self) -> str | None:
        if self.subject_code is None:
            return None
        return self.subject_code.strip().lower()


class DiagnosticSkillRef(BaseModel):
    """Краткая ссылка на навык в вопросе диагностики."""

    id: int
    code: str
    title: str


class DiagnosticQuestion(BaseModel):
    index: int
    total: int
    task_id: UUID
    topic: TopicBrief
    exam_number: int
    difficulty: int
    task_type: str
    answer_format: str
    statement: str
    choices: list[ChoiceOut] | None = None
    unit: str | None = None
    # v2: навык, к которому относится задание, и объяснение выбора (без эталона).
    skill: DiagnosticSkillRef | None = None
    selection_strategy: str | None = None
    selection_reason: str | None = None


class DiagnosticTopicResult(BaseModel):
    topic_id: int
    title: str
    mastery: float
    confidence: float
    attempts: int
    correct: int
    status: str


class DiagnosticGap(BaseModel):
    topic_id: int
    title: str
    mastery: float
    error_types: list[str] = Field(default_factory=list)
    recommendation: str


class DiagnosticSkillResult(BaseModel):
    """Навык в результате диагностики (mastery/confidence/status)."""

    skill_id: int
    skill_code: str
    title: str
    topic_id: int | None = None
    topic_title: str = ""
    mastery: float
    confidence: float
    attempts: int
    correct: int
    status: str
    is_prerequisite: bool = False
    prerequisites: list[str] = Field(default_factory=list)


class DiagnosticCriticalGap(BaseModel):
    """Критический пробел: слабый навык или неосвоенный prerequisite."""

    skill_id: int
    skill_code: str
    title: str
    topic_id: int | None = None
    topic_title: str = ""
    mastery: float
    confidence: float
    recommendation: str


class RecommendedTopic(BaseModel):
    """Тема в рекомендуемом порядке изучения."""

    topic_id: int
    title: str
    mastery: float
    priority: int
    estimated_minutes: int


class DiagnosticReadiness(BaseModel):
    """Готовность по текущим данным (не прогноз балла).

    ``status='insufficient_data'`` — ответов слишком мало для вывода
    (percent/level = None); при этом legacy-поля ``readiness_percent`` /
    ``readiness_level`` в DiagnosticResult остаются заполненными для
    обратной совместимости.
    """

    status: str = "available"
    percent: int | None = None
    level: str | None = None
    confidence: str = "low"


class DiagnosticResult(BaseModel):
    session_id: UUID
    exam_type: str
    subject_code: str
    completed_at: datetime
    answered_count: int
    correct_count: int
    ability_estimate: float
    readiness_percent: int
    readiness_level: str
    confidence: str
    summary: str
    basis: str
    topics: list[DiagnosticTopicResult] = Field(default_factory=list)
    strengths: list[DiagnosticTopicResult] = Field(default_factory=list)
    weaknesses: list[DiagnosticTopicResult] = Field(default_factory=list)
    gaps: list[DiagnosticGap] = Field(default_factory=list)
    plan_id: UUID | None = None
    # --- v2: адаптивный движок навыков -----------------------------------
    overall_level: str = "low"
    critical_gaps: list[DiagnosticCriticalGap] = Field(default_factory=list)
    skills: list[DiagnosticSkillResult] = Field(default_factory=list)
    recommended_topic_order: list[RecommendedTopic] = Field(default_factory=list)
    recommended_sessions_per_week: int = 3
    stop_reason: str | None = None
    confidence_label: str = "низкая"
    readiness: DiagnosticReadiness | None = None


class DiagnosticState(BaseModel):
    id: UUID
    status: str
    exam_type: str
    subject_code: str
    total_questions: int
    answered_count: int
    time_limit_seconds: int
    remaining_seconds: int
    progress_percent: int
    current_question: DiagnosticQuestion | None = None
    result: DiagnosticResult | None = None
    stop_reason: str | None = None
    confidence: float | None = None


class DiagnosticAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    answer: str = Field(min_length=1, max_length=1000)
    response_time_ms: int | None = Field(default=None, ge=0, le=3_600_000)


class DiagnosticAnswerResponse(BaseModel):
    accepted: bool = True
    answered_count: int
    total_questions: int
    progress_percent: int
    status: str
    next_question: DiagnosticQuestion | None = None
    result: DiagnosticResult | None = None
    stop_reason: str | None = None
    confidence: float | None = None


__all__ = [
    "DiagnosticAnswerRequest",
    "DiagnosticAnswerResponse",
    "DiagnosticCriticalGap",
    "DiagnosticGap",
    "DiagnosticQuestion",
    "DiagnosticReadiness",
    "DiagnosticResult",
    "DiagnosticSkillRef",
    "DiagnosticSkillResult",
    "DiagnosticStartRequest",
    "DiagnosticState",
    "DiagnosticTopicResult",
    "RecommendedTopic",
]
