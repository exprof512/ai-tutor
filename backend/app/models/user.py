"""Пользователи, refresh-токены и профиль."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, String
from sqlalchemy import false as sa_false
from sqlalchemy import true as sa_true
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base, CreatedAtMixin, TZDateTime, TimestampMixin, utcnow

if TYPE_CHECKING:  # pragma: no cover
    from app.models.tutor import TutorSession


class User(Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        # 'parent' — роль из Extension v2; 'admin' оставлен для обратной
        # совместимости существующих данных (админка использует admin_users).
        CheckConstraint("role IN ('student', 'parent', 'admin')", name="role_valid"),
        Index("ix_users_email_lookup", "email"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(60), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="student", server_default="student")
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )

    profile: Mapped[Optional["UserProfile"]] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    tutor_sessions: Mapped[list["TutorSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )


class RefreshToken(Base, CreatedAtMixin):
    """Выданный refresh-токен (хранится только sha256-хеш, не сам JWT)."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_user_id", "user_id"),
        Index("ix_refresh_tokens_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    jti: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    replaced_by_jti: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    user: Mapped["User"] = relationship(back_populates="refresh_tokens")


class UserProfile(Base, TimestampMixin):
    """Профиль подготовки (онбординг). Один на пользователя."""

    __tablename__ = "user_profiles"
    __table_args__ = (
        CheckConstraint("exam_type IN ('oge', 'ege')", name="exam_type_valid"),
        CheckConstraint("daily_minutes BETWEEN 15 AND 240", name="daily_minutes_range"),
        CheckConstraint(
            "((exam_type = 'oge' AND target_score BETWEEN 4 AND 31) OR "
            "(exam_type = 'ege' AND target_score BETWEEN 7 AND 32))",
            name="target_score_matches_exam",
        ),
        Index("ix_user_profiles_exam", "exam_type", "subject_code"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    exam_type: Mapped[str] = mapped_column(String(8), nullable=False)
    subject_code: Mapped[str] = mapped_column(String(32), nullable=False, default="math")
    target_score: Mapped[int] = mapped_column(Integer, nullable=False)
    exam_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    daily_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=45)
    onboarding_completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )
    # ВАЖНО: default False. diagnostic_completed проставляется после диагностики.
    diagnostic_completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )

    user: Mapped["User"] = relationship(back_populates="profile")


__all__ = ["RefreshToken", "User", "UserProfile"]
