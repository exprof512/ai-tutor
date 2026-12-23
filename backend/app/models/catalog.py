"""Каталог: предметы, экзамены, темы, задания, эталоны и источники."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base, CreatedAtMixin, JSONVariant, TZDateTime, TimestampMixin, utcnow


class Subject(Base, CreatedAtMixin):
    __tablename__ = "subjects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    exams: Mapped[list["Exam"]] = relationship(
        back_populates="subject",
        order_by="Exam.id",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )


class Exam(Base, CreatedAtMixin):
    __tablename__ = "exams"
    __table_args__ = (
        CheckConstraint("exam_type IN ('oge', 'ege')", name="exam_type_valid"),
        CheckConstraint("max_primary_score > 0", name="max_primary_score_positive"),
        CheckConstraint("duration_minutes > 0", name="duration_minutes_positive"),
        UniqueConstraint("subject_id", "exam_type", name="uq_exams_subject_exam_type"),
        Index("ix_exams_subject_id", "subject_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subject_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    exam_type: Mapped[str] = mapped_column(String(8), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    max_primary_score: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)

    subject: Mapped["Subject"] = relationship(back_populates="exams")


class Topic(Base, CreatedAtMixin):
    """Тема кодификатора. Целочисленный id; code уникален."""

    __tablename__ = "topics"
    __table_args__ = (
        CheckConstraint("exam_type IN ('oge', 'ege')", name="exam_type_valid"),
        CheckConstraint("order_index >= 0", name="order_index_non_negative"),
        Index("ix_topics_exam_subject_order", "exam_type", "subject_code", "order_index"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    exam_type: Mapped[str] = mapped_column(String(8), nullable=False)
    subject_code: Mapped[str] = mapped_column(String(32), nullable=False, default="math")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Task(Base, TimestampMixin):
    """Задание каталога. Эталон и решение — в отдельных таблицах."""

    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("exam_type IN ('oge', 'ege')", name="exam_type_valid"),
        CheckConstraint(
            "task_type IN ('single_choice', 'short_answer', 'open_response')", name="task_type_valid"
        ),
        CheckConstraint(
            "answer_format IN ('integer', 'decimal', 'text', 'choice')", name="answer_format_valid"
        ),
        CheckConstraint("difficulty BETWEEN 1 AND 5", name="difficulty_range"),
        CheckConstraint("exam_number >= 1", name="exam_number_positive"),
        Index("ix_tasks_catalog", "is_verified", "exam_type", "subject_code", "exam_number", "difficulty"),
        Index("ix_tasks_topic_id", "topic_id"),
        Index("ix_tasks_exam_number", "exam_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    exam_type: Mapped[str] = mapped_column(String(8), nullable=False)
    subject_code: Mapped[str] = mapped_column(String(32), nullable=False, default="math")
    topic_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("topics.id", ondelete="RESTRICT"), nullable=False
    )
    exam_number: Mapped[int] = mapped_column(Integer, nullable=False)
    difficulty: Mapped[int] = mapped_column(Integer, nullable=False)
    task_type: Mapped[str] = mapped_column(String(20), nullable=False)
    answer_format: Mapped[str] = mapped_column(String(16), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    choices: Mapped[Optional[list[dict[str, Any]]]] = mapped_column(JSONVariant, nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    has_formula: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())

    topic: Mapped["Topic"] = relationship(lazy="selectin")
    answer: Mapped[Optional["TaskAnswer"]] = relationship(
        back_populates="task",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )
    source: Mapped[Optional["TaskSource"]] = relationship(
        back_populates="task",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )


class TaskAnswer(Base):
    """Эталон, решение, подсказки и критерии (НЕ отдаются в каталоге)."""

    __tablename__ = "task_answers"
    __table_args__ = (
        CheckConstraint("tolerance IS NULL OR tolerance >= 0", name="tolerance_non_negative"),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    correct_answer: Mapped[str] = mapped_column(String(255), nullable=False)
    tolerance: Mapped[Optional[float]] = mapped_column(nullable=True)
    solution: Mapped[str] = mapped_column(Text, nullable=False)
    concept_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    hint_ladder: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    criteria: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    task: Mapped["Task"] = relationship(back_populates="answer")


class TaskSource(Base, CreatedAtMixin):
    """Источник задания (ФИПИ или авторское)."""

    __tablename__ = "task_sources"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('official_fipi', 'exam_tutor_original', 'teacher_authored', 'user_authored')",
            name="kind_valid",
        ),
        Index("ix_task_sources_kind", "kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    publisher: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    publication_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    document_version: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    task: Mapped["Task"] = relationship(back_populates="source")


__all__ = ["Exam", "Subject", "Task", "TaskAnswer", "TaskSource", "Topic"]
