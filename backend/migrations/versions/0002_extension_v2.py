"""extension v2: family, notifications, support, billing, skills, verification, admin.

Добавляет 30 новых таблиц и расширяет существующие (users.role → +parent,
tutor_sessions, tutor_messages, task_attempts, diagnostic_sessions).
Данные не удаляются; для новых NOT NULL колонок существующих таблиц задан
server_default (только tutor_sessions.duration_ms).

Revision ID: 0002_extension_v2
Revises: 0001
Create Date: 2026-12-23 16:10:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002_extension_v2"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# JSONB на PostgreSQL, JSON на SQLite — как app.db.base.JSONVariant.
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    # ------------------------------------------------------------------
    # Admin (создаётся первым: на admin_users ссылаются support_messages и
    # verification_results)
    # ------------------------------------------------------------------
    op.create_table(
        "admin_users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=60), nullable=False),
        sa.Column("role", sa.String(length=20), server_default="support", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('superadmin', 'support', 'analyst', 'content_manager')",
            name=op.f("ck_admin_users_role_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_users")),
        sa.UniqueConstraint("email", name=op.f("uq_admin_users_email")),
    )

    # ------------------------------------------------------------------
    # Семья (2.1)
    # ------------------------------------------------------------------
    op.create_table(
        "family_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_family_groups_name_not_empty")),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_family_groups_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_family_groups")),
    )
    op.create_index("ix_family_groups_owner_user_id", "family_groups", ["owner_user_id"], unique=False)

    op.create_table(
        "family_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("family_group_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("member_role", sa.String(length=8), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "member_role IN ('parent', 'child')", name=op.f("ck_family_members_member_role_valid")
        ),
        sa.ForeignKeyConstraint(
            ["family_group_id"],
            ["family_groups.id"],
            name=op.f("fk_family_members_family_group_id_family_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_family_members_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_family_members")),
        sa.UniqueConstraint("family_group_id", "user_id", name="uq_family_members_group_user"),
    )
    op.create_index("ix_family_members_family_group_id", "family_members", ["family_group_id"], unique=False)
    op.create_index("ix_family_members_user_id", "family_members", ["user_id"], unique=False)

    op.create_table(
        "parent_student_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("parent_user_id", sa.Uuid(), nullable=False),
        sa.Column("student_user_id", sa.Uuid(), nullable=False),
        sa.Column("family_group_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending_student", nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("parent_consent_accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("parent_consent_version", sa.String(length=16), server_default="v1", nullable=False),
        sa.Column("student_consent_accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("student_consent_version", sa.String(length=16), nullable=True),
        sa.Column("share_history", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending_student', 'active', 'rejected', 'revoked')",
            name=op.f("ck_parent_student_links_status_valid"),
        ),
        sa.CheckConstraint(
            "parent_user_id != student_user_id",
            name=op.f("ck_parent_student_links_different_users"),
        ),
        sa.ForeignKeyConstraint(
            ["family_group_id"],
            ["family_groups.id"],
            name=op.f("fk_parent_student_links_family_group_id_family_groups"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["parent_user_id"],
            ["users.id"],
            name=op.f("fk_parent_student_links_parent_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by_user_id"],
            ["users.id"],
            name=op.f("fk_parent_student_links_revoked_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["student_user_id"],
            ["users.id"],
            name=op.f("fk_parent_student_links_student_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parent_student_links")),
    )
    op.create_index(
        "uq_parent_student_links_active_pair",
        "parent_student_links",
        ["parent_user_id", "student_user_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending_student', 'active')"),
        sqlite_where=sa.text("status IN ('pending_student', 'active')"),
    )
    op.create_index(
        "ix_parent_student_links_family_group_id",
        "parent_student_links",
        ["family_group_id"],
        unique=False,
    )
    op.create_index(
        "ix_parent_student_links_parent_user_id",
        "parent_student_links",
        ["parent_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_parent_student_links_status", "parent_student_links", ["status"], unique=False
    )
    op.create_index(
        "ix_parent_student_links_student_user_id",
        "parent_student_links",
        ["student_user_id"],
        unique=False,
    )

    op.create_table(
        "parental_permissions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("link_id", sa.Uuid(), nullable=False),
        sa.Column("view_progress", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("view_diagnostics", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("view_plan", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("view_tutor_history", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("view_statistics", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("receive_notifications", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by_user_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["link_id"],
            ["parent_student_links.id"],
            name=op.f("fk_parental_permissions_link_id_parent_student_links"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name=op.f("fk_parental_permissions_updated_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parental_permissions")),
        sa.UniqueConstraint("link_id", name=op.f("uq_parental_permissions_link_id")),
    )
    op.create_index("ix_parental_permissions_link_id", "parental_permissions", ["link_id"], unique=False)
    op.create_index(
        "ix_parental_permissions_updated_by_user_id",
        "parental_permissions",
        ["updated_by_user_id"],
        unique=False,
    )

    op.create_table(
        "family_link_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("link_id", sa.Uuid(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("event", sa.String(length=24), nullable=False),
        sa.Column("details", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "event IN ('requested', 'accepted', 'rejected', 'revoked', 'permissions_changed')",
            name=op.f("ck_family_link_events_event_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_family_link_events_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["link_id"],
            ["parent_student_links.id"],
            name=op.f("fk_family_link_events_link_id_parent_student_links"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_family_link_events")),
    )
    op.create_index(
        "ix_family_link_events_actor_user_id", "family_link_events", ["actor_user_id"], unique=False
    )
    op.create_index(
        "ix_family_link_events_link_created", "family_link_events", ["link_id", "created_at"], unique=False
    )

    # ------------------------------------------------------------------
    # Уведомления (2.2)
    # ------------------------------------------------------------------
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("data", JSON_TYPE, nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "type IN ('diagnostic_completed', 'tutor_solved', 'ticket_reply', "
            "'subscription_activated', 'subscription_canceled', 'report_ready', 'family_link')",
            name=op.f("ck_notifications_type_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notifications_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(
        "ix_notifications_user_created", "notifications", ["user_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_notifications_user_read_created",
        "notifications",
        ["user_id", "read_at", "created_at"],
        unique=False,
    )

    # ------------------------------------------------------------------
    # Обратная связь и поддержка (2.3)
    # ------------------------------------------------------------------
    op.create_table(
        "support_attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "size_bytes >= 0", name=op.f("ck_support_attachments_size_bytes_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_support_attachments_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_attachments")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_support_attachments_storage_key")),
    )
    op.create_index("ix_support_attachments_user_id", "support_attachments", ["user_id"], unique=False)

    op.create_table(
        "feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("rating", sa.SmallInteger(), nullable=True),
        sa.Column("attachment_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="new", nullable=False),
        sa.Column("admin_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "category IN ('suggestion', 'bug', 'content', 'other')",
            name=op.f("ck_feedback_category_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('new', 'reviewed', 'archived')", name=op.f("ck_feedback_status_valid")
        ),
        sa.CheckConstraint(
            "rating IS NULL OR (rating BETWEEN 1 AND 5)", name=op.f("ck_feedback_rating_range")
        ),
        sa.ForeignKeyConstraint(
            ["attachment_id"],
            ["support_attachments.id"],
            name=op.f("fk_feedback_attachment_id_support_attachments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_feedback_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback")),
    )
    op.create_index("ix_feedback_status", "feedback", ["status"], unique=False)
    op.create_index("ix_feedback_user_created", "feedback", ["user_id", "created_at"], unique=False)

    op.create_table(
        "support_tickets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("ticket_number", sa.String(length=24), nullable=False),
        sa.Column("category", sa.String(length=20), nullable=False),
        sa.Column("subject", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="new", nullable=False),
        sa.Column("priority", sa.String(length=8), server_default="normal", nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("tutor_session_id", sa.Uuid(), nullable=True),
        sa.Column("ai_error_report_id", sa.Uuid(), nullable=True),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "category IN ('improvement', 'bug', 'ai_answer', 'task_question', 'payment', "
            "'technical', 'other')",
            name=op.f("ck_support_tickets_category_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('new', 'in_progress', 'waiting_user', 'resolved', 'closed')",
            name=op.f("ck_support_tickets_status_valid"),
        ),
        sa.CheckConstraint(
            "priority IN ('low', 'normal', 'high')", name=op.f("ck_support_tickets_priority_valid")
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_support_tickets_task_id_tasks"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tutor_session_id"],
            ["tutor_sessions.id"],
            name=op.f("fk_support_tickets_tutor_session_id_tutor_sessions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_support_tickets_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_tickets")),
        sa.UniqueConstraint("ticket_number", name=op.f("uq_support_tickets_ticket_number")),
    )
    op.create_index(
        "ix_support_tickets_ai_error_report_id", "support_tickets", ["ai_error_report_id"], unique=False
    )
    op.create_index("ix_support_tickets_category", "support_tickets", ["category"], unique=False)
    op.create_index("ix_support_tickets_status", "support_tickets", ["status"], unique=False)
    op.create_index("ix_support_tickets_task_id", "support_tickets", ["task_id"], unique=False)
    op.create_index(
        "ix_support_tickets_tutor_session_id", "support_tickets", ["tutor_session_id"], unique=False
    )
    op.create_index(
        "ix_support_tickets_user_created", "support_tickets", ["user_id", "created_at"], unique=False
    )

    op.create_table(
        "support_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("ticket_id", sa.Uuid(), nullable=False),
        sa.Column("author_role", sa.String(length=8), nullable=False),
        sa.Column("author_user_id", sa.Uuid(), nullable=True),
        sa.Column("author_admin_id", sa.Uuid(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_internal_note", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("attachment_ids", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "author_role IN ('user', 'admin')", name=op.f("ck_support_messages_author_role_valid")
        ),
        sa.ForeignKeyConstraint(
            ["author_admin_id"],
            ["admin_users.id"],
            name=op.f("fk_support_messages_author_admin_id_admin_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["author_user_id"],
            ["users.id"],
            name=op.f("fk_support_messages_author_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name=op.f("fk_support_messages_ticket_id_support_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_messages")),
    )
    op.create_index(
        "ix_support_messages_author_admin_id", "support_messages", ["author_admin_id"], unique=False
    )
    op.create_index(
        "ix_support_messages_author_user_id", "support_messages", ["author_user_id"], unique=False
    )
    op.create_index(
        "ix_support_messages_ticket_created", "support_messages", ["ticket_id", "created_at"], unique=False
    )

    op.create_table(
        "app_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=12), server_default="published", nullable=False),
        sa.Column("moderation_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name=op.f("ck_app_reviews_rating_range")),
        sa.CheckConstraint(
            "status IN ('published', 'hidden')", name=op.f("ck_app_reviews_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_app_reviews_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_reviews")),
    )
    op.create_index(
        "ix_app_reviews_status_created", "app_reviews", ["status", "created_at"], unique=False
    )
    op.create_index("ix_app_reviews_user_id", "app_reviews", ["user_id"], unique=False)

    op.create_table(
        "ai_error_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("ticket_id", sa.Uuid(), nullable=True),
        sa.Column("tutor_session_id", sa.Uuid(), nullable=True),
        sa.Column("tutor_message_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("message_text", sa.Text(), nullable=False),
        sa.Column("sources", JSON_TYPE, nullable=True),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=True),
        sa.Column("message_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("context_version", sa.String(length=16), server_default="v1", nullable=False),
        sa.Column("status", sa.String(length=12), server_default="new", nullable=False),
        sa.Column("admin_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('new', 'reviewed', 'resolved', 'dismissed')",
            name=op.f("ck_ai_error_reports_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_ai_error_reports_task_id_tasks"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name=op.f("fk_ai_error_reports_ticket_id_support_tickets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tutor_message_id"],
            ["tutor_messages.id"],
            name=op.f("fk_ai_error_reports_tutor_message_id_tutor_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tutor_session_id"],
            ["tutor_sessions.id"],
            name=op.f("fk_ai_error_reports_tutor_session_id_tutor_sessions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_ai_error_reports_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_error_reports")),
    )
    op.create_index(
        "ix_ai_error_reports_status", "ai_error_reports", ["status"], unique=False
    )
    op.create_index(
        "ix_ai_error_reports_task_id", "ai_error_reports", ["task_id"], unique=False
    )
    op.create_index(
        "ix_ai_error_reports_ticket_id", "ai_error_reports", ["ticket_id"], unique=False
    )
    op.create_index(
        "ix_ai_error_reports_tutor_message_id", "ai_error_reports", ["tutor_message_id"], unique=False
    )
    op.create_index(
        "ix_ai_error_reports_tutor_session_id", "ai_error_reports", ["tutor_session_id"], unique=False
    )
    op.create_index(
        "ix_ai_error_reports_user_created", "ai_error_reports", ["user_id", "created_at"], unique=False
    )

    op.create_table(
        "ai_quality_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=8), server_default="medium", nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("tutor_session_id", sa.Uuid(), nullable=True),
        sa.Column("tutor_message_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=True),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), nullable=True),
        sa.Column("details", JSON_TYPE, nullable=True),
        sa.Column("status", sa.String(length=12), server_default="open", nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('answer_leak_guard', 'evaluator_conflict', 'verification_conflict', "
            "'invalid_ai_response', 'hallucinated_source', 'manual_review', 'user_report', 'other')",
            name=op.f("ck_ai_quality_events_event_type_valid"),
        ),
        sa.CheckConstraint(
            "severity IN ('low', 'medium', 'high')", name=op.f("ck_ai_quality_events_severity_valid")
        ),
        sa.CheckConstraint(
            "status IN ('open', 'reviewed', 'resolved')", name=op.f("ck_ai_quality_events_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_ai_quality_events_task_id_tasks"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tutor_message_id"],
            ["tutor_messages.id"],
            name=op.f("fk_ai_quality_events_tutor_message_id_tutor_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tutor_session_id"],
            ["tutor_sessions.id"],
            name=op.f("fk_ai_quality_events_tutor_session_id_tutor_sessions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_ai_quality_events_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_quality_events")),
    )
    op.create_index(
        "ix_ai_quality_events_event_type", "ai_quality_events", ["event_type"], unique=False
    )
    op.create_index("ix_ai_quality_events_status_created", "ai_quality_events", ["status", "created_at"], unique=False)
    op.create_index("ix_ai_quality_events_task_id", "ai_quality_events", ["task_id"], unique=False)
    op.create_index(
        "ix_ai_quality_events_tutor_message_id", "ai_quality_events", ["tutor_message_id"], unique=False
    )
    op.create_index(
        "ix_ai_quality_events_tutor_session_id", "ai_quality_events", ["tutor_session_id"], unique=False
    )
    op.create_index(
        "ix_ai_quality_events_user_created", "ai_quality_events", ["user_id", "created_at"], unique=False
    )

    # ------------------------------------------------------------------
    # Биллинг (2.4)
    # ------------------------------------------------------------------
    op.create_table(
        "subscription_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("currency", sa.String(length=8), server_default="RUB", nullable=False),
        sa.Column("price_monthly_cents", sa.Integer(), nullable=True),
        sa.Column("price_yearly_cents", sa.Integer(), nullable=True),
        sa.Column("trial_days", sa.Integer(), server_default="0", nullable=False),
        sa.Column("features", JSON_TYPE, nullable=False),
        sa.Column("limits", JSON_TYPE, nullable=False),
        sa.Column("region_prices", JSON_TYPE, nullable=True),
        sa.Column("google_play_product_monthly", sa.String(length=100), nullable=True),
        sa.Column("google_play_product_yearly", sa.String(length=100), nullable=True),
        sa.Column("is_placeholder_pricing", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "code IN ('free', 'pro', 'family')", name=op.f("ck_subscription_plans_code_valid")
        ),
        sa.CheckConstraint(
            "price_monthly_cents IS NULL OR price_monthly_cents >= 0",
            name=op.f("ck_subscription_plans_price_monthly_non_negative"),
        ),
        sa.CheckConstraint(
            "price_yearly_cents IS NULL OR price_yearly_cents >= 0",
            name=op.f("ck_subscription_plans_price_yearly_non_negative"),
        ),
        sa.CheckConstraint("trial_days >= 0", name=op.f("ck_subscription_plans_trial_days_non_negative")),
        sa.CheckConstraint("sort_order >= 0", name=op.f("ck_subscription_plans_sort_order_non_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscription_plans")),
        sa.UniqueConstraint("code", name=op.f("uq_subscription_plans_code")),
    )
    op.create_index(
        "ix_subscription_plans_active_sort", "subscription_plans", ["is_active", "sort_order"], unique=False
    )

    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("plan_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("billing_period", sa.String(length=8), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("provider_subscription_id", sa.String(length=200), nullable=True),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trial_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("canceled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("auto_renew", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_payment_status", sa.String(length=20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('trialing', 'active', 'past_due', 'canceled', 'expired')",
            name=op.f("ck_subscriptions_status_valid"),
        ),
        sa.CheckConstraint(
            "billing_period IN ('monthly', 'yearly')",
            name=op.f("ck_subscriptions_billing_period_valid"),
        ),
        sa.CheckConstraint(
            "provider IN ('mock', 'google_play', 'manual')", name=op.f("ck_subscriptions_provider_valid")
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["subscription_plans.id"],
            name=op.f("fk_subscriptions_plan_id_subscription_plans"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_subscriptions_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscriptions")),
    )
    op.create_index("ix_subscriptions_plan_id", "subscriptions", ["plan_id"], unique=False)
    op.create_index(
        "ix_subscriptions_provider_subscription",
        "subscriptions",
        ["provider", "provider_subscription_id"],
        unique=False,
    )
    op.create_index(
        "ix_subscriptions_status_period_end",
        "subscriptions",
        ["status", "current_period_end"],
        unique=False,
    )
    op.create_index(
        "ix_subscriptions_user_status", "subscriptions", ["user_id", "status"], unique=False
    )

    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("provider_payment_id", sa.String(length=200), nullable=True),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("receipt", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "provider IN ('mock', 'google_play', 'manual')", name=op.f("ck_payments_provider_valid")
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed', 'refunded')", name=op.f("ck_payments_status_valid")
        ),
        sa.CheckConstraint("amount_cents >= 0", name=op.f("ck_payments_amount_non_negative")),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("fk_payments_subscription_id_subscriptions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_payments_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
    )
    op.create_index("ix_payments_status", "payments", ["status"], unique=False)
    op.create_index("ix_payments_subscription_id", "payments", ["subscription_id"], unique=False)
    op.create_index("ix_payments_user_created", "payments", ["user_id", "created_at"], unique=False)
    op.create_index(
        "uq_payments_provider_payment_id",
        "payments",
        ["provider", "provider_payment_id"],
        unique=True,
        postgresql_where=sa.text("provider_payment_id IS NOT NULL"),
        sqlite_where=sa.text("provider_payment_id IS NOT NULL"),
    )

    op.create_table(
        "user_entitlements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("plan_code", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), server_default="free", nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("features_override", JSON_TYPE, nullable=True),
        sa.Column("limits_override", JSON_TYPE, nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "source IN ('free', 'subscription', 'admin_grant')",
            name=op.f("ck_user_entitlements_source_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("fk_user_entitlements_subscription_id_subscriptions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_entitlements_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_entitlements")),
    )
    op.create_index(
        "ix_user_entitlements_subscription_id", "user_entitlements", ["subscription_id"], unique=False
    )
    op.create_index(
        "ix_user_entitlements_user_active", "user_entitlements", ["user_id", "is_active"], unique=False
    )

    op.create_table(
        "usage_counters",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("metric", sa.String(length=32), nullable=False),
        sa.Column("period", sa.String(length=8), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("used", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "metric IN ('ai_messages', 'diagnostics', 'catalog_attempts')",
            name=op.f("ck_usage_counters_metric_valid"),
        ),
        sa.CheckConstraint("period IN ('day', 'month')", name=op.f("ck_usage_counters_period_valid")),
        sa.CheckConstraint("used >= 0", name=op.f("ck_usage_counters_used_non_negative")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_usage_counters_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_counters")),
        sa.UniqueConstraint(
            "user_id", "metric", "period", "period_start", name="uq_usage_counters_user_metric_period"
        ),
    )
    op.create_index(
        "ix_usage_counters_user_metric_period",
        "usage_counters",
        ["user_id", "metric", "period"],
        unique=False,
    )

    op.create_table(
        "billing_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=16), nullable=True),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("provider_event_id", sa.String(length=200), nullable=True),
        sa.Column("payload", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("fk_billing_events_subscription_id_subscriptions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_billing_events_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_billing_events")),
        sa.UniqueConstraint("provider", "provider_event_id", name="uq_billing_events_provider_event"),
    )
    op.create_index(
        "ix_billing_events_event_type", "billing_events", ["event_type"], unique=False
    )
    op.create_index(
        "ix_billing_events_subscription_id", "billing_events", ["subscription_id"], unique=False
    )
    op.create_index(
        "ix_billing_events_user_created", "billing_events", ["user_id", "created_at"], unique=False
    )

    # ------------------------------------------------------------------
    # Skill Graph и диагностика (2.5)
    # ------------------------------------------------------------------
    op.create_table(
        "skill_nodes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("subject_code", sa.String(length=32), server_default="math", nullable=False),
        sa.Column("exam_type", sa.String(length=8), nullable=True),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("topic_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.SmallInteger(), server_default="2", nullable=False),
        sa.Column("kind", sa.String(length=8), server_default="skill", nullable=False),
        sa.Column("mastery_criteria", JSON_TYPE, nullable=True),
        sa.Column("order_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "exam_type IS NULL OR exam_type IN ('oge', 'ege')", name=op.f("ck_skill_nodes_exam_type_valid")
        ),
        sa.CheckConstraint("difficulty BETWEEN 1 AND 5", name=op.f("ck_skill_nodes_difficulty_range")),
        sa.CheckConstraint("kind IN ('domain', 'skill')", name=op.f("ck_skill_nodes_kind_valid")),
        sa.CheckConstraint("order_index >= 0", name=op.f("ck_skill_nodes_order_index_non_negative")),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["skill_nodes.id"],
            name=op.f("fk_skill_nodes_parent_id_skill_nodes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["topic_id"], ["topics.id"], name=op.f("fk_skill_nodes_topic_id_topics"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_nodes")),
        sa.UniqueConstraint("code", name=op.f("uq_skill_nodes_code")),
    )
    op.create_index(
        "ix_skill_nodes_exam_subject_order",
        "skill_nodes",
        ["exam_type", "subject_code", "order_index"],
        unique=False,
    )
    op.create_index("ix_skill_nodes_is_active", "skill_nodes", ["is_active"], unique=False)
    op.create_index("ix_skill_nodes_parent_id", "skill_nodes", ["parent_id"], unique=False)
    op.create_index("ix_skill_nodes_topic_id", "skill_nodes", ["topic_id"], unique=False)

    op.create_table(
        "skill_dependencies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Integer(), nullable=False),
        sa.Column("prerequisite_id", sa.Integer(), nullable=False),
        sa.Column("strength", sa.String(length=12), server_default="required", nullable=False),
        sa.CheckConstraint(
            "skill_id != prerequisite_id", name=op.f("ck_skill_dependencies_different_skills")
        ),
        sa.CheckConstraint(
            "strength IN ('required', 'recommended')", name=op.f("ck_skill_dependencies_strength_valid")
        ),
        sa.ForeignKeyConstraint(
            ["prerequisite_id"],
            ["skill_nodes.id"],
            name=op.f("fk_skill_dependencies_prerequisite_id_skill_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"],
            ["skill_nodes.id"],
            name=op.f("fk_skill_dependencies_skill_id_skill_nodes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_dependencies")),
        sa.UniqueConstraint("skill_id", "prerequisite_id", name="uq_skill_dependencies_pair"),
    )
    op.create_index(
        "ix_skill_dependencies_prerequisite_id", "skill_dependencies", ["prerequisite_id"], unique=False
    )
    op.create_index("ix_skill_dependencies_skill_id", "skill_dependencies", ["skill_id"], unique=False)

    op.create_table(
        "task_skill_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Integer(), nullable=False),
        sa.Column("weight", sa.Float(), server_default="1.0", nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint("weight >= 0", name=op.f("ck_task_skill_links_weight_non_negative")),
        sa.ForeignKeyConstraint(
            ["skill_id"],
            ["skill_nodes.id"],
            name=op.f("fk_task_skill_links_skill_id_skill_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_task_skill_links_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_skill_links")),
        sa.UniqueConstraint("task_id", "skill_id", name="uq_task_skill_links_task_skill"),
    )
    op.create_index("ix_task_skill_links_skill_id", "task_skill_links", ["skill_id"], unique=False)
    op.create_index("ix_task_skill_links_task_id", "task_skill_links", ["task_id"], unique=False)

    op.create_table(
        "question_calibrations",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("difficulty_b", sa.Float(), server_default="0", nullable=False),
        sa.Column("discrimination_a", sa.Float(), server_default="1.0", nullable=False),
        sa.Column("guessing_c", sa.Float(), server_default="0", nullable=False),
        sa.Column("attempts_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("correct_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("avg_time_ms", sa.Float(), nullable=True),
        sa.Column("calibration_version", sa.String(length=16), server_default="elo-v1", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "attempts_count >= 0", name=op.f("ck_question_calibrations_attempts_count_non_negative")
        ),
        sa.CheckConstraint(
            "correct_count >= 0", name=op.f("ck_question_calibrations_correct_count_non_negative")
        ),
        sa.CheckConstraint(
            "correct_count <= attempts_count", name=op.f("ck_question_calibrations_correct_count_range")
        ),
        sa.CheckConstraint(
            "guessing_c >= 0 AND guessing_c <= 1", name=op.f("ck_question_calibrations_guessing_c_range")
        ),
        sa.CheckConstraint(
            "discrimination_a > 0", name=op.f("ck_question_calibrations_discrimination_a_positive")
        ),
        sa.CheckConstraint(
            "avg_time_ms IS NULL OR avg_time_ms >= 0",
            name=op.f("ck_question_calibrations_avg_time_ms_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_question_calibrations_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("task_id", name=op.f("pk_question_calibrations")),
    )

    op.create_table(
        "skill_mastery",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Integer(), nullable=False),
        sa.Column("mastery", sa.Float(), server_default="0.5", nullable=False),
        sa.Column("confidence", sa.Float(), server_default="0", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("correct", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_assessed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "mastery >= 0 AND mastery <= 1", name=op.f("ck_skill_mastery_mastery_range")
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name=op.f("ck_skill_mastery_confidence_range")
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_skill_mastery_attempts_non_negative")),
        sa.CheckConstraint("correct >= 0", name=op.f("ck_skill_mastery_correct_non_negative")),
        sa.CheckConstraint("correct <= attempts", name=op.f("ck_skill_mastery_correct_range")),
        sa.ForeignKeyConstraint(
            ["skill_id"],
            ["skill_nodes.id"],
            name=op.f("fk_skill_mastery_skill_id_skill_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_skill_mastery_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_mastery")),
        sa.UniqueConstraint("user_id", "skill_id", name="uq_skill_mastery_user_skill"),
    )
    op.create_index("ix_skill_mastery_skill_id", "skill_mastery", ["skill_id"], unique=False)
    op.create_index("ix_skill_mastery_user_id", "skill_mastery", ["user_id"], unique=False)

    op.create_table(
        "skill_mastery_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Integer(), nullable=False),
        sa.Column("mastery", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "mastery >= 0 AND mastery <= 1", name=op.f("ck_skill_mastery_history_mastery_range")
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name=op.f("ck_skill_mastery_history_confidence_range")
        ),
        sa.CheckConstraint(
            "source IN ('diagnostic', 'attempt', 'manual')",
            name=op.f("ck_skill_mastery_history_source_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"],
            ["skill_nodes.id"],
            name=op.f("fk_skill_mastery_history_skill_id_skill_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_skill_mastery_history_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_mastery_history")),
    )
    op.create_index(
        "ix_skill_mastery_history_skill_id", "skill_mastery_history", ["skill_id"], unique=False
    )
    op.create_index(
        "ix_skill_mastery_history_user_skill_created",
        "skill_mastery_history",
        ["user_id", "skill_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "diagnostic_question_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Integer(), nullable=True),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("selection_strategy", sa.String(length=48), nullable=False),
        sa.Column("selection_reason", sa.Text(), nullable=True),
        sa.Column("predicted_correct_prob", sa.Float(), nullable=True),
        sa.Column("info_gain", sa.Float(), nullable=True),
        sa.Column("ability_before", sa.Float(), nullable=True),
        sa.Column("ability_after", sa.Float(), nullable=True),
        sa.Column("served_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("response_time_ms", sa.Integer(), nullable=True),
        sa.Column("is_correct", sa.Boolean(), nullable=True),
        sa.Column("evidence_weight", sa.Float(), nullable=True),
        sa.CheckConstraint(
            "order_index >= 0", name=op.f("ck_diagnostic_question_history_order_index_non_negative")
        ),
        sa.CheckConstraint(
            "predicted_correct_prob IS NULL OR "
            "(predicted_correct_prob >= 0 AND predicted_correct_prob <= 1)",
            name=op.f("ck_diagnostic_question_history_predicted_prob_range"),
        ),
        sa.CheckConstraint(
            "response_time_ms IS NULL OR response_time_ms >= 0",
            name=op.f("ck_diagnostic_question_history_response_time_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["diagnostic_sessions.id"],
            name=op.f("fk_diagnostic_question_history_session_id_diagnostic_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"],
            ["skill_nodes.id"],
            name=op.f("fk_diagnostic_question_history_skill_id_skill_nodes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name=op.f("fk_diagnostic_question_history_task_id_tasks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_diagnostic_question_history")),
        sa.UniqueConstraint(
            "session_id", "task_id", name="uq_diagnostic_question_history_session_task"
        ),
    )
    op.create_index(
        "ix_diagnostic_question_history_session_id",
        "diagnostic_question_history",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        "ix_diagnostic_question_history_skill_id",
        "diagnostic_question_history",
        ["skill_id"],
        unique=False,
    )
    op.create_index(
        "ix_diagnostic_question_history_task_id",
        "diagnostic_question_history",
        ["task_id"],
        unique=False,
    )

    # ------------------------------------------------------------------
    # Verification Engine (2.6)
    # ------------------------------------------------------------------
    op.create_table(
        "verification_rules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("subject_code", sa.String(length=32), server_default="math", nullable=False),
        sa.Column("rule_type", sa.String(length=32), nullable=False),
        sa.Column("expression", sa.Text(), nullable=True),
        sa.Column("variable", sa.String(length=16), nullable=True),
        sa.Column("expected", JSON_TYPE, nullable=True),
        sa.Column("config", JSON_TYPE, nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), server_default="authored", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "rule_type IN ('sympy_expression', 'equation_roots', 'symbolic_equivalence', "
            "'numeric_tolerance', 'criteria_check', 'domain_check')",
            name=op.f("ck_verification_rules_rule_type_valid"),
        ),
        sa.CheckConstraint(
            "source IN ('authored', 'official', 'admin')", name=op.f("ck_verification_rules_source_valid")
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_verification_rules_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_rules")),
        sa.UniqueConstraint("code", name=op.f("uq_verification_rules_code")),
    )
    op.create_index("ix_verification_rules_is_active", "verification_rules", ["is_active"], unique=False)
    op.create_index(
        "ix_verification_rules_task_active", "verification_rules", ["task_id", "is_active"], unique=False
    )

    op.create_table(
        "verification_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("attempt_id", sa.Uuid(), nullable=True),
        sa.Column("tutor_session_id", sa.Uuid(), nullable=True),
        sa.Column("tutor_message_id", sa.Uuid(), nullable=True),
        sa.Column("answer_text", sa.Text(), nullable=False),
        sa.Column("is_correct", sa.Boolean(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("verification_method", sa.String(length=32), server_default="unverified", nullable=False),
        sa.Column("verification_level", sa.SmallInteger(), nullable=True),
        sa.Column("reference_answer", sa.Text(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("sources", JSON_TYPE, nullable=True),
        sa.Column("warnings", JSON_TYPE, nullable=True),
        sa.Column("dimensions", JSON_TYPE, nullable=True),
        sa.Column("requires_manual_review", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="confirmed", nullable=False),
        sa.Column("reviewed_by_admin_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name=op.f("ck_verification_results_confidence_range")
        ),
        sa.CheckConstraint(
            "verification_method IN ('official_reference', 'reference_answer', 'programmatic', "
            "'rule_based', 'rag_source', 'ai_review', 'manual_review', 'unverified')",
            name=op.f("ck_verification_results_method_valid"),
        ),
        sa.CheckConstraint(
            "verification_level IS NULL OR verification_level BETWEEN 1 AND 5",
            name=op.f("ck_verification_results_verification_level_range"),
        ),
        sa.CheckConstraint(
            "status IN ('confirmed', 'needs_review', 'overridden')",
            name=op.f("ck_verification_results_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["task_attempts.id"],
            name=op.f("fk_verification_results_attempt_id_task_attempts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_admin_id"],
            ["admin_users.id"],
            name=op.f("fk_verification_results_reviewed_by_admin_id_admin_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name=op.f("fk_verification_results_task_id_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tutor_message_id"],
            ["tutor_messages.id"],
            name=op.f("fk_verification_results_tutor_message_id_tutor_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tutor_session_id"],
            ["tutor_sessions.id"],
            name=op.f("fk_verification_results_tutor_session_id_tutor_sessions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_verification_results_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_results")),
    )
    op.create_index(
        "ix_verification_results_attempt_id", "verification_results", ["attempt_id"], unique=False
    )
    op.create_index(
        "ix_verification_results_status", "verification_results", ["status"], unique=False
    )
    op.create_index(
        "ix_verification_results_task_created",
        "verification_results",
        ["task_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_verification_results_tutor_message_id",
        "verification_results",
        ["tutor_message_id"],
        unique=False,
    )
    op.create_index(
        "ix_verification_results_tutor_session_id",
        "verification_results",
        ["tutor_session_id"],
        unique=False,
    )
    op.create_index(
        "ix_verification_results_user_created",
        "verification_results",
        ["user_id", "created_at"],
        unique=False,
    )

    # ------------------------------------------------------------------
    # Admin audit (2.7)
    # ------------------------------------------------------------------
    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("admin_id", sa.Uuid(), nullable=True),
        sa.Column("admin_email", sa.String(length=254), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=True),
        sa.Column("details", JSON_TYPE, nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["admin_users.id"],
            name=op.f("fk_admin_audit_logs_admin_id_admin_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_audit_logs")),
    )
    op.create_index(
        "ix_admin_audit_logs_action", "admin_audit_logs", ["action"], unique=False
    )
    op.create_index(
        "ix_admin_audit_logs_admin_created", "admin_audit_logs", ["admin_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_admin_audit_logs_entity", "admin_audit_logs", ["entity_type", "entity_id"], unique=False
    )

    # ------------------------------------------------------------------
    # Расширение существующих таблиц (batch — совместимо с SQLite и PG)
    # ------------------------------------------------------------------
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_users_role_valid"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_users_role_valid"), "role IN ('student', 'parent', 'admin')"
        )

    with op.batch_alter_table("tutor_sessions", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("duration_ms", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.add_column(sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("verification_status", sa.String(length=16), nullable=True))
        batch_op.create_check_constraint(
            op.f("ck_tutor_sessions_duration_ms_non_negative"), "duration_ms >= 0"
        )
        batch_op.create_index("ix_tutor_sessions_last_activity_at", ["last_activity_at"], unique=False)

    with op.batch_alter_table("tutor_messages", schema=None) as batch_op:
        batch_op.add_column(sa.Column("provider", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("model", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("prompt_version", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("prompt_tokens", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("completion_tokens", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=True))
        batch_op.add_column(sa.Column("response_time_ms", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("verification", JSON_TYPE, nullable=True))
        batch_op.create_check_constraint(
            op.f("ck_tutor_messages_prompt_tokens_non_negative"),
            "prompt_tokens IS NULL OR prompt_tokens >= 0",
        )
        batch_op.create_check_constraint(
            op.f("ck_tutor_messages_completion_tokens_non_negative"),
            "completion_tokens IS NULL OR completion_tokens >= 0",
        )
        batch_op.create_check_constraint(
            op.f("ck_tutor_messages_response_time_ms_non_negative"),
            "response_time_ms IS NULL OR response_time_ms >= 0",
        )
        batch_op.create_check_constraint(
            op.f("ck_tutor_messages_cost_usd_non_negative"),
            "cost_usd IS NULL OR cost_usd >= 0",
        )

    with op.batch_alter_table("task_attempts", schema=None) as batch_op:
        batch_op.add_column(sa.Column("verification_method", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("verification_confidence", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("duration_ms", sa.Integer(), nullable=True))
        batch_op.create_check_constraint(
            op.f("ck_task_attempts_verification_confidence_range"),
            "verification_confidence IS NULL OR "
            "(verification_confidence >= 0 AND verification_confidence <= 1)",
        )
        batch_op.create_check_constraint(
            op.f("ck_task_attempts_duration_ms_non_negative"),
            "duration_ms IS NULL OR duration_ms >= 0",
        )

    with op.batch_alter_table("diagnostic_sessions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("stop_reason", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("confidence", sa.Float(), nullable=True))
        batch_op.create_check_constraint(
            op.f("ck_diagnostic_sessions_stop_reason_valid"),
            "stop_reason IS NULL OR stop_reason IN ('max_questions', 'time_limit', 'confidence')",
        )
        batch_op.create_check_constraint(
            op.f("ck_diagnostic_sessions_confidence_range"),
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
        )


def downgrade() -> None:
    # ------------------------------------------------------------------
    # Откат расширений существующих таблиц (данные новых колонок теряются)
    # ------------------------------------------------------------------
    with op.batch_alter_table("diagnostic_sessions", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_diagnostic_sessions_confidence_range"), type_="check")
        batch_op.drop_constraint(op.f("ck_diagnostic_sessions_stop_reason_valid"), type_="check")
        batch_op.drop_column("confidence")
        batch_op.drop_column("stop_reason")

    with op.batch_alter_table("task_attempts", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_task_attempts_duration_ms_non_negative"), type_="check")
        batch_op.drop_constraint(
            op.f("ck_task_attempts_verification_confidence_range"), type_="check"
        )
        batch_op.drop_column("duration_ms")
        batch_op.drop_column("verification_confidence")
        batch_op.drop_column("verification_method")

    with op.batch_alter_table("tutor_messages", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_tutor_messages_cost_usd_non_negative"), type_="check")
        batch_op.drop_constraint(
            op.f("ck_tutor_messages_response_time_ms_non_negative"), type_="check"
        )
        batch_op.drop_constraint(
            op.f("ck_tutor_messages_completion_tokens_non_negative"), type_="check"
        )
        batch_op.drop_constraint(
            op.f("ck_tutor_messages_prompt_tokens_non_negative"), type_="check"
        )
        batch_op.drop_column("verification")
        batch_op.drop_column("response_time_ms")
        batch_op.drop_column("cost_usd")
        batch_op.drop_column("completion_tokens")
        batch_op.drop_column("prompt_tokens")
        batch_op.drop_column("prompt_version")
        batch_op.drop_column("model")
        batch_op.drop_column("provider")

    with op.batch_alter_table("tutor_sessions", schema=None) as batch_op:
        batch_op.drop_index("ix_tutor_sessions_last_activity_at")
        batch_op.drop_constraint(op.f("ck_tutor_sessions_duration_ms_non_negative"), type_="check")
        batch_op.drop_column("verification_status")
        batch_op.drop_column("last_activity_at")
        batch_op.drop_column("duration_ms")

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_users_role_valid"), type_="check")
        batch_op.create_check_constraint(op.f("ck_users_role_valid"), "role IN ('student', 'admin')")

    # ------------------------------------------------------------------
    # Удаление новых таблиц (обратный порядок создания)
    # ------------------------------------------------------------------
    op.drop_index("ix_admin_audit_logs_entity", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_admin_created", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_action", table_name="admin_audit_logs")
    op.drop_table("admin_audit_logs")

    op.drop_index("ix_verification_results_user_created", table_name="verification_results")
    op.drop_index("ix_verification_results_tutor_session_id", table_name="verification_results")
    op.drop_index("ix_verification_results_tutor_message_id", table_name="verification_results")
    op.drop_index("ix_verification_results_task_created", table_name="verification_results")
    op.drop_index("ix_verification_results_status", table_name="verification_results")
    op.drop_index("ix_verification_results_attempt_id", table_name="verification_results")
    op.drop_table("verification_results")

    op.drop_index("ix_verification_rules_task_active", table_name="verification_rules")
    op.drop_index("ix_verification_rules_is_active", table_name="verification_rules")
    op.drop_table("verification_rules")

    op.drop_index("ix_diagnostic_question_history_task_id", table_name="diagnostic_question_history")
    op.drop_index("ix_diagnostic_question_history_skill_id", table_name="diagnostic_question_history")
    op.drop_index("ix_diagnostic_question_history_session_id", table_name="diagnostic_question_history")
    op.drop_table("diagnostic_question_history")

    op.drop_index(
        "ix_skill_mastery_history_user_skill_created", table_name="skill_mastery_history"
    )
    op.drop_index("ix_skill_mastery_history_skill_id", table_name="skill_mastery_history")
    op.drop_table("skill_mastery_history")

    op.drop_index("ix_skill_mastery_user_id", table_name="skill_mastery")
    op.drop_index("ix_skill_mastery_skill_id", table_name="skill_mastery")
    op.drop_table("skill_mastery")

    op.drop_table("question_calibrations")

    op.drop_index("ix_task_skill_links_task_id", table_name="task_skill_links")
    op.drop_index("ix_task_skill_links_skill_id", table_name="task_skill_links")
    op.drop_table("task_skill_links")

    op.drop_index("ix_skill_dependencies_skill_id", table_name="skill_dependencies")
    op.drop_index("ix_skill_dependencies_prerequisite_id", table_name="skill_dependencies")
    op.drop_table("skill_dependencies")

    op.drop_index("ix_skill_nodes_topic_id", table_name="skill_nodes")
    op.drop_index("ix_skill_nodes_parent_id", table_name="skill_nodes")
    op.drop_index("ix_skill_nodes_is_active", table_name="skill_nodes")
    op.drop_index("ix_skill_nodes_exam_subject_order", table_name="skill_nodes")
    op.drop_table("skill_nodes")

    op.drop_index("ix_billing_events_user_created", table_name="billing_events")
    op.drop_index("ix_billing_events_subscription_id", table_name="billing_events")
    op.drop_index("ix_billing_events_event_type", table_name="billing_events")
    op.drop_table("billing_events")

    op.drop_index("ix_usage_counters_user_metric_period", table_name="usage_counters")
    op.drop_table("usage_counters")

    op.drop_index("ix_user_entitlements_user_active", table_name="user_entitlements")
    op.drop_index("ix_user_entitlements_subscription_id", table_name="user_entitlements")
    op.drop_table("user_entitlements")

    op.drop_index("uq_payments_provider_payment_id", table_name="payments")
    op.drop_index("ix_payments_user_created", table_name="payments")
    op.drop_index("ix_payments_subscription_id", table_name="payments")
    op.drop_index("ix_payments_status", table_name="payments")
    op.drop_table("payments")

    op.drop_index("ix_subscriptions_user_status", table_name="subscriptions")
    op.drop_index("ix_subscriptions_status_period_end", table_name="subscriptions")
    op.drop_index("ix_subscriptions_provider_subscription", table_name="subscriptions")
    op.drop_index("ix_subscriptions_plan_id", table_name="subscriptions")
    op.drop_table("subscriptions")

    op.drop_index("ix_subscription_plans_active_sort", table_name="subscription_plans")
    op.drop_table("subscription_plans")

    op.drop_index("ix_ai_quality_events_user_created", table_name="ai_quality_events")
    op.drop_index("ix_ai_quality_events_tutor_session_id", table_name="ai_quality_events")
    op.drop_index("ix_ai_quality_events_tutor_message_id", table_name="ai_quality_events")
    op.drop_index("ix_ai_quality_events_task_id", table_name="ai_quality_events")
    op.drop_index("ix_ai_quality_events_status_created", table_name="ai_quality_events")
    op.drop_index("ix_ai_quality_events_event_type", table_name="ai_quality_events")
    op.drop_table("ai_quality_events")

    op.drop_index("ix_ai_error_reports_user_created", table_name="ai_error_reports")
    op.drop_index("ix_ai_error_reports_tutor_session_id", table_name="ai_error_reports")
    op.drop_index("ix_ai_error_reports_tutor_message_id", table_name="ai_error_reports")
    op.drop_index("ix_ai_error_reports_ticket_id", table_name="ai_error_reports")
    op.drop_index("ix_ai_error_reports_task_id", table_name="ai_error_reports")
    op.drop_index("ix_ai_error_reports_status", table_name="ai_error_reports")
    op.drop_table("ai_error_reports")

    op.drop_index("ix_app_reviews_user_id", table_name="app_reviews")
    op.drop_index("ix_app_reviews_status_created", table_name="app_reviews")
    op.drop_table("app_reviews")

    op.drop_index("ix_support_messages_ticket_created", table_name="support_messages")
    op.drop_index("ix_support_messages_author_user_id", table_name="support_messages")
    op.drop_index("ix_support_messages_author_admin_id", table_name="support_messages")
    op.drop_table("support_messages")

    op.drop_index("ix_support_tickets_user_created", table_name="support_tickets")
    op.drop_index("ix_support_tickets_tutor_session_id", table_name="support_tickets")
    op.drop_index("ix_support_tickets_task_id", table_name="support_tickets")
    op.drop_index("ix_support_tickets_status", table_name="support_tickets")
    op.drop_index("ix_support_tickets_category", table_name="support_tickets")
    op.drop_index("ix_support_tickets_ai_error_report_id", table_name="support_tickets")
    op.drop_table("support_tickets")

    op.drop_index("ix_feedback_user_created", table_name="feedback")
    op.drop_index("ix_feedback_status", table_name="feedback")
    op.drop_table("feedback")

    op.drop_index("ix_support_attachments_user_id", table_name="support_attachments")
    op.drop_table("support_attachments")

    op.drop_index("ix_notifications_user_read_created", table_name="notifications")
    op.drop_index("ix_notifications_user_created", table_name="notifications")
    op.drop_table("notifications")

    op.drop_index("ix_family_link_events_link_created", table_name="family_link_events")
    op.drop_index("ix_family_link_events_actor_user_id", table_name="family_link_events")
    op.drop_table("family_link_events")

    op.drop_index("ix_parental_permissions_updated_by_user_id", table_name="parental_permissions")
    op.drop_index("ix_parental_permissions_link_id", table_name="parental_permissions")
    op.drop_table("parental_permissions")

    op.drop_index("ix_parent_student_links_student_user_id", table_name="parent_student_links")
    op.drop_index("ix_parent_student_links_status", table_name="parent_student_links")
    op.drop_index("ix_parent_student_links_parent_user_id", table_name="parent_student_links")
    op.drop_index("ix_parent_student_links_family_group_id", table_name="parent_student_links")
    op.drop_index("uq_parent_student_links_active_pair", table_name="parent_student_links")
    op.drop_table("parent_student_links")

    op.drop_index("ix_family_members_user_id", table_name="family_members")
    op.drop_index("ix_family_members_family_group_id", table_name="family_members")
    op.drop_table("family_members")

    op.drop_index("ix_family_groups_owner_user_id", table_name="family_groups")
    op.drop_table("family_groups")

    op.drop_table("admin_users")
