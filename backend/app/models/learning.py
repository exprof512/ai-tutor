"""Попытки, карта знаний, дневной прогресс и ошибки пользователя."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base, TZDateTime, TimestampMixin, utcnow


class TaskAttempt(Base, TimestampMixin):
    """Одна попытка ответа (standalone или tutor). Rewind помечает reverted_at."""

    __tablename__ = "task_attempts"
    __table_args__ = (
        CheckConstraint(
            "mode IS NULL OR mode IN ('learning', 'practice', 'exam')", name="mode_valid"
        ),
        CheckConstraint("source IN ('standalone', 'tutor')", name="source_valid"),
        CheckConstraint(
            "error_type IS NULL OR error_type IN "
            "('concept', 'calculation', 'formula', 'logic', 'inattention', 'incomplete', 'unknown')",
            name="error_type_valid",
        ),
        CheckConstraint("score >= 0 AND score <= 1", name="score_range"),
        CheckConstraint(
            "response_time_ms IS NULL OR (response_time_ms >= 0 AND response_time_ms <= 3600000)",
            name="response_time_range",
        ),
        CheckConstraint(
            "verification_confidence IS NULL OR "
            "(verification_confidence >= 0 AND verification_confidence <= 1)",
            name="verification_confidence_range",
        ),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration_ms_non_negative"),
        Index("ix_task_attempts_user_created", "user_id", "created_at"),
        Index("ix_task_attempts_user_reverted", "user_id", "reverted_at"),
        Index("ix_task_attempts_task_id", "task_id"),
        Index("ix_task_attempts_tutor_session_id", "tutor_session_id"),
        Index("ix_task_attempts_plan_item_id", "plan_item_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    tutor_session_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_sessions.id", ondelete="SET NULL"), nullable=True
    )
    plan_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("study_plan_items.id", ondelete="SET NULL"), nullable=True
    )
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    reasoning: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    normalized_answer: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    error_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    mode: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    response_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="standalone")
    feedback: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reverted_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    verification_method: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    verification_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    task: Mapped["Task"] = relationship(lazy="selectin")  # type: ignore[name-defined]  # noqa: F821


class KnowledgeMap(Base, TimestampMixin):
    """Агрегат по теме: mastery/confidence/attempts/correct."""

    __tablename__ = "knowledge_map"
    __table_args__ = (
        UniqueConstraint("user_id", "topic_id", name="uq_knowledge_map_user_topic"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("correct >= 0 AND correct <= attempts", name="correct_range"),
        CheckConstraint("mastery >= 0 AND mastery <= 1", name="mastery_range"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint(
            "status IN ('not_assessed', 'weak', 'developing', 'strong')", name="status_valid"
        ),
        Index("ix_knowledge_map_user_id", "user_id"),
        Index("ix_knowledge_map_topic_id", "topic_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    topic_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("topics.id", ondelete="CASCADE"), nullable=False
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    correct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mastery: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="not_assessed")
    last_attempt_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)

    topic: Mapped["Topic"] = relationship(lazy="selectin")  # type: ignore[name-defined]  # noqa: F821


class LearningProgress(Base, TimestampMixin):
    """Дневная агрегация активности (UTC-дата)."""

    __tablename__ = "learning_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "activity_date", name="uq_learning_progress_user_date"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("correct >= 0 AND correct <= attempts", name="correct_range"),
        Index("ix_learning_progress_user_date", "user_id", "activity_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    activity_date: Mapped[date] = mapped_column(Date, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    correct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    study_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class UserMistake(Base, TimestampMixin):
    """Ошибки пользователя по заданиям (для работы над ошибками)."""

    __tablename__ = "user_mistakes"
    __table_args__ = (
        UniqueConstraint("user_id", "task_id", name="uq_user_mistakes_user_task"),
        CheckConstraint("wrong_count >= 0", name="wrong_count_non_negative"),
        CheckConstraint(
            "error_type IS NULL OR error_type IN "
            "('concept', 'calculation', 'formula', 'logic', 'inattention', 'incomplete', 'unknown')",
            name="error_type_valid",
        ),
        Index("ix_user_mistakes_user_id", "user_id"),
        Index("ix_user_mistakes_topic_id", "topic_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    topic_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("topics.id", ondelete="CASCADE"), nullable=False
    )
    error_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    wrong_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_wrong_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)


__all__ = ["KnowledgeMap", "LearningProgress", "TaskAttempt", "UserMistake"]
