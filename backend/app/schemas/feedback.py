"""Pydantic-схемы обратной связи, отзывов, поддержки и жалоб на AI.

Пользовательские (публичные) схемы. Административные — в ``schemas/admin.py``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import ORMModel

# --- словари значений ------------------------------------------------------
FeedbackCategory = Literal["suggestion", "bug", "content", "other"]
FeedbackStatus = Literal["new", "reviewed", "archived"]
ReviewStatus = Literal["published", "hidden"]
TicketCategory = Literal[
    "improvement", "bug", "ai_answer", "task_question", "payment", "technical", "other"
]
TicketStatus = Literal["new", "in_progress", "waiting_user", "resolved", "closed"]
TicketPriority = Literal["low", "normal", "high"]
AiReportStatus = Literal["new", "reviewed", "resolved", "dismissed"]
QualityEventType = Literal[
    "answer_leak_guard",
    "evaluator_conflict",
    "verification_conflict",
    "invalid_ai_response",
    "hallucinated_source",
    "manual_review",
    "other",
]
QualityEventSeverity = Literal["low", "medium", "high"]
QualityEventStatus = Literal["open", "reviewed", "resolved"]

FEEDBACK_CATEGORIES: dict[str, str] = {
    "suggestion": "Идея",
    "bug": "Ошибка",
    "content": "Контент",
    "other": "Другое",
}
TICKET_CATEGORIES: dict[str, str] = {
    "improvement": "Улучшение",
    "bug": "Ошибка",
    "ai_answer": "Жалоба на ответ AI",
    "task_question": "Вопрос по заданию",
    "payment": "Оплата и подписка",
    "technical": "Техническая проблема",
    "other": "Другое",
}
TICKET_STATUSES: dict[str, str] = {
    "new": "Новое",
    "in_progress": "В работе",
    "waiting_user": "Ждём ответа",
    "resolved": "Решено",
    "closed": "Закрыто",
}
TICKET_PRIORITIES: dict[str, str] = {
    "low": "Низкий",
    "normal": "Обычный",
    "high": "Высокий",
}

# Лимиты (также отдаются в GET /support/meta).
FEEDBACK_DAILY_LIMIT = 10
REVIEW_DAILY_LIMIT = 5
TICKET_DAILY_LIMIT = 10
AI_REPORT_DAILY_LIMIT = 5
ATTACHMENTS_PER_MESSAGE = 3
ATTACHMENT_MAX_BYTES = 5 * 1024 * 1024
ATTACHMENT_CONTENT_TYPES: tuple[str, ...] = (
    "image/png",
    "image/jpeg",
    "image/webp",
    "application/pdf",
)


def _clean_optional_text(value: Any, *, max_length: int | None = None) -> str | None:
    """Strip; пустую строку превратить в None; проверить длину."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if max_length is not None and len(text) > max_length:
        raise ValueError(f"Слишком длинный текст (максимум {max_length} симв.).")
    return text


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------
class FeedbackCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    category: FeedbackCategory
    message: str = Field(min_length=5, max_length=4000)
    rating: int | None = Field(default=None, ge=1, le=5)
    attachment_id: UUID | None = None


class FeedbackOut(ORMModel):
    id: UUID
    category: str
    message: str
    rating: int | None = None
    status: str
    attachment_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class FeedbackList(BaseModel):
    items: list[FeedbackOut]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Reviews
# ---------------------------------------------------------------------------
class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    rating: int = Field(ge=1, le=5)
    text: str | None = Field(default=None, max_length=2000)

    @field_validator("text", mode="after")
    @classmethod
    def _empty_text(cls, value: str | None) -> str | None:
        return _clean_optional_text(value, max_length=2000)


class ReviewOut(ORMModel):
    id: UUID
    rating: int
    text: str | None = None
    status: str
    created_at: datetime
    updated_at: datetime


class ReviewList(BaseModel):
    items: list[ReviewOut]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------
class AttachmentOut(BaseModel):
    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    created_at: datetime


# ---------------------------------------------------------------------------
# Support tickets
# ---------------------------------------------------------------------------
class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    category: TicketCategory
    subject: str = Field(min_length=3, max_length=160)
    message: str = Field(min_length=10, max_length=4000)
    attachment_ids: list[UUID] | None = Field(default=None, max_length=ATTACHMENTS_PER_MESSAGE)
    task_id: UUID | None = None
    tutor_session_id: UUID | None = None


class TicketMessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=4000)
    attachment_ids: list[UUID] | None = Field(default=None, max_length=ATTACHMENTS_PER_MESSAGE)


class TicketMessageOut(BaseModel):
    id: UUID
    ticket_id: UUID
    author_role: str
    author_user_id: UUID | None = None
    author_admin_id: UUID | None = None
    author_name: str | None = None
    body: str
    is_internal_note: bool = False
    attachment_ids: list[UUID] = Field(default_factory=list)
    attachments: list[AttachmentOut] = Field(default_factory=list)
    created_at: datetime


class TicketMessageCreated(TicketMessageOut):
    ticket_status: str


class AiReportContextOut(BaseModel):
    """Безопасный для пользователя контекст жалобы (без admin_note)."""

    id: UUID
    tutor_session_id: UUID | None = None
    tutor_message_id: UUID | None = None
    task_id: UUID | None = None
    description: str | None = None
    message_text: str
    sources: Any | None = None
    model: str | None = None
    prompt_version: str | None = None
    provider: str | None = None
    message_created_at: datetime | None = None
    context_version: str
    status: str
    created_at: datetime


class TicketListItem(BaseModel):
    id: UUID
    ticket_number: str
    category: str
    subject: str
    status: str
    priority: str
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime | None = None
    closed_at: datetime | None = None
    messages_count: int = 0
    last_message_preview: str | None = None
    has_attachments: bool = False
    task_id: UUID | None = None
    tutor_session_id: UUID | None = None
    ai_error_report_id: UUID | None = None


class TicketDetail(TicketListItem):
    messages: list[TicketMessageOut] = Field(default_factory=list)
    attachments: list[AttachmentOut] = Field(default_factory=list)
    ai_report: AiReportContextOut | None = None


class TicketList(BaseModel):
    items: list[TicketListItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# AI error reports
# ---------------------------------------------------------------------------
class AiReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tutor_session_id: UUID
    tutor_message_id: UUID
    description: str | None = Field(default=None, max_length=1500)

    @field_validator("description", mode="after")
    @classmethod
    def _empty_description(cls, value: str | None) -> str | None:
        return _clean_optional_text(value, max_length=1500)


class AiReportOut(ORMModel):
    id: UUID
    ticket_id: UUID | None = None
    tutor_session_id: UUID | None = None
    tutor_message_id: UUID | None = None
    task_id: UUID | None = None
    description: str | None = None
    message_text: str
    sources: Any | None = None
    model: str | None = None
    prompt_version: str | None = None
    provider: str | None = None
    message_created_at: datetime | None = None
    context_version: str
    status: str
    created_at: datetime
    updated_at: datetime


class AiReportCreateResponse(BaseModel):
    report: AiReportOut
    ticket_id: UUID
    ticket_number: str


class AiReportList(BaseModel):
    items: list[AiReportOut]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Meta
# ---------------------------------------------------------------------------
class MetaOption(BaseModel):
    value: str
    label: str


class AttachmentMeta(BaseModel):
    max_size_bytes: int
    content_types: list[str]


class SupportLimits(BaseModel):
    feedback_per_day: int
    reviews_per_day: int
    tickets_per_day: int
    ai_reports_per_day: int
    attachments_per_message: int


class SupportMeta(BaseModel):
    ticket_categories: list[MetaOption]
    ticket_statuses: list[MetaOption]
    ticket_priorities: list[MetaOption]
    feedback_categories: list[MetaOption]
    attachment: AttachmentMeta
    limits: SupportLimits


def support_meta() -> SupportMeta:
    """Статическая мета для клиента (категории/статусы/лимиты)."""
    return SupportMeta(
        ticket_categories=[MetaOption(value=k, label=v) for k, v in TICKET_CATEGORIES.items()],
        ticket_statuses=[MetaOption(value=k, label=v) for k, v in TICKET_STATUSES.items()],
        ticket_priorities=[MetaOption(value=k, label=v) for k, v in TICKET_PRIORITIES.items()],
        feedback_categories=[MetaOption(value=k, label=v) for k, v in FEEDBACK_CATEGORIES.items()],
        attachment=AttachmentMeta(
            max_size_bytes=ATTACHMENT_MAX_BYTES, content_types=list(ATTACHMENT_CONTENT_TYPES)
        ),
        limits=SupportLimits(
            feedback_per_day=FEEDBACK_DAILY_LIMIT,
            reviews_per_day=REVIEW_DAILY_LIMIT,
            tickets_per_day=TICKET_DAILY_LIMIT,
            ai_reports_per_day=AI_REPORT_DAILY_LIMIT,
            attachments_per_message=ATTACHMENTS_PER_MESSAGE,
        ),
    )


__all__ = [
    "ATTACHMENTS_PER_MESSAGE",
    "ATTACHMENT_CONTENT_TYPES",
    "ATTACHMENT_MAX_BYTES",
    "AI_REPORT_DAILY_LIMIT",
    "AiReportContextOut",
    "AiReportCreate",
    "AiReportCreateResponse",
    "AiReportList",
    "AiReportOut",
    "AiReportStatus",
    "AttachmentMeta",
    "AttachmentOut",
    "FEEDBACK_CATEGORIES",
    "FEEDBACK_DAILY_LIMIT",
    "FeedbackCategory",
    "FeedbackCreate",
    "FeedbackList",
    "FeedbackOut",
    "FeedbackStatus",
    "MetaOption",
    "QualityEventSeverity",
    "QualityEventStatus",
    "QualityEventType",
    "REVIEW_DAILY_LIMIT",
    "ReviewCreate",
    "ReviewList",
    "ReviewOut",
    "ReviewStatus",
    "SupportLimits",
    "SupportMeta",
    "TICKET_CATEGORIES",
    "TICKET_DAILY_LIMIT",
    "TICKET_PRIORITIES",
    "TICKET_STATUSES",
    "TicketCategory",
    "TicketCreate",
    "TicketDetail",
    "TicketList",
    "TicketListItem",
    "TicketMessageCreate",
    "TicketMessageCreated",
    "TicketMessageOut",
    "TicketPriority",
    "TicketStatus",
    "support_meta",
]
