"""Схемы индивидуального плана."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.catalog import TopicBrief


class StudyPlanItemOut(BaseModel):
    id: UUID
    position: int
    topic: TopicBrief
    title: str
    description: str
    kind: str = "gap"
    priority: int
    estimated_minutes: int
    status: str
    mastery_at_plan: float | None = None
    recommended_task_id: UUID | None = None
    completed_at: datetime | None = None


class StudyPlanOut(BaseModel):
    id: UUID
    exam_type: str
    subject_code: str
    target_score: int
    exam_date: date | None = None
    daily_minutes: int
    status: str
    version: int
    generated_at: datetime
    updated_at: datetime
    rationale: str
    progress_percent: int
    completed_items: int
    total_items: int
    items: list[StudyPlanItemOut] = Field(default_factory=list)


__all__ = ["StudyPlanItemOut", "StudyPlanOut"]
