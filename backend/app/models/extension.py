"""Extension v2: семья, уведомления, поддержка, биллинг, навыки, верификация, админка.

Модели описаны в ``docs/EXTENSION_SPEC.md`` §2. Все таблицы — новые; существующие
модели расширяются точечно в своих файлах (``user.py``, ``tutor.py``,
``learning.py``, ``diagnostics.py``).

Соглашения:
* UUID-первичные ключи (кроме ``skill_nodes.id`` — serial int);
* ``TZDateTime`` для всех моментов времени (UTC);
* ``JSONVariant`` (JSONB на PostgreSQL, JSON на SQLite) для JSON-полей;
* пользовательские данные удаляются каскадом / обнуляются (SET NULL),
  контент (tasks/topics) — RESTRICT или CASCADE только для производных
  служебных таблиц.
"""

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
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false as sa_false,
    true as sa_true,
    text as sa_text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base, CreatedAtMixin, JSONVariant, TZDateTime, TimestampMixin, utcnow

# ---------------------------------------------------------------------------
# Семья (2.1)
# ---------------------------------------------------------------------------


class FamilyGroup(Base, TimestampMixin):
    """Семейная группа; владелец — родитель (или студент)."""

    __tablename__ = "family_groups"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="name_not_empty"),
        Index("ix_family_groups_owner_user_id", "owner_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)

    owner: Mapped["User"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        foreign_keys=[owner_user_id], lazy="selectin"
    )
    members: Mapped[list["FamilyMember"]] = relationship(
        back_populates="family_group",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )


class FamilyMember(Base):
    """Участник семейной группы: parent | child."""

    __tablename__ = "family_members"
    __table_args__ = (
        CheckConstraint("member_role IN ('parent', 'child')", name="member_role_valid"),
        UniqueConstraint("family_group_id", "user_id", name="uq_family_members_group_user"),
        Index("ix_family_members_family_group_id", "family_group_id"),
        Index("ix_family_members_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    family_group_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("family_groups.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    member_role: Mapped[str] = mapped_column(String(8), nullable=False)
    joined_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)

    family_group: Mapped["FamilyGroup"] = relationship(back_populates="members")
    user: Mapped["User"] = relationship(lazy="selectin")  # type: ignore[name-defined]  # noqa: F821


class ParentStudentLink(Base, TimestampMixin):
    """Связь родитель↔ученик с явным согласием ученика.

    Уникальность активной/ожидающей заявки обеспечивается частичным индексом
    ``uq_parent_student_links_active_pair`` (WHERE status IN
    ('pending_student', 'active')). После ``revoked``/``rejected`` можно
    создать новую заявку. ``share_history`` — денормализованное зеркало
    ``parental_permissions.view_tutor_history``.
    """

    __tablename__ = "parent_student_links"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending_student', 'active', 'rejected', 'revoked')",
            name="status_valid",
        ),
        CheckConstraint("parent_user_id != student_user_id", name="different_users"),
        Index(
            "uq_parent_student_links_active_pair",
            "parent_user_id",
            "student_user_id",
            unique=True,
            postgresql_where=sa_text("status IN ('pending_student', 'active')"),
            sqlite_where=sa_text("status IN ('pending_student', 'active')"),
        ),
        Index("ix_parent_student_links_parent_user_id", "parent_user_id"),
        Index("ix_parent_student_links_student_user_id", "student_user_id"),
        Index("ix_parent_student_links_status", "status"),
        Index("ix_parent_student_links_family_group_id", "family_group_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    parent_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    student_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    family_group_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("family_groups.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending_student", server_default="pending_student"
    )
    requested_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    rejected_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    revoked_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    parent_consent_accepted_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, default=utcnow
    )
    parent_consent_version: Mapped[str] = mapped_column(
        String(16), nullable=False, default="v1", server_default="v1"
    )
    student_consent_accepted_at: Mapped[Optional[datetime]] = mapped_column(
        TZDateTime, nullable=True
    )
    student_consent_version: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    share_history: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )

    parent: Mapped["User"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        foreign_keys=[parent_user_id], lazy="selectin"
    )
    student: Mapped["User"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        foreign_keys=[student_user_id], lazy="selectin"
    )
    revoked_by: Mapped[Optional["User"]] = relationship(  # type: ignore[name-defined]  # noqa: F821
        foreign_keys=[revoked_by_user_id], lazy="selectin"
    )
    family_group: Mapped[Optional["FamilyGroup"]] = relationship(
        foreign_keys=[family_group_id], lazy="selectin"
    )
    permissions: Mapped[Optional["ParentalPermission"]] = relationship(
        back_populates="link",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )
    events: Mapped[list["FamilyLinkEvent"]] = relationship(
        back_populates="link",
        order_by="FamilyLinkEvent.created_at",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ParentalPermission(Base):
    """Разрешения родителя на данные ребёнка (одно на связь)."""

    __tablename__ = "parental_permissions"
    __table_args__ = (
        Index("ix_parental_permissions_link_id", "link_id"),
        Index("ix_parental_permissions_updated_by_user_id", "updated_by_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    link_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("parent_student_links.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    view_progress: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    view_diagnostics: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    view_plan: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    view_tutor_history: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    view_statistics: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    receive_notifications: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )
    updated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    link: Mapped["ParentStudentLink"] = relationship(back_populates="permissions")


class FamilyLinkEvent(Base, CreatedAtMixin):
    """Аудит событий связи (согласия, отзыв, изменение разрешений)."""

    __tablename__ = "family_link_events"
    __table_args__ = (
        CheckConstraint(
            "event IN ('requested', 'accepted', 'rejected', 'revoked', 'permissions_changed')",
            name="event_valid",
        ),
        Index("ix_family_link_events_link_created", "link_id", "created_at"),
        Index("ix_family_link_events_actor_user_id", "actor_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    link_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("parent_student_links.id", ondelete="CASCADE"), nullable=False
    )
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    event: Mapped[str] = mapped_column(String(24), nullable=False)
    details: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)

    link: Mapped["ParentStudentLink"] = relationship(back_populates="events")
    actor: Mapped[Optional["User"]] = relationship(  # type: ignore[name-defined]  # noqa: F821
        foreign_keys=[actor_user_id], lazy="selectin"
    )


# ---------------------------------------------------------------------------
# История / уведомления (2.2)
# ---------------------------------------------------------------------------


class Notification(Base, CreatedAtMixin):
    """In-app уведомление пользователя (ученик/родитель)."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "type IN ('diagnostic_completed', 'tutor_solved', 'ticket_reply', "
            "'subscription_activated', 'subscription_canceled', 'report_ready', 'family_link')",
            name="type_valid",
        ),
        Index("ix_notifications_user_read_created", "user_id", "read_at", "created_at"),
        Index("ix_notifications_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    data: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    read_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)


# ---------------------------------------------------------------------------
# Обратная связь и поддержка (2.3)
# ---------------------------------------------------------------------------


class SupportAttachment(Base, CreatedAtMixin):
    """Метаданные вложения поддержки; файл лежит вне webroot (UPLOAD_DIR)."""

    __tablename__ = "support_attachments"
    __table_args__ = (
        CheckConstraint("size_bytes >= 0", name="size_bytes_non_negative"),
        Index("ix_support_attachments_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)


class Feedback(Base, TimestampMixin):
    """Идея/баг/замечание к контенту от пользователя."""

    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint("category IN ('suggestion', 'bug', 'content', 'other')", name="category_valid"),
        CheckConstraint("status IN ('new', 'reviewed', 'archived')", name="status_valid"),
        CheckConstraint("rating IS NULL OR (rating BETWEEN 1 AND 5)", name="rating_range"),
        Index("ix_feedback_user_created", "user_id", "created_at"),
        Index("ix_feedback_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(16), nullable=False, default="other")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    attachment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("support_attachments.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="new", server_default="new"
    )
    admin_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    attachment: Mapped[Optional["SupportAttachment"]] = relationship(lazy="selectin")


class SupportTicket(Base, TimestampMixin):
    """Обращение в поддержку. ``ticket_number`` формата ``ET-YYYY-000123``."""

    __tablename__ = "support_tickets"
    __table_args__ = (
        CheckConstraint(
            "category IN ('improvement', 'bug', 'ai_answer', 'task_question', 'payment', "
            "'technical', 'other')",
            name="category_valid",
        ),
        CheckConstraint(
            "status IN ('new', 'in_progress', 'waiting_user', 'resolved', 'closed')",
            name="status_valid",
        ),
        CheckConstraint("priority IN ('low', 'normal', 'high')", name="priority_valid"),
        Index("ix_support_tickets_user_created", "user_id", "created_at"),
        Index("ix_support_tickets_status", "status"),
        Index("ix_support_tickets_category", "category"),
        Index("ix_support_tickets_task_id", "task_id"),
        Index("ix_support_tickets_tutor_session_id", "tutor_session_id"),
        Index("ix_support_tickets_ai_error_report_id", "ai_error_report_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    ticket_number: Mapped[str] = mapped_column(String(24), nullable=False, unique=True)
    category: Mapped[str] = mapped_column(String(20), nullable=False, default="other")
    subject: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="new", server_default="new"
    )
    priority: Mapped[str] = mapped_column(
        String(8), nullable=False, default="normal", server_default="normal"
    )
    task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    tutor_session_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_sessions.id", ondelete="SET NULL"), nullable=True
    )
    # Намеренно без FK: ai_error_reports.ticket_id уже ссылается на support_tickets,
    # обратная FK создала бы цикл (spec допускает «без FK или FK SET NULL»).
    ai_error_report_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    last_message_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)
    closed_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)

    user: Mapped["User"] = relationship(lazy="selectin")  # type: ignore[name-defined]  # noqa: F821
    messages: Mapped[list["SupportMessage"]] = relationship(
        back_populates="ticket",
        order_by="SupportMessage.created_at, SupportMessage.id",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )


class SupportMessage(Base, CreatedAtMixin):
    """Сообщение в тикете: от пользователя или администратора (в т.ч. internal note)."""

    __tablename__ = "support_messages"
    __table_args__ = (
        CheckConstraint("author_role IN ('user', 'admin')", name="author_role_valid"),
        Index("ix_support_messages_ticket_created", "ticket_id", "created_at"),
        Index("ix_support_messages_author_user_id", "author_user_id"),
        Index("ix_support_messages_author_admin_id", "author_admin_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False
    )
    author_role: Mapped[str] = mapped_column(String(8), nullable=False)
    author_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    author_admin_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal_note: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )
    attachment_ids: Mapped[Optional[list[str]]] = mapped_column(JSONVariant, nullable=True)

    ticket: Mapped["SupportTicket"] = relationship(back_populates="messages")


class AppReview(Base, TimestampMixin):
    """Отзыв о приложении (модерируется админом)."""

    __tablename__ = "app_reviews"
    __table_args__ = (
        CheckConstraint("rating BETWEEN 1 AND 5", name="rating_range"),
        CheckConstraint("status IN ('published', 'hidden')", name="status_valid"),
        Index("ix_app_reviews_status_created", "status", "created_at"),
        Index("ix_app_reviews_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="published", server_default="published"
    )
    moderation_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class AiErrorReport(Base, TimestampMixin):
    """Жалоба пользователя на AI-ответ с автоматически приложенным контекстом."""

    __tablename__ = "ai_error_reports"
    __table_args__ = (
        CheckConstraint(
            "status IN ('new', 'reviewed', 'resolved', 'dismissed')", name="status_valid"
        ),
        Index("ix_ai_error_reports_user_created", "user_id", "created_at"),
        Index("ix_ai_error_reports_status", "status"),
        Index("ix_ai_error_reports_ticket_id", "ticket_id"),
        Index("ix_ai_error_reports_tutor_session_id", "tutor_session_id"),
        Index("ix_ai_error_reports_tutor_message_id", "tutor_message_id"),
        Index("ix_ai_error_reports_task_id", "task_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    ticket_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("support_tickets.id", ondelete="SET NULL"), nullable=True
    )
    tutor_session_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_sessions.id", ondelete="SET NULL"), nullable=True
    )
    tutor_message_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_messages.id", ondelete="SET NULL"), nullable=True
    )
    task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[Optional[list[Any]]] = mapped_column(JSONVariant, nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    message_created_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    context_version: Mapped[str] = mapped_column(
        String(16), nullable=False, default="v1", server_default="v1"
    )
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="new", server_default="new"
    )
    admin_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class AiQualityEvent(Base, CreatedAtMixin):
    """Событие контроля качества AI (автоматическое или ручное)."""

    __tablename__ = "ai_quality_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('answer_leak_guard', 'evaluator_conflict', 'verification_conflict', "
            "'invalid_ai_response', 'hallucinated_source', 'manual_review', 'user_report', 'other')",
            name="event_type_valid",
        ),
        CheckConstraint("severity IN ('low', 'medium', 'high')", name="severity_valid"),
        CheckConstraint("status IN ('open', 'reviewed', 'resolved')", name="status_valid"),
        Index("ix_ai_quality_events_user_created", "user_id", "created_at"),
        Index("ix_ai_quality_events_event_type", "event_type"),
        Index("ix_ai_quality_events_status_created", "status", "created_at"),
        Index("ix_ai_quality_events_tutor_session_id", "tutor_session_id"),
        Index("ix_ai_quality_events_tutor_message_id", "tutor_message_id"),
        Index("ix_ai_quality_events_task_id", "task_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(
        String(8), nullable=False, default="medium", server_default="medium"
    )
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    tutor_session_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_sessions.id", ondelete="SET NULL"), nullable=True
    )
    tutor_message_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_messages.id", ondelete="SET NULL"), nullable=True
    )
    task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    details: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="open", server_default="open"
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)


# ---------------------------------------------------------------------------
# Биллинг (2.4)
# ---------------------------------------------------------------------------


class SubscriptionPlan(Base, TimestampMixin):
    """Тариф (free/pro/family). Цены — в минимальных единицах валюты."""

    __tablename__ = "subscription_plans"
    __table_args__ = (
        CheckConstraint("code IN ('free', 'pro', 'family')", name="code_valid"),
        CheckConstraint(
            "price_monthly_cents IS NULL OR price_monthly_cents >= 0",
            name="price_monthly_non_negative",
        ),
        CheckConstraint(
            "price_yearly_cents IS NULL OR price_yearly_cents >= 0",
            name="price_yearly_non_negative",
        ),
        CheckConstraint("trial_days >= 0", name="trial_days_non_negative"),
        CheckConstraint("sort_order >= 0", name="sort_order_non_negative"),
        Index("ix_subscription_plans_active_sort", "is_active", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    currency: Mapped[str] = mapped_column(
        String(8), nullable=False, default="RUB", server_default="RUB"
    )
    price_monthly_cents: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    price_yearly_cents: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    trial_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    features: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    limits: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    region_prices: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    google_play_product_monthly: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    google_play_product_yearly: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    is_placeholder_pricing: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )


class Subscription(Base, TimestampMixin):
    """Подписка пользователя на тариф. Источник истины для effective plan."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('trialing', 'active', 'past_due', 'canceled', 'expired')",
            name="status_valid",
        ),
        CheckConstraint("billing_period IN ('monthly', 'yearly')", name="billing_period_valid"),
        CheckConstraint("provider IN ('mock', 'google_play', 'manual')", name="provider_valid"),
        Index("ix_subscriptions_user_status", "user_id", "status"),
        Index("ix_subscriptions_provider_subscription", "provider", "provider_subscription_id"),
        Index("ix_subscriptions_plan_id", "plan_id"),
        Index("ix_subscriptions_status_period_end", "status", "current_period_end"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("subscription_plans.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    billing_period: Mapped[str] = mapped_column(String(8), nullable=False, default="monthly")
    provider: Mapped[str] = mapped_column(String(16), nullable=False, default="mock")
    provider_subscription_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    current_period_start: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    current_period_end: Mapped[datetime] = mapped_column(TZDateTime, nullable=False)
    trial_end: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )
    canceled_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    auto_renew: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    last_payment_status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    plan: Mapped["SubscriptionPlan"] = relationship(lazy="selectin")


class Payment(Base, TimestampMixin):
    """Платёж (mock/google_play/manual). Без данных банковских карт."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("provider IN ('mock', 'google_play', 'manual')", name="provider_valid"),
        CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed', 'refunded')", name="status_valid"
        ),
        CheckConstraint("amount_cents >= 0", name="amount_non_negative"),
        Index("ix_payments_user_created", "user_id", "created_at"),
        Index("ix_payments_subscription_id", "subscription_id"),
        Index("ix_payments_status", "status"),
        Index(
            "uq_payments_provider_payment_id",
            "provider",
            "provider_payment_id",
            unique=True,
            postgresql_where=sa_text("provider_payment_id IS NOT NULL"),
            sqlite_where=sa_text("provider_payment_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    subscription_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="RUB")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    period_start: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    period_end: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    failure_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    receipt: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)


class UserEntitlement(Base, TimestampMixin):
    """История/снимок прав пользователя (пересчитывается из подписки)."""

    __tablename__ = "user_entitlements"
    __table_args__ = (
        CheckConstraint(
            "source IN ('free', 'subscription', 'admin_grant')", name="source_valid"
        ),
        Index("ix_user_entitlements_user_active", "user_id", "is_active"),
        Index("ix_user_entitlements_subscription_id", "subscription_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    plan_code: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="free", server_default="free"
    )
    subscription_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    valid_from: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)
    valid_until: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    features_override: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    limits_override: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )


class UsageCounter(Base):
    """Счётчик квот: user/metric/period/period_start → used."""

    __tablename__ = "usage_counters"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "metric", "period", "period_start", name="uq_usage_counters_user_metric_period"
        ),
        CheckConstraint(
            "metric IN ('ai_messages', 'diagnostics', 'catalog_attempts')", name="metric_valid"
        ),
        CheckConstraint("period IN ('day', 'month')", name="period_valid"),
        CheckConstraint("used >= 0", name="used_non_negative"),
        Index("ix_usage_counters_user_metric_period", "user_id", "metric", "period"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    period: Mapped[str] = mapped_column(String(8), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    used: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class BillingEvent(Base, CreatedAtMixin):
    """Аудит биллинга и идемпотентность webhook (provider/provider_event_id)."""

    __tablename__ = "billing_events"
    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_event_id", name="uq_billing_events_provider_event"
        ),
        Index("ix_billing_events_user_created", "user_id", "created_at"),
        Index("ix_billing_events_subscription_id", "subscription_id"),
        Index("ix_billing_events_event_type", "event_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    subscription_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    provider_event_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)


# ---------------------------------------------------------------------------
# Skill Graph и диагностика (2.5)
# ---------------------------------------------------------------------------


class SkillNode(Base, TimestampMixin):
    """Узел графа навыков (домен или навык). id — serial int."""

    __tablename__ = "skill_nodes"
    __table_args__ = (
        CheckConstraint("exam_type IS NULL OR exam_type IN ('oge', 'ege')", name="exam_type_valid"),
        CheckConstraint("difficulty BETWEEN 1 AND 5", name="difficulty_range"),
        CheckConstraint("kind IN ('domain', 'skill')", name="kind_valid"),
        CheckConstraint("order_index >= 0", name="order_index_non_negative"),
        Index("ix_skill_nodes_exam_subject_order", "exam_type", "subject_code", "order_index"),
        Index("ix_skill_nodes_parent_id", "parent_id"),
        Index("ix_skill_nodes_topic_id", "topic_id"),
        Index("ix_skill_nodes_is_active", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    subject_code: Mapped[str] = mapped_column(
        String(32), nullable=False, default="math", server_default="math"
    )
    exam_type: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    parent_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("skill_nodes.id", ondelete="SET NULL"), nullable=True
    )
    topic_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("topics.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    difficulty: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=2, server_default="2"
    )
    kind: Mapped[str] = mapped_column(
        String(8), nullable=False, default="skill", server_default="skill"
    )
    mastery_criteria: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )

    topic: Mapped[Optional["Topic"]] = relationship(lazy="selectin")  # type: ignore[name-defined]  # noqa: F821


class SkillDependency(Base):
    """Ребро графа: skill зависит от prerequisite."""

    __tablename__ = "skill_dependencies"
    __table_args__ = (
        UniqueConstraint("skill_id", "prerequisite_id", name="uq_skill_dependencies_pair"),
        CheckConstraint("skill_id != prerequisite_id", name="different_skills"),
        CheckConstraint("strength IN ('required', 'recommended')", name="strength_valid"),
        Index("ix_skill_dependencies_skill_id", "skill_id"),
        Index("ix_skill_dependencies_prerequisite_id", "prerequisite_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    skill_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skill_nodes.id", ondelete="CASCADE"), nullable=False
    )
    prerequisite_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skill_nodes.id", ondelete="CASCADE"), nullable=False
    )
    strength: Mapped[str] = mapped_column(
        String(12), nullable=False, default="required", server_default="required"
    )

    skill: Mapped["SkillNode"] = relationship(
        foreign_keys=[skill_id], lazy="selectin"
    )
    prerequisite: Mapped["SkillNode"] = relationship(
        foreign_keys=[prerequisite_id], lazy="selectin"
    )


class TaskSkillLink(Base):
    """Привязка задания к навыку (многие-ко-многим с весом)."""

    __tablename__ = "task_skill_links"
    __table_args__ = (
        UniqueConstraint("task_id", "skill_id", name="uq_task_skill_links_task_skill"),
        CheckConstraint("weight >= 0", name="weight_non_negative"),
        Index("ix_task_skill_links_task_id", "task_id"),
        Index("ix_task_skill_links_skill_id", "skill_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    skill_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skill_nodes.id", ondelete="CASCADE"), nullable=False
    )
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1.0")
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )

    skill: Mapped["SkillNode"] = relationship(lazy="selectin")


class QuestionCalibration(Base):
    """Elo-подобная калибровка сложности задания (task_id — PK)."""

    __tablename__ = "question_calibrations"
    __table_args__ = (
        CheckConstraint("attempts_count >= 0", name="attempts_count_non_negative"),
        CheckConstraint("correct_count >= 0", name="correct_count_non_negative"),
        CheckConstraint("correct_count <= attempts_count", name="correct_count_range"),
        CheckConstraint("guessing_c >= 0 AND guessing_c <= 1", name="guessing_c_range"),
        CheckConstraint("discrimination_a > 0", name="discrimination_a_positive"),
        CheckConstraint("avg_time_ms IS NULL OR avg_time_ms >= 0", name="avg_time_ms_non_negative"),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    difficulty_b: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    discrimination_a: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default="1.0"
    )
    guessing_c: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    attempts_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    correct_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    avg_time_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    calibration_version: Mapped[str] = mapped_column(
        String(16), nullable=False, default="elo-v1", server_default="elo-v1"
    )
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class SkillMastery(Base):
    """Текущая оценка навыка пользователя (Bayesian mastery)."""

    __tablename__ = "skill_mastery"
    __table_args__ = (
        UniqueConstraint("user_id", "skill_id", name="uq_skill_mastery_user_skill"),
        CheckConstraint("mastery >= 0 AND mastery <= 1", name="mastery_range"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("correct >= 0", name="correct_non_negative"),
        CheckConstraint("correct <= attempts", name="correct_range"),
        Index("ix_skill_mastery_user_id", "user_id"),
        Index("ix_skill_mastery_skill_id", "skill_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    skill_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skill_nodes.id", ondelete="CASCADE"), nullable=False
    )
    mastery: Mapped[float] = mapped_column(Float, nullable=False, default=0.5, server_default="0.5")
    confidence: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    correct: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_assessed_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    skill: Mapped["SkillNode"] = relationship(lazy="selectin")


class SkillMasteryHistory(Base, CreatedAtMixin):
    """Динамика mastery/confidence по навыку."""

    __tablename__ = "skill_mastery_history"
    __table_args__ = (
        CheckConstraint("mastery >= 0 AND mastery <= 1", name="mastery_range"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint(
            "source IN ('diagnostic', 'attempt', 'manual')", name="source_valid"
        ),
        Index("ix_skill_mastery_history_user_skill_created", "user_id", "skill_id", "created_at"),
        Index("ix_skill_mastery_history_skill_id", "skill_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    skill_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skill_nodes.id", ondelete="CASCADE"), nullable=False
    )
    mastery: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    source: Mapped[str] = mapped_column(String(16), nullable=False)


class DiagnosticQuestionHistory(Base):
    """Журнал адаптивного подбора вопросов диагностики."""

    __tablename__ = "diagnostic_question_history"
    __table_args__ = (
        UniqueConstraint(
            "session_id", "task_id", name="uq_diagnostic_question_history_session_task"
        ),
        CheckConstraint("order_index >= 0", name="order_index_non_negative"),
        CheckConstraint(
            "predicted_correct_prob IS NULL OR "
            "(predicted_correct_prob >= 0 AND predicted_correct_prob <= 1)",
            name="predicted_prob_range",
        ),
        CheckConstraint(
            "response_time_ms IS NULL OR response_time_ms >= 0", name="response_time_non_negative"
        ),
        Index("ix_diagnostic_question_history_session_id", "session_id"),
        Index("ix_diagnostic_question_history_task_id", "task_id"),
        Index("ix_diagnostic_question_history_skill_id", "skill_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("diagnostic_sessions.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    skill_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("skill_nodes.id", ondelete="SET NULL"), nullable=True
    )
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    selection_strategy: Mapped[str] = mapped_column(String(48), nullable=False)
    selection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    predicted_correct_prob: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    info_gain: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ability_before: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ability_after: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    served_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, default=utcnow)
    answered_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    response_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_correct: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    evidence_weight: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    skill: Mapped[Optional["SkillNode"]] = relationship(lazy="selectin")


# ---------------------------------------------------------------------------
# Verification Engine (2.6)
# ---------------------------------------------------------------------------


class VerificationRule(Base, TimestampMixin):
    """Структурированное правило проверки ответа (SymPy/критерии/домен)."""

    __tablename__ = "verification_rules"
    __table_args__ = (
        CheckConstraint(
            "rule_type IN ('sympy_expression', 'equation_roots', 'symbolic_equivalence', "
            "'numeric_tolerance', 'criteria_check', 'domain_check')",
            name="rule_type_valid",
        ),
        CheckConstraint("source IN ('authored', 'official', 'admin')", name="source_valid"),
        Index("ix_verification_rules_task_active", "task_id", "is_active"),
        Index("ix_verification_rules_is_active", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True
    )
    subject_code: Mapped[str] = mapped_column(
        String(32), nullable=False, default="math", server_default="math"
    )
    rule_type: Mapped[str] = mapped_column(String(32), nullable=False)
    expression: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    variable: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    expected: Mapped[Optional[Any]] = mapped_column(JSONVariant, nullable=True)
    config: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="authored", server_default="authored"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )


class VerificationResult(Base, TimestampMixin):
    """Сохранённый результат Verification Engine (для истории/ручного ревью)."""

    __tablename__ = "verification_results"
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint(
            "verification_method IN ('official_reference', 'reference_answer', 'programmatic', "
            "'rule_based', 'rag_source', 'ai_review', 'manual_review', 'unverified')",
            name="method_valid",
        ),
        CheckConstraint(
            "verification_level IS NULL OR verification_level BETWEEN 1 AND 5",
            name="verification_level_range",
        ),
        CheckConstraint("status IN ('confirmed', 'needs_review', 'overridden')", name="status_valid"),
        Index("ix_verification_results_task_created", "task_id", "created_at"),
        Index("ix_verification_results_user_created", "user_id", "created_at"),
        Index("ix_verification_results_status", "status"),
        Index("ix_verification_results_attempt_id", "attempt_id"),
        Index("ix_verification_results_tutor_session_id", "tutor_session_id"),
        Index("ix_verification_results_tutor_message_id", "tutor_message_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True
    )
    attempt_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("task_attempts.id", ondelete="SET NULL"), nullable=True
    )
    tutor_session_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_sessions.id", ondelete="SET NULL"), nullable=True
    )
    tutor_message_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tutor_messages.id", ondelete="SET NULL"), nullable=True
    )
    answer_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    verification_method: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unverified", server_default="unverified"
    )
    verification_level: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    reference_answer: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sources: Mapped[Optional[list[Any]]] = mapped_column(JSONVariant, nullable=True)
    warnings: Mapped[Optional[list[Any]]] = mapped_column(JSONVariant, nullable=True)
    dimensions: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    requires_manual_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="confirmed", server_default="confirmed"
    )
    reviewed_by_admin_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)
    review_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# ---------------------------------------------------------------------------
# Admin и аудит (2.7)
# ---------------------------------------------------------------------------


class AdminUser(Base, TimestampMixin):
    """Администратор админ-панели (отдельная таблица, не users)."""

    __tablename__ = "admin_users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('superadmin', 'support', 'analyst', 'content_manager')", name="role_valid"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(60), nullable=False)
    role: Mapped[str] = mapped_column(
        String(20), nullable=False, default="support", server_default="support"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(TZDateTime, nullable=True)


class AdminAuditLog(Base, CreatedAtMixin):
    """Аудит действий администраторов (каждое mutate-действие)."""

    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        Index("ix_admin_audit_logs_admin_created", "admin_id", "created_at"),
        Index("ix_admin_audit_logs_entity", "entity_type", "entity_id"),
        Index("ix_admin_audit_logs_action", "action"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    admin_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    admin_email: Mapped[str] = mapped_column(String(254), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    details: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


__all__ = [
    "AdminAuditLog",
    "AdminUser",
    "AiErrorReport",
    "AiQualityEvent",
    "AppReview",
    "BillingEvent",
    "DiagnosticQuestionHistory",
    "FamilyGroup",
    "FamilyLinkEvent",
    "FamilyMember",
    "Feedback",
    "Notification",
    "ParentStudentLink",
    "ParentalPermission",
    "Payment",
    "QuestionCalibration",
    "SkillDependency",
    "SkillMastery",
    "SkillMasteryHistory",
    "SkillNode",
    "Subscription",
    "SubscriptionPlan",
    "SupportAttachment",
    "SupportMessage",
    "SupportTicket",
    "TaskSkillLink",
    "UsageCounter",
    "UserEntitlement",
    "VerificationResult",
    "VerificationRule",
]
