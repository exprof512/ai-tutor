"""Индивидуальный учебный план."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import (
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


class StudyPlan(Base, TimestampMixin):
    __tablename__ = "study_plans"
    __table_args__ = (
        CheckConstraint("exam_type IN ('oge', 'ege')", name="exam_type_valid"),
        CheckConstraint("status IN ('active', 'archived')", name="status_valid"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("daily_minutes BETWEEN 15 AND 240", name="daily_minutes_range"),
        Index("ix_study_plans_user_status", "user_id", "status"),
        Index("ix_study_plans_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    exam_type: Mapped[str] = mapped_column(String(8), nullable=False)
    subject_code: Mapped[str] = mapped_column(String(32), nullable=False, default="math")
    target_score: Mapped[int] = mapped_column(Integer, nullable=False)
    exam_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    daily_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=45)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    items_signature: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    generated_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)
    archived_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)

    items: Mapped[list["StudyPlanItem"]] = relationship(
        back_populates="plan",
        order_by="StudyPlanItem.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )


class StudyPlanItem(Base, TimestampMixin):
    __tablename__ = "study_plan_items"
    __table_args__ = (
        CheckConstraint("kind IN ('gap', 'review', 'practice')", name="kind_valid"),
        CheckConstraint(
            "status IN ('not_started', 'in_progress', 'completed')", name="status_valid"
        ),
        CheckConstraint("position >= 1", name="position_positive"),
        CheckConstraint("priority >= 1", name="priority_positive"),
        CheckConstraint("estimated_minutes >= 1", name="estimated_minutes_positive"),
        UniqueConstraint("plan_id", "position", name="uq_study_plan_items_plan_position"),
        UniqueConstraint("plan_id", "kind", "topic_id", name="uq_study_plan_items_plan_kind_topic"),
        Index("ix_study_plan_items_plan_id", "plan_id"),
        Index("ix_study_plan_items_topic_id", "topic_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("study_plans.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    topic_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("topics.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="gap")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    estimated_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="not_started")
    mastery_at_plan: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    recommended_task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)

    plan: Mapped["StudyPlan"] = relationship(back_populates="items")
    topic: Mapped["Topic"] = relationship(lazy="selectin")  # type: ignore[name-defined]  # noqa: F821


__all__ = ["StudyPlan", "StudyPlanItem"]
