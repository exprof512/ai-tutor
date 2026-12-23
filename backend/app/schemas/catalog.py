"""Схемы каталога. Правильный ответ, решение и подсказки НЕ отдаются."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class ExamOut(BaseModel):
    id: int
    code: str
    exam_type: str
    title: str
    max_primary_score: int
    duration_minutes: int


class SubjectOut(BaseModel):
    id: int
    code: str
    name: str
    description: str
    exams: list[ExamOut] = Field(default_factory=list)


class SubjectList(BaseModel):
    items: list[SubjectOut] = Field(default_factory=list)


class TopicBrief(BaseModel):
    id: int
    title: str


class TopicOut(BaseModel):
    id: int
    code: str
    title: str
    description: str
    exam_type: str
    subject_code: str
    order_index: int
    task_count: int


class TopicList(BaseModel):
    items: list[TopicOut] = Field(default_factory=list)


class SourceOut(BaseModel):
    kind: str
    label: str
    url: str | None = None
    publication_year: int | None = None


class ChoiceOut(BaseModel):
    key: str
    text: str


class CriterionLevelOut(BaseModel):
    score: float
    text: str


class CriteriaOut(BaseModel):
    """Авторские/официальные критерии: max_score + уровни."""

    max_score: float
    levels: list[CriterionLevelOut] = Field(default_factory=list)


class TaskListItem(BaseModel):
    id: UUID
    exam_type: str
    subject_code: str
    topic: TopicBrief
    exam_number: int
    difficulty: int
    task_type: str
    answer_format: str
    statement: str
    has_formula: bool
    unit: str | None = None
    is_verified: bool
    source: SourceOut | None = None


class TaskDetail(TaskListItem):
    choices: list[ChoiceOut] | None = None
    hint_count: int = 0
    criteria: CriteriaOut | None = None


class PagedTasks(BaseModel):
    items: list[TaskListItem] = Field(default_factory=list)
    total: int
    page: int
    size: int
    pages: int


def criteria_from_any(raw: Any) -> CriteriaOut | None:
    """Привести criteria из БД/контента к строгой форме или None."""
    if not isinstance(raw, dict):
        return None
    try:
        return CriteriaOut.model_validate(raw)
    except Exception:
        return None


__all__ = [
    "ChoiceOut",
    "CriteriaOut",
    "CriterionLevelOut",
    "ExamOut",
    "PagedTasks",
    "SourceOut",
    "SubjectList",
    "SubjectOut",
    "TaskDetail",
    "TaskListItem",
    "TopicBrief",
    "TopicList",
    "TopicOut",
    "criteria_from_any",
]
