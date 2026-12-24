"""Pydantic-схемы истории действий и работы над ошибками (Extension v2).

Контракт: ``docs/EXTENSION_SPEC.md`` §2.2/§3.

* ``GET /history`` → :class:`HistoryListOut`;
* ``GET /history/{activity_type}/{id}`` → :class:`HistoryDetailOut`
  (единая «широкая» схема: поля зависят от ``activity_type``);
* ``GET /mistakes`` → :class:`MistakeListOut`;
* ``POST /mistakes/{id}/resolve`` → :class:`MistakeOut`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ActivityType = Literal["tutor_session", "task_attempt", "diagnostic"]
MistakeStatus = Literal["open", "resolved"]


class HistoryItem(BaseModel):
    """Краткая карточка записи истории (список)."""

    id: UUID
    activity_type: ActivityType
    # Алиас activity_type для клиентов, которые ждут поле ``type``.
    type: str | None = None
    created_at: datetime
    updated_at: datetime | None = None
    last_activity_at: datetime | None = None

    # Контекст задания/темы
    subject_code: str | None = None
    exam_type: str | None = None
    topic_id: int | None = None
    topic_title: str | None = None
    task_id: UUID | None = None
    task_statement_preview: str | None = None
    statement_preview: str | None = None
    title: str | None = None

    # Итог
    result: str | None = None
    result_label: str | None = None
    is_correct: bool | None = None
    score: float | None = None
    error_type: str | None = None
    status: str | None = None
    mode: str | None = None

    # Метрики
    duration_ms: int | None = None
    attempts_count: int | None = None
    hints_used: int | None = None
    answered_count: int | None = None
    correct_count: int | None = None
    readiness_percent: int | None = None
    summary: str | None = None


class HistoryListOut(BaseModel):
    items: list[HistoryItem] = Field(default_factory=list)
    total: int = 0
    limit: int = 20
    offset: int = 0
    has_more: bool = False
    # Плановая граница истории (effective plan): сколько дней доступно.
    history_days: int = 7
    # True, если часть записей скрыта из-за лимита тарифа history_days.
    history_limited: bool = False
    # ISO-дата, раньше которой записи недоступны (UTC), если лимит применён.
    history_cutoff: datetime | None = None


class HistoryMessageOut(BaseModel):
    """Сообщение тьютора в хронологии."""

    id: UUID
    role: str
    kind: str
    content: str
    hint: str | None = None
    explanation: str | None = None
    next_question: str | None = None
    status: str | None = None
    progress: int | None = None
    sources: list[Any] = Field(default_factory=list)
    evaluation: dict[str, Any] | None = None
    # Алиас evaluation (краткое имя из контракта истории).
    eval: dict[str, Any] | None = None
    verification: dict[str, Any] | None = None
    model: str | None = None
    prompt_version: str | None = None
    provider: str | None = None
    response_time_ms: int | None = None
    task_attempt_id: UUID | None = None
    created_at: datetime


class HistoryAttemptOut(BaseModel):
    """Попытка в истории (включая отменённые rewind — с ``reverted_at``)."""

    id: UUID
    task_id: UUID | None = None
    answer: str | None = None
    reasoning: str | None = None
    normalized_answer: str | None = None
    is_correct: bool | None = None
    score: float | None = None
    error_type: str | None = None
    mode: str | None = None
    source: str | None = None
    feedback: str | None = None
    response_time_ms: int | None = None
    duration_ms: int | None = None
    verification_method: str | None = None
    verification_confidence: float | None = None
    verification: dict[str, Any] | None = None
    reverted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime | None = None


class HistoryTaskOut(BaseModel):
    """Задание в контексте истории (без утечки эталона в список)."""

    id: UUID
    slug: str | None = None
    exam_type: str | None = None
    subject_code: str | None = None
    topic_id: int | None = None
    topic_title: str | None = None
    exam_number: int | None = None
    difficulty: int | None = None
    task_type: str | None = None
    answer_format: str | None = None
    statement: str | None = None
    choices: list[Any] | None = None
    unit: str | None = None
    has_formula: bool | None = None


class DiagnosticAnswerDetailOut(BaseModel):
    """Ответ ученика в диагностике (для detail)."""

    id: UUID | None = None
    position: int | None = None
    task_id: UUID | None = None
    task_statement: str | None = None
    topic_id: int | None = None
    topic_title: str | None = None
    user_answer: str | None = None
    answer: str | None = None
    correct_answer: str | None = None
    is_correct: bool | None = None
    score: float | None = None
    error_type: str | None = None
    response_time_ms: int | None = None
    created_at: datetime | None = None
    solution: str | None = None
    explanation: str | None = None


class HistoryDetailOut(BaseModel):
    """Полная запись истории. Набор полей зависит от ``activity_type``.

    ``extra="allow"`` сохраняет поля, добавляемые Verification Engine
    (``verification``/``verification_result`` и т.п.) без потери данных.
    """

    model_config = ConfigDict(extra="allow")

    activity_type: ActivityType
    id: UUID
    created_at: datetime
    updated_at: datetime | None = None
    last_activity_at: datetime | None = None

    subject_code: str | None = None
    exam_type: str | None = None
    topic_id: int | None = None
    topic_title: str | None = None
    task_id: UUID | None = None
    task_statement: str | None = None
    task: HistoryTaskOut | None = None

    result: str | None = None
    result_label: str | None = None
    is_correct: bool | None = None
    score: float | None = None
    status: str | None = None
    mode: str | None = None
    summary: str | None = None

    duration_ms: int | None = None
    response_time_ms: int | None = None
    attempts_count: int | None = None
    hints_used: int | None = None
    help_level: int | None = None
    progress: int | None = None
    current_step: int | None = None

    # --- tutor_session ---
    messages: list[HistoryMessageOut] = Field(default_factory=list)
    attempts: list[HistoryAttemptOut] = Field(default_factory=list)
    model: str | None = None
    prompt_version: str | None = None
    provider: str | None = None
    verification_status: str | None = None
    verification: dict[str, Any] | None = None

    # --- общие поля эталона / разбора (task_attempt и tutor_session) ---
    answer: str | None = None
    reasoning: str | None = None
    normalized_answer: str | None = None
    error_type: str | None = None
    source: str | None = None
    feedback: str | None = None
    reverted_at: datetime | None = None
    correct_answer: str | None = None
    reference_answer: str | None = None
    solution: str | None = None
    concept_explanation: str | None = None
    hint_ladder: list[str] = Field(default_factory=list)
    criteria: dict[str, Any] | None = None
    sources: list[Any] = Field(default_factory=list)
    task_source: dict[str, Any] | None = None
    verification_method: str | None = None
    verification_confidence: float | None = None
    verification_result: dict[str, Any] | None = None

    # --- diagnostic ---
    total_questions: int | None = None
    answered_count: int | None = None
    correct_count: int | None = None
    time_limit_seconds: int | None = None
    ability_estimate: float | None = None
    readiness_percent: int | None = None
    readiness_level: str | None = None
    overall_level: str | None = None
    confidence: str | None = None
    confidence_score: float | None = None
    stop_reason: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    answers: list[DiagnosticAnswerDetailOut] = Field(default_factory=list)
    diagnostic_result: dict[str, Any] | None = None
    critical_gaps: list[Any] = Field(default_factory=list)
    plan_id: UUID | None = None


class MistakeOut(BaseModel):
    """Ошибка из ``user_mistakes`` + контекст задания и рекомендация."""

    id: UUID
    task_id: UUID
    topic_id: int | None = None
    topic_title: str | None = None
    subject_code: str | None = None
    task_statement_preview: str | None = None
    statement_preview: str | None = None
    error_type: str | None = None
    wrong_count: int = 0
    attempts_count: int = 0
    last_attempt_at: datetime | None = None
    last_wrong_at: datetime | None = None
    status: MistakeStatus = "open"
    resolved_at: datetime | None = None
    recommended_action: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class MistakeListOut(BaseModel):
    items: list[MistakeOut] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False
    open_count: int = 0
    resolved_count: int = 0
    generated_at: datetime | None = None


__all__ = [
    "ActivityType",
    "DiagnosticAnswerDetailOut",
    "HistoryAttemptOut",
    "HistoryDetailOut",
    "HistoryItem",
    "HistoryListOut",
    "HistoryMessageOut",
    "HistoryTaskOut",
    "MistakeListOut",
    "MistakeOut",
    "MistakeStatus",
]
