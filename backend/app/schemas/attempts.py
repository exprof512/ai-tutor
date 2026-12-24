"""Схемы самостоятельной сдачи ответа."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.catalog import CriteriaOut


class AttemptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=1000)
    # Для заданий с развёрнутым ответом: решение/рассуждение не проверяется
    # автоматически, но сохраняется в истории; answer — итоговый ответ.
    reasoning: str | None = Field(default=None, max_length=4000)
    mode: Literal["learning", "practice", "exam"]
    response_time_ms: int | None = Field(default=None, ge=0, le=3_600_000)


class TopicMasteryOut(BaseModel):
    topic_id: int
    mastery: float
    confidence: float
    status: str


class AttemptProgressOut(BaseModel):
    tasks_solved: int
    attempts_count: int
    accuracy_percent: float


class AttemptResult(BaseModel):
    attempt_id: UUID
    task_id: UUID
    is_correct: bool
    score: float
    feedback: str
    error_type: str | None = None
    correct_answer: str
    solution: str
    criteria: CriteriaOut | None = None
    topic_mastery: TopicMasteryOut | None = None
    plan_updated: bool = False
    progress: AttemptProgressOut
    reasoning: str | None = None
    # Extension v2: стандартизированный результат Verification Engine.
    verification: dict[str, Any] | None = None


__all__ = ["AttemptCreate", "AttemptProgressOut", "AttemptResult", "TopicMasteryOut"]
