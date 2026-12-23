"""Адаптивная диагностика: сессии и ответы."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.db.base import Base, JSONVariant, TZDateTime, TimestampMixin, utcnow


class DiagnosticSession(Base, TimestampMixin):
    __tablename__ = "diagnostic_sessions"
    __table_args__ = (
        CheckConstraint("exam_type IN ('oge', 'ege')", name="exam_type_valid"),
        CheckConstraint("status IN ('in_progress', 'completed', 'abandoned')", name="status_valid"),
        CheckConstraint("total_questions >= 1", name="total_questions_positive"),
        CheckConstraint("answered_count >= 0", name="answered_count_non_negative"),
        CheckConstraint("correct_count >= 0", name="correct_count_non_negative"),
        CheckConstraint("time_limit_seconds >= 1", name="time_limit_positive"),
        CheckConstraint(
            "stop_reason IS NULL OR stop_reason IN ('max_questions', 'time_limit', 'confidence')",
            name="stop_reason_valid",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        Index("ix_diagnostic_sessions_user_status", "user_id", "status"),
        Index("ix_diagnostic_sessions_user_created", "user_id", "created_at"),
        Index("ix_diagnostic_sessions_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    exam_type: Mapped[str] = mapped_column(String(8), nullable=False)
    subject_code: Mapped[str] = mapped_column(String(32), nullable=False, default="math")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="in_progress")
    total_questions: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    answered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    correct_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    time_limit_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=900)
    started_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    current_task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    asked_task_ids: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    ability_estimate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    readiness_percent: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    result: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    stop_reason: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)


class DiagnosticAnswer(Base):
    """Ответ ученика в диагностике (не влияет на task_attempts/rewind)."""

    __tablename__ = "diagnostic_answers"
    __table_args__ = (
        UniqueConstraint("session_id", "task_id", name="uq_diagnostic_answers_session_task"),
        UniqueConstraint("session_id", "position", name="uq_diagnostic_answers_session_position"),
        CheckConstraint("position >= 0", name="position_non_negative"),
        CheckConstraint("score >= 0 AND score <= 1", name="score_range"),
        CheckConstraint(
            "error_type IS NULL OR error_type IN "
            "('concept', 'calculation', 'formula', 'logic', 'inattention', 'incomplete', 'unknown')",
            name="error_type_valid",
        ),
        Index("ix_diagnostic_answers_session_id", "session_id"),
        Index("ix_diagnostic_answers_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("diagnostic_sessions.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_answer: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    error_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    response_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)


__all__ = ["DiagnosticAnswer", "DiagnosticSession"]
