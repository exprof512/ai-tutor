"""AI-тьютор: сессии и сообщения (используются ai-rag)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base, JSONVariant, TZDateTime, TimestampMixin, utcnow


class TutorSession(Base, TimestampMixin):
    __tablename__ = "tutor_sessions"
    __table_args__ = (
        CheckConstraint("mode IN ('learning', 'practice', 'exam')", name="mode_valid"),
        CheckConstraint(
            "status IN ('active', 'solved', 'solution_shown')", name="status_valid"
        ),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("hints_used >= 0", name="hints_used_non_negative"),
        CheckConstraint("help_level BETWEEN 0 AND 3", name="help_level_range"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="progress_range"),
        CheckConstraint("current_step >= 1", name="current_step_positive"),
        CheckConstraint("duration_ms >= 0", name="duration_ms_non_negative"),
        Index("ix_tutor_sessions_user_updated", "user_id", "updated_at"),
        Index("ix_tutor_sessions_user_task", "user_id", "task_id"),
        Index("ix_tutor_sessions_task_id", "task_id"),
        Index("ix_tutor_sessions_last_activity_at", "last_activity_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="learning")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    hints_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    help_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_step: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    hint_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    explain_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    duration_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_activity_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    verification_status: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    user: Mapped["User"] = relationship(back_populates="tutor_sessions")  # type: ignore[name-defined]  # noqa: F821
    task: Mapped["Task"] = relationship(lazy="selectin")  # type: ignore[name-defined]  # noqa: F821
    messages: Mapped[list["TutorMessage"]] = relationship(
        back_populates="session",
        order_by="TutorMessage.created_at, TutorMessage.id",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )


class TutorMessage(Base):
    __tablename__ = "tutor_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="role_valid"),
        CheckConstraint(
            "kind IN ('text', 'hint', 'explanation', 'solution', 'welcome')", name="kind_valid"
        ),
        Index("ix_tutor_messages_session_created", "session_id", "created_at"),
        Index("ix_tutor_messages_task_attempt_id", "task_attempt_id"),
        CheckConstraint(
            "prompt_tokens IS NULL OR prompt_tokens >= 0", name="prompt_tokens_non_negative"
        ),
        CheckConstraint(
            "completion_tokens IS NULL OR completion_tokens >= 0",
            name="completion_tokens_non_negative",
        ),
        CheckConstraint(
            "response_time_ms IS NULL OR response_time_ms >= 0",
            name="response_time_ms_non_negative",
        ),
        CheckConstraint("cost_usd IS NULL OR cost_usd >= 0", name="cost_usd_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_sessions.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    hint: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    explanation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    next_question: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    progress: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    sources: Mapped[Optional[list[dict[str, Any]]]] = mapped_column(JSONVariant, nullable=True)
    evaluation: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    task_attempt_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("task_attempts.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    prompt_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6), nullable=True)
    response_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    verification: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)

    session: Mapped["TutorSession"] = relationship(back_populates="messages")


__all__ = ["TutorMessage", "TutorSession"]
