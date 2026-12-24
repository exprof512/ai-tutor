"""Pydantic-схемы AI-тьютора (контракт docs/API.md §6).

Владелец файла — ai-rag (согласовано с backend-core). ``task`` использует
``app.schemas.catalog.TaskDetail`` backend-core, чтобы не дублировать контракт.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.catalog import TaskDetail

TutorAction = Literal["message", "hint", "explain", "solve"]
TutorMode = Literal["learning", "practice", "exam"]
TutorRole = Literal["user", "assistant"]
TutorKind = Literal["text", "hint", "explanation", "solution", "welcome"]
TutorSessionStatus = Literal["active", "solved", "solution_shown"]
TutorTurnStatus = Literal["in_progress", "solved", "solution_shown"]
TutorErrorType = Literal[
    "concept", "calculation", "formula", "logic", "inattention", "incomplete", "unknown"
]


class TutorSessionCreate(BaseModel):
    """POST /tutor/sessions."""

    model_config = ConfigDict(extra="ignore")

    task_id: uuid.UUID
    mode: TutorMode = "learning"


class TutorMessageCreate(BaseModel):
    """POST /tutor/sessions/{id}/messages."""

    model_config = ConfigDict(extra="ignore")

    action: TutorAction = "message"
    content: str | None = Field(default=None, max_length=4000)
    response_time_ms: int | None = Field(default=None, ge=0, le=3_600_000)

    @model_validator(mode="after")
    def _normalize_content(self) -> "TutorMessageCreate":
        if self.action == "message":
            raw = (self.content or "").strip()
            # Контракт: 1–1000 символов; длинное обрезаем, пустое запрещено.
            if not raw:
                raise ValueError("Поле content обязательно для action=message.")
            self.content = raw[:1000]
        else:
            # content для hint/explain опционален и игнорируется.
            self.content = None
        return self


class TutorSourceOut(BaseModel):
    """Источник из RAG: только серверные метаданные с проверенным URL."""

    title: str
    url: str
    excerpt: str
    document_title: str


class TutorEvaluationOut(BaseModel):
    """Оценка ответа в сообщении ассистента (компактный вид)."""

    is_correct: bool
    error_type: TutorErrorType | None = None
    feedback: str
    score: float = Field(ge=0.0, le=1.0)


class TutorMessageOut(BaseModel):
    id: uuid.UUID
    role: TutorRole
    kind: TutorKind
    content: str
    hint: str | None = None
    explanation: str | None = None
    next_question: str | None = None
    status: TutorTurnStatus | None = None
    progress: int | None = Field(default=None, ge=0, le=100)
    sources: list[TutorSourceOut] = Field(default_factory=list)
    evaluation: TutorEvaluationOut | None = None
    # Extension v2: происхождение ответа и независимая проверка (см. VERIFICATION.md).
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    verification: dict[str, Any] | None = None
    created_at: datetime


class TutorSessionOut(BaseModel):
    """Полное состояние сессии (ответ create/get/messages/rewind)."""

    id: uuid.UUID
    mode: TutorMode
    status: TutorSessionStatus
    task: TaskDetail
    attempts: int = Field(ge=0)
    hints_used: int = Field(ge=0)
    help_level: int = Field(ge=0, le=3)
    progress: int = Field(ge=0, le=100)
    current_step: int = Field(ge=1)
    # Release 1.0 learning-flow: лимиты и доступность действий (UI показывает
    # «Попытки X из 3 · Помощь Y из 3» и не предлагает исчерпанные действия).
    attempts_limit: int = Field(default=3, ge=0)
    help_limit: int = Field(default=3, ge=0)
    can_hint: bool = True
    can_explain: bool = True
    can_solve: bool = True
    can_rewind: bool
    duration_ms: int = 0
    messages: list[TutorMessageOut]
    created_at: datetime
    updated_at: datetime


class TutorSessionSummary(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    task_statement_preview: str
    topic_title: str
    mode: TutorMode
    status: TutorSessionStatus
    progress: int = Field(ge=0, le=100)
    attempts: int = Field(ge=0)
    created_at: datetime
    updated_at: datetime


class TutorSessionList(BaseModel):
    items: list[TutorSessionSummary]


__all__ = [
    "TutorAction",
    "TutorEvaluationOut",
    "TutorKind",
    "TutorMessageCreate",
    "TutorMessageOut",
    "TutorMode",
    "TutorRole",
    "TutorSessionCreate",
    "TutorSessionList",
    "TutorSessionOut",
    "TutorSessionStatus",
    "TutorSessionSummary",
    "TutorSourceOut",
    "TutorTurnStatus",
]
