"""Схемы прогресса и статистики."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field


class ProgressSummary(BaseModel):
    tasks_solved: int
    attempts_count: int
    correct_attempts: int
    accuracy_percent: float
    study_minutes: int
    streak_days: int
    topics_assessed: int
    topics_total: int


class ExamReadiness(BaseModel):
    status: str
    percent: int | None = None
    level: str | None = None
    confidence: str
    data_points: int
    min_data_points: int
    topics_covered: int
    min_topics: int
    diagnostic_completed: bool
    basis: str
    disclaimer: str


class ProgressTopic(BaseModel):
    topic_id: int
    title: str
    mastery_percent: int
    mastery: float
    confidence: float
    attempts: int
    correct: int
    status: str


class DynamicsPoint(BaseModel):
    date: date
    attempts: int
    correct: int
    accuracy_percent: float


class RecentAttempt(BaseModel):
    id: UUID
    task_id: UUID
    task_statement_preview: str
    topic_title: str
    is_correct: bool
    mode: str | None = None
    created_at: datetime


class PlanProgress(BaseModel):
    completed_items: int = 0
    total_items: int = 0
    percent: int = 0


class ProgressOut(BaseModel):
    generated_at: datetime
    summary: ProgressSummary
    exam_readiness: ExamReadiness
    topics: list[ProgressTopic] = Field(default_factory=list)
    weak_topics: list[ProgressTopic] = Field(default_factory=list)
    dynamics: list[DynamicsPoint] = Field(default_factory=list)
    recent_attempts: list[RecentAttempt] = Field(default_factory=list)
    plan_progress: PlanProgress = Field(default_factory=PlanProgress)


__all__ = [
    "DynamicsPoint",
    "ExamReadiness",
    "PlanProgress",
    "ProgressOut",
    "ProgressSummary",
    "ProgressTopic",
    "RecentAttempt",
]
