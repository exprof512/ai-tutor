"""Административные сервисы поддержки: аудит, обращения, отзывы, фидбек,
жалобы на AI, quality events, аудит-лог, CSV-выгрузки.

Мутации пишут запись в ``admin_audit_logs`` (``audit``) в той же транзакции.
Уведомления пользователя/родителей создаются через ``services.notifications``
(если модуль ещё не подключён — безопасный fallback на модель Notification).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError, not_found
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import (
    AdminAuditLog,
    AdminUser,
    AiErrorReport,
    AiQualityEvent,
    AppReview,
    Feedback,
    Notification,
    SupportAttachment,
    SupportMessage,
    SupportTicket,
    Task,
    User,
)
from app.schemas.admin import (
    AdminAiReportPatchRequest,
    AdminAuditLogOut,
    AdminFeedbackPatchRequest,
    AdminQualityEventPatchRequest,
    AdminReviewPatchRequest,
    AdminTicketPatchRequest,
    AdminTicketReplyRequest,
)
from app.schemas.feedback import TICKET_PRIORITIES, TICKET_STATUSES
from app.services import feedback as feedback_service
from app.services.feedback import _preview

logger = get_logger("exam_tutor.admin_support")

# ---------------------------------------------------------------------------
# Аудит и общие утилиты
# ---------------------------------------------------------------------------
def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return value


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _client_ip(request: Any | None) -> str | None:
    if request is None:
        return None
    try:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64] or None
        client = getattr(request, "client", None)
        host = getattr(client, "host", None) if client is not None else None
        return str(host)[:64] if host else None
    except Exception:  # pragma: no cover - защита от нестандартного request
        return None


async def audit(
    db: AsyncSession,
    admin: AdminUser,
    action: str,
    entity_type: str,
    entity_id: Any | None = None,
    details: Any | None = None,
    request: Any | None = None,
) -> AdminAuditLog:
    """Записать действие администратора (flush; commit — вызывающего кода)."""
    row = AdminAuditLog(
        admin_id=getattr(admin, "id", None),
        admin_email=(getattr(admin, "email", None) or "system")[:254],
        action=str(action)[:80],
        entity_type=str(entity_type)[:64],
        entity_id=(str(entity_id)[:64] if entity_id is not None else None),
        details=_jsonable(details) if details is not None else None,
        ip_address=_client_ip(request),
    )
    db.add(row)
    await db.flush()
    return row


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise


def user_brief(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
    }


# ---------------------------------------------------------------------------
# Уведомления (пользователь + родители)
# ---------------------------------------------------------------------------
async def _notify_one(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> None:
    """Создать notification; через services.notifications, иначе напрямую."""
    safe_title = " ".join(title.split())[:160]
    try:
        from app.services.notifications import create_notification  # type: ignore

        await create_notification(db, user_id, "ticket_reply", safe_title, body, data)
        return
    except ImportError:
        pass
    db.add(
        Notification(
            user_id=user_id,
            type="ticket_reply",
            title=safe_title,
            body=body,
            data=data,
            created_at=utcnow(),
        )
    )
    await db.flush()


async def _notify_parents(
    db: AsyncSession,
    child_id: uuid.UUID,
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> None:
    """Уведомить связанных родителей с receive_notifications=true."""
    try:
        from app.services.notifications import notify_parents_of_child  # type: ignore

        await notify_parents_of_child(db, child_id, "ticket_reply", title, body, data)
        return
    except ImportError:
        pass
    # Fallback: активные связи с включёнными уведомлениями.
    try:
        from app.models import ParentStudentLink, ParentalPermission

        parent_ids = (
            await db.scalars(
                select(ParentStudentLink.parent_user_id)
                .join(ParentalPermission, ParentalPermission.link_id == ParentStudentLink.id)
                .where(
                    ParentStudentLink.student_user_id == child_id,
                    ParentStudentLink.status == "active",
                    ParentalPermission.receive_notifications.is_(True),
                )
            )
        ).all()
        for parent_id in parent_ids:
            if parent_id == child_id:
                continue
            await _notify_one(db, parent_id, title=title, body=body, data=data)
    except Exception:  # pragma: no cover - уведомление родителей не должно ломать ответ
        logger.warning("parent_notifications_failed", extra={"event": "parent_notifications_failed"})


async def _notify_ticket_event(
    db: AsyncSession,
    ticket: SupportTicket,
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> None:
    """Уведомить автора обращения и (если это ученик) его родителей."""
    await _notify_one(db, ticket.user_id, title=title, body=body, data=data)
    await _notify_parents(db, ticket.user_id, title=title, body=body, data=data)


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------
TICKET_CSV_HEADERS: tuple[str, ...] = (
    "ticket_number",
    "created_at",
    "updated_at",
    "last_message_at",
    "closed_at",
    "status",
    "priority",
    "category",
    "subject",
    "user_id",
    "user_email",
    "user_display_name",
    "user_role",
    "messages_count",
    "has_attachments",
    "ai_error_report_id",
    "task_id",
    "tutor_session_id",
)


def _ticket_conds(
    *, status: str | None = None, category: str | None = None, q: str | None = None
) -> list[Any]:
    conds: list[Any] = []
    if status:
        conds.append(SupportTicket.status == status)
    if category:
        conds.append(SupportTicket.category == category)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conds.append(
            or_(
                SupportTicket.ticket_number.ilike(pattern),
                SupportTicket.subject.ilike(pattern),
                User.email.ilike(pattern),
                User.display_name.ilike(pattern),
                SupportTicket.id.in_(
                    select(SupportMessage.ticket_id).where(SupportMessage.body.ilike(pattern))
                ),
            )
        )
    return conds


def _ticket_order() -> tuple[Any, ...]:
    return (
        func.coalesce(SupportTicket.last_message_at, SupportTicket.created_at).desc(),
        SupportTicket.created_at.desc(),
        SupportTicket.id.desc(),
    )


def _admin_ticket_item(ticket: SupportTicket, user: User) -> dict[str, Any]:
    item = feedback_service.ticket_list_item(ticket, include_internal=True).model_dump()
    item["user"] = user_brief(user)
    item["status_label"] = TICKET_STATUSES.get(ticket.status, ticket.status)
    item["priority_label"] = TICKET_PRIORITIES.get(ticket.priority, ticket.priority)
    return item


async def admin_list_tickets(
    db: AsyncSession,
    *,
    status: str | None = None,
    category: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    conds = _ticket_conds(status=status, category=category, q=q)
    base = select(SupportTicket).join(User, User.id == SupportTicket.user_id).where(*conds)
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(SupportTicket)
            .join(User, User.id == SupportTicket.user_id)
            .where(*conds)
        )
        or 0
    )
    rows = (
        await db.scalars(base.order_by(*_ticket_order()).limit(limit).offset(offset))
    ).unique().all()
    items: list[dict[str, Any]] = []
    for ticket in rows:
        user = ticket.user
        if user is None:  # pragma: no cover - FK CASCADE
            user = await db.scalar(select(User).where(User.id == ticket.user_id))
        if user is None:  # pragma: no cover
            continue
        items.append(_admin_ticket_item(ticket, user))
    return {"items": items, "total": total, "limit": limit, "offset": offset}


async def admin_ticket_detail(db: AsyncSession, ticket_id: uuid.UUID) -> dict[str, Any]:
    ticket = await db.scalar(select(SupportTicket).where(SupportTicket.id == ticket_id))
    if ticket is None:
        raise not_found("ticket_not_found", "Обращение не найдено.")
    user = ticket.user or await db.scalar(select(User).where(User.id == ticket.user_id))
    if user is None:  # pragma: no cover
        raise not_found("ticket_not_found", "Обращение не найдено.")

    # После мутации в этой же сессии коллекция messages могла быть загружена
    # до добавления нового сообщения — принудительно перечитываем её.
    await db.refresh(ticket, ["messages"])
    messages = list(ticket.messages or [])
    ids = feedback_service._collect_attachment_ids(messages)
    attachments = await feedback_service.get_attachments_map(db, ids)

    admin_ids = {m.author_admin_id for m in messages if m.author_admin_id is not None}
    author_names: dict[uuid.UUID, str] = {}
    if admin_ids:
        rows = (
            await db.execute(
                select(AdminUser.id, AdminUser.display_name).where(AdminUser.id.in_(admin_ids))
            )
        ).all()
        author_names = {row[0]: row[1] for row in rows}

    ai_report: dict[str, Any] | None = None
    if ticket.ai_error_report_id is not None:
        report = await db.scalar(
            select(AiErrorReport).where(AiErrorReport.id == ticket.ai_error_report_id)
        )
        if report is not None and report.user_id == ticket.user_id:
            ai_report = _admin_ai_report_dict(report)

    item = _admin_ticket_item(ticket, user)
    item["messages"] = [
        feedback_service.message_to_out(m, attachments, author_names=author_names).model_dump()
        for m in messages
    ]
    item["attachments"] = [
        feedback_service.attachment_out(attachments[aid]).model_dump()
        for aid in ids
        if aid in attachments
    ]
    item["ai_report"] = ai_report

    task_brief: dict[str, Any] | None = None
    if ticket.task_id is not None:
        task = await db.scalar(select(Task).where(Task.id == ticket.task_id))
        if task is not None:
            statement = " ".join((task.statement or "").split())
            task_brief = {
                "id": task.id,
                "slug": task.slug,
                "exam_type": task.exam_type,
                "statement_preview": statement[:300],
            }
    item["task"] = task_brief
    return item


async def _load_ticket(db: AsyncSession, ticket_id: uuid.UUID) -> SupportTicket:
    ticket = await db.scalar(select(SupportTicket).where(SupportTicket.id == ticket_id))
    if ticket is None:
        raise not_found("ticket_not_found", "Обращение не найдено.")
    return ticket


async def admin_reply_ticket(
    db: AsyncSession,
    admin: AdminUser,
    ticket_id: uuid.UUID,
    payload: AdminTicketReplyRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    """Ответ администратора. Internal note не меняет статус и не уведомляет."""
    ticket = await _load_ticket(db, ticket_id)
    now = utcnow()
    old_status = ticket.status
    is_internal = bool(payload.is_internal_note)

    message = SupportMessage(
        ticket_id=ticket.id,
        author_role="admin",
        author_admin_id=admin.id,
        body=payload.message.strip(),
        is_internal_note=is_internal,
        attachment_ids=None,
        created_at=now,
    )
    db.add(message)

    status_changed = False
    if not is_internal:
        new_status = payload.status or "waiting_user"
        if new_status != old_status:
            ticket.status = new_status
            status_changed = True
        if ticket.status == "closed":
            ticket.closed_at = now
        elif old_status == "closed":
            ticket.closed_at = None
        ticket.last_message_at = now
    ticket.updated_at = now
    await db.flush()

    if not is_internal:
        preview = _preview(payload.message, 280) or ""
        if ticket.status == "resolved":
            title = f"Обращение {ticket.ticket_number} решено"
            body = preview or "Поддержка отметила обращение как решённое."
        else:
            title = f"Ответ по обращению {ticket.ticket_number}"
            body = preview
        await _notify_ticket_event(
            db,
            ticket,
            title=title,
            body=body,
            data={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
                "status": ticket.status,
                "event": "admin_reply",
            },
        )

    await audit(
        db,
        admin,
        "ticket.internal_note" if is_internal else "ticket.reply",
        "support_ticket",
        ticket.id,
        {
            "ticket_number": ticket.ticket_number,
            "is_internal_note": is_internal,
            "old_status": old_status,
            "new_status": ticket.status,
            "status_changed": status_changed,
            "notified": not is_internal,
            "message_id": str(message.id),
            "message_preview": _preview(payload.message, 200),
        },
        request=request,
    )
    await _commit(db)
    return await admin_ticket_detail(db, ticket.id)


async def admin_update_ticket(
    db: AsyncSession,
    admin: AdminUser,
    ticket_id: uuid.UUID,
    payload: AdminTicketPatchRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    """PATCH статуса/приоритета обращения. Уведомление при переходе в resolved."""
    ticket = await _load_ticket(db, ticket_id)
    now = utcnow()
    old_status = ticket.status
    old_priority = ticket.priority
    changes: dict[str, Any] = {}

    if payload.status != old_status:
        ticket.status = payload.status
        changes["status"] = {"old": old_status, "new": payload.status}
    if ticket.status == "closed":
        if old_status != "closed" or ticket.closed_at is None:
            ticket.closed_at = now
            changes["closed_at"] = {"old": None, "new": _iso(now)}
    elif old_status == "closed":
        ticket.closed_at = None
        changes["closed_at"] = {"old": "set", "new": None}
    if payload.priority is not None and payload.priority != old_priority:
        ticket.priority = payload.priority
        changes["priority"] = {"old": old_priority, "new": payload.priority}

    ticket.updated_at = now
    await db.flush()

    if old_status != ticket.status and ticket.status == "resolved":
        await _notify_ticket_event(
            db,
            ticket,
            title=f"Обращение {ticket.ticket_number} решено",
            body="Поддержка отметила обращение как решённое. Если проблема осталась, вы можете ответить в обращении.",
            data={
                "ticket_id": str(ticket.id),
                "ticket_number": ticket.ticket_number,
                "status": ticket.status,
                "event": "status_resolved",
            },
        )

    await audit(
        db,
        admin,
        "ticket.update",
        "support_ticket",
        ticket.id,
        {"ticket_number": ticket.ticket_number, "changes": changes},
        request=request,
    )
    await _commit(db)
    return await admin_ticket_detail(db, ticket.id)


async def admin_tickets_csv_rows(
    db: AsyncSession,
    *,
    status: str | None = None,
    category: str | None = None,
    q: str | None = None,
) -> list[list[Any]]:
    conds = _ticket_conds(status=status, category=category, q=q)
    tickets = (
        await db.scalars(
            select(SupportTicket)
            .join(User, User.id == SupportTicket.user_id)
            .where(*conds)
            .order_by(*_ticket_order())
        )
    ).unique().all()
    rows: list[list[Any]] = []
    for ticket in tickets:
        user = ticket.user
        messages = list(ticket.messages or [])
        rows.append(
            [
                ticket.ticket_number,
                ticket.created_at,
                ticket.updated_at,
                ticket.last_message_at,
                ticket.closed_at,
                ticket.status,
                ticket.priority,
                ticket.category,
                ticket.subject,
                ticket.user_id,
                user.email if user else "",
                user.display_name if user else "",
                user.role if user else "",
                len(messages),
                any(bool(m.attachment_ids) for m in messages),
                ticket.ai_error_report_id,
                ticket.task_id,
                ticket.tutor_session_id,
            ]
        )
    return rows


# ---------------------------------------------------------------------------
# Reviews
# ---------------------------------------------------------------------------
REVIEW_CSV_HEADERS: tuple[str, ...] = (
    "id",
    "created_at",
    "updated_at",
    "rating",
    "status",
    "moderation_note",
    "text",
    "user_id",
    "user_email",
    "user_display_name",
    "user_role",
)


def _review_conds(
    *, rating: int | None = None, status: str | None = None, q: str | None = None
) -> list[Any]:
    conds: list[Any] = []
    if rating is not None:
        conds.append(AppReview.rating == rating)
    if status:
        conds.append(AppReview.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conds.append(
            or_(
                AppReview.text.ilike(pattern),
                User.email.ilike(pattern),
                User.display_name.ilike(pattern),
            )
        )
    return conds


def _admin_review_dict(row: AppReview, user: User | None) -> dict[str, Any]:
    return {
        "id": row.id,
        "rating": row.rating,
        "text": row.text,
        "status": row.status,
        "moderation_note": row.moderation_note,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "user": user_brief(user) if user is not None else None,
        "user_id": row.user_id,
    }


async def admin_list_reviews(
    db: AsyncSession,
    *,
    rating: int | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    conds = _review_conds(rating=rating, status=status, q=q)
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(AppReview)
            .join(User, User.id == AppReview.user_id)
            .where(*conds)
        )
        or 0
    )
    rows = (
        await db.execute(
            select(AppReview, User)
            .join(User, User.id == AppReview.user_id)
            .where(*conds)
            .order_by(AppReview.created_at.desc(), AppReview.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "items": [_admin_review_dict(row, user) for row, user in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


async def admin_update_review(
    db: AsyncSession,
    admin: AdminUser,
    review_id: uuid.UUID,
    payload: AdminReviewPatchRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    row = await db.scalar(select(AppReview).where(AppReview.id == review_id))
    if row is None:
        raise not_found("review_not_found", "Отзыв не найден.")
    old_status = row.status
    row.status = payload.status
    if "moderation_note" in payload.model_fields_set:
        note = (payload.moderation_note or "").strip() or None
        row.moderation_note = note
    row.updated_at = utcnow()
    await db.flush()
    await audit(
        db,
        admin,
        "review.moderate",
        "app_review",
        row.id,
        {
            "status": {"old": old_status, "new": row.status},
            "moderation_note": row.moderation_note,
            "rating": row.rating,
        },
        request=request,
    )
    await _commit(db)
    user = await db.scalar(select(User).where(User.id == row.user_id))
    return _admin_review_dict(row, user)


async def admin_reviews_csv_rows(
    db: AsyncSession,
    *,
    rating: int | None = None,
    status: str | None = None,
    q: str | None = None,
) -> list[list[Any]]:
    conds = _review_conds(rating=rating, status=status, q=q)
    rows = (
        await db.execute(
            select(AppReview, User)
            .join(User, User.id == AppReview.user_id)
            .where(*conds)
            .order_by(AppReview.created_at.desc(), AppReview.id.desc())
        )
    ).all()
    return [
        [
            row.id,
            row.created_at,
            row.updated_at,
            row.rating,
            row.status,
            row.moderation_note,
            row.text,
            row.user_id,
            user.email,
            user.display_name,
            user.role,
        ]
        for row, user in rows
    ]


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------
FEEDBACK_CSV_HEADERS: tuple[str, ...] = (
    "id",
    "created_at",
    "updated_at",
    "category",
    "status",
    "rating",
    "message",
    "admin_note",
    "attachment_id",
    "user_id",
    "user_email",
    "user_display_name",
    "user_role",
)


def _feedback_conds(
    *,
    status: str | None = None,
    category: str | None = None,
    rating: int | None = None,
    q: str | None = None,
) -> list[Any]:
    conds: list[Any] = []
    if status:
        conds.append(Feedback.status == status)
    if category:
        conds.append(Feedback.category == category)
    if rating is not None:
        conds.append(Feedback.rating == rating)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conds.append(
            or_(
                Feedback.message.ilike(pattern),
                User.email.ilike(pattern),
                User.display_name.ilike(pattern),
            )
        )
    return conds


def _admin_feedback_dict(row: Feedback, user: User | None) -> dict[str, Any]:
    attachment = getattr(row, "attachment", None)
    return {
        "id": row.id,
        "category": row.category,
        "message": row.message,
        "rating": row.rating,
        "status": row.status,
        "admin_note": row.admin_note,
        "attachment_id": row.attachment_id,
        "attachment": feedback_service.attachment_out(attachment).model_dump()
        if attachment is not None
        else None,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "user": user_brief(user) if user is not None else None,
        "user_id": row.user_id,
    }


async def admin_list_feedback(
    db: AsyncSession,
    *,
    status: str | None = None,
    category: str | None = None,
    rating: int | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    conds = _feedback_conds(status=status, category=category, rating=rating, q=q)
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(Feedback)
            .join(User, User.id == Feedback.user_id)
            .where(*conds)
        )
        or 0
    )
    rows = (
        await db.execute(
            select(Feedback, User)
            .join(User, User.id == Feedback.user_id)
            .where(*conds)
            .order_by(Feedback.created_at.desc(), Feedback.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).unique().all()
    return {
        "items": [_admin_feedback_dict(row, user) for row, user in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


async def admin_update_feedback(
    db: AsyncSession,
    admin: AdminUser,
    feedback_id: uuid.UUID,
    payload: AdminFeedbackPatchRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    row = await db.scalar(select(Feedback).where(Feedback.id == feedback_id))
    if row is None:
        raise not_found("feedback_not_found", "Сообщение обратной связи не найдено.")
    old_status = row.status
    row.status = payload.status
    if "admin_note" in payload.model_fields_set:
        note = (payload.admin_note or "").strip() or None
        row.admin_note = note
    row.updated_at = utcnow()
    await db.flush()
    await audit(
        db,
        admin,
        "feedback.update",
        "feedback",
        row.id,
        {
            "status": {"old": old_status, "new": row.status},
            "admin_note": row.admin_note,
            "category": row.category,
        },
        request=request,
    )
    await _commit(db)
    user = await db.scalar(select(User).where(User.id == row.user_id))
    # relationship attachment подгружается selectin при новом select
    fresh = await db.scalar(select(Feedback).where(Feedback.id == row.id))
    return _admin_feedback_dict(fresh or row, user)


async def admin_feedback_csv_rows(
    db: AsyncSession,
    *,
    status: str | None = None,
    category: str | None = None,
    rating: int | None = None,
    q: str | None = None,
) -> list[list[Any]]:
    conds = _feedback_conds(status=status, category=category, rating=rating, q=q)
    rows = (
        await db.execute(
            select(Feedback, User)
            .join(User, User.id == Feedback.user_id)
            .where(*conds)
            .order_by(Feedback.created_at.desc(), Feedback.id.desc())
        )
    ).unique().all()
    return [
        [
            row.id,
            row.created_at,
            row.updated_at,
            row.category,
            row.status,
            row.rating,
            row.message,
            row.admin_note,
            row.attachment_id,
            row.user_id,
            user.email,
            user.display_name,
            user.role,
        ]
        for row, user in rows
    ]


# ---------------------------------------------------------------------------
# AI error reports
# ---------------------------------------------------------------------------
AI_REPORT_CSV_HEADERS: tuple[str, ...] = (
    "id",
    "created_at",
    "updated_at",
    "status",
    "description",
    "message_text",
    "sources",
    "model",
    "prompt_version",
    "provider",
    "message_created_at",
    "context_version",
    "task_id",
    "tutor_session_id",
    "tutor_message_id",
    "ticket_id",
    "ticket_number",
    "admin_note",
    "user_id",
    "user_email",
    "user_display_name",
    "user_role",
)


def _admin_ai_report_dict(
    report: AiErrorReport,
    user: User | None = None,
    ticket_number: str | None = None,
    *,
    include_user: bool = False,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": report.id,
        "user_id": report.user_id,
        "ticket_id": report.ticket_id,
        "tutor_session_id": report.tutor_session_id,
        "tutor_message_id": report.tutor_message_id,
        "task_id": report.task_id,
        "description": report.description,
        "message_text": report.message_text,
        "sources": report.sources,
        "model": report.model,
        "prompt_version": report.prompt_version,
        "provider": report.provider,
        "message_created_at": report.message_created_at,
        "context_version": report.context_version,
        "status": report.status,
        "admin_note": report.admin_note,
        "created_at": report.created_at,
        "updated_at": report.updated_at,
    }
    if ticket_number is not None:
        data["ticket_number"] = ticket_number
    if include_user:
        data["user"] = user_brief(user) if user is not None else None
    return data


def _ai_report_conds(*, status: str | None = None, q: str | None = None) -> list[Any]:
    conds: list[Any] = []
    if status:
        conds.append(AiErrorReport.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conds.append(
            or_(
                AiErrorReport.description.ilike(pattern),
                AiErrorReport.message_text.ilike(pattern),
                AiErrorReport.model.ilike(pattern),
                User.email.ilike(pattern),
                User.display_name.ilike(pattern),
                SupportTicket.ticket_number.ilike(pattern),
            )
        )
    return conds


async def admin_list_ai_reports(
    db: AsyncSession,
    *,
    status: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    conds = _ai_report_conds(status=status, q=q)
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(AiErrorReport)
            .join(User, User.id == AiErrorReport.user_id)
            .outerjoin(SupportTicket, SupportTicket.id == AiErrorReport.ticket_id)
            .where(*conds)
        )
        or 0
    )
    rows = (
        await db.execute(
            select(AiErrorReport, User, SupportTicket.ticket_number)
            .join(User, User.id == AiErrorReport.user_id)
            .outerjoin(SupportTicket, SupportTicket.id == AiErrorReport.ticket_id)
            .where(*conds)
            .order_by(AiErrorReport.created_at.desc(), AiErrorReport.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    items = [
        _admin_ai_report_dict(report, user, ticket_number, include_user=True)
        for report, user, ticket_number in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


async def admin_get_ai_report(db: AsyncSession, report_id: uuid.UUID) -> dict[str, Any]:
    report = await db.scalar(select(AiErrorReport).where(AiErrorReport.id == report_id))
    if report is None:
        raise not_found("ai_report_not_found", "Жалоба на ответ AI не найдена.")
    user = await db.scalar(select(User).where(User.id == report.user_id))
    data = _admin_ai_report_dict(report, user, include_user=True)
    ticket_brief: dict[str, Any] | None = None
    if report.ticket_id is not None:
        ticket = await db.scalar(select(SupportTicket).where(SupportTicket.id == report.ticket_id))
        if ticket is not None:
            ticket_brief = {
                "id": ticket.id,
                "ticket_number": ticket.ticket_number,
                "status": ticket.status,
                "subject": ticket.subject,
                "priority": ticket.priority,
            }
            data["ticket_number"] = ticket.ticket_number
    data["ticket"] = ticket_brief
    task_brief: dict[str, Any] | None = None
    if report.task_id is not None:
        task = await db.scalar(select(Task).where(Task.id == report.task_id))
        if task is not None:
            task_brief = {
                "id": task.id,
                "slug": task.slug,
                "exam_type": task.exam_type,
                "statement_preview": " ".join((task.statement or "").split())[:300],
            }
    data["task"] = task_brief
    return data


async def admin_update_ai_report(
    db: AsyncSession,
    admin: AdminUser,
    report_id: uuid.UUID,
    payload: AdminAiReportPatchRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    report = await db.scalar(select(AiErrorReport).where(AiErrorReport.id == report_id))
    if report is None:
        raise not_found("ai_report_not_found", "Жалоба на ответ AI не найдена.")
    old_status = report.status
    report.status = payload.status
    if "admin_note" in payload.model_fields_set:
        report.admin_note = (payload.admin_note or "").strip() or None
    report.updated_at = utcnow()
    await db.flush()
    await audit(
        db,
        admin,
        "ai_report.update",
        "ai_error_report",
        report.id,
        {
            "status": {"old": old_status, "new": report.status},
            "admin_note": report.admin_note,
            "ticket_id": str(report.ticket_id) if report.ticket_id else None,
        },
        request=request,
    )
    await _commit(db)
    return await admin_get_ai_report(db, report.id)


async def admin_ai_reports_csv_rows(
    db: AsyncSession, *, status: str | None = None, q: str | None = None
) -> list[list[Any]]:
    conds = _ai_report_conds(status=status, q=q)
    rows = (
        await db.execute(
            select(AiErrorReport, User, SupportTicket.ticket_number)
            .join(User, User.id == AiErrorReport.user_id)
            .outerjoin(SupportTicket, SupportTicket.id == AiErrorReport.ticket_id)
            .where(*conds)
            .order_by(AiErrorReport.created_at.desc(), AiErrorReport.id.desc())
        )
    ).all()
    out: list[list[Any]] = []
    for report, user, ticket_number in rows:
        out.append(
            [
                report.id,
                report.created_at,
                report.updated_at,
                report.status,
                report.description,
                report.message_text,
                report.sources,
                report.model,
                report.prompt_version,
                report.provider,
                report.message_created_at,
                report.context_version,
                report.task_id,
                report.tutor_session_id,
                report.tutor_message_id,
                report.ticket_id,
                ticket_number,
                report.admin_note,
                report.user_id,
                user.email,
                user.display_name,
                user.role,
            ]
        )
    return out


# ---------------------------------------------------------------------------
# AI quality events
# ---------------------------------------------------------------------------
QUALITY_EVENT_CSV_HEADERS: tuple[str, ...] = (
    "id",
    "created_at",
    "event_type",
    "severity",
    "status",
    "resolved_at",
    "user_id",
    "user_email",
    "user_display_name",
    "tutor_session_id",
    "tutor_message_id",
    "task_id",
    "provider",
    "model",
    "prompt_version",
    "details",
)


def _admin_quality_event_dict(row: AiQualityEvent, user: User | None) -> dict[str, Any]:
    return {
        "id": row.id,
        "event_type": row.event_type,
        "severity": row.severity,
        "status": row.status,
        "user_id": row.user_id,
        "user": user_brief(user) if user is not None else None,
        "tutor_session_id": row.tutor_session_id,
        "tutor_message_id": row.tutor_message_id,
        "task_id": row.task_id,
        "provider": row.provider,
        "model": row.model,
        "prompt_version": row.prompt_version,
        "details": row.details,
        "resolved_at": row.resolved_at,
        "created_at": row.created_at,
    }


async def admin_list_quality_events(
    db: AsyncSession,
    *,
    event_type: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    # q ищем по текстовым полям и JSON details (cast to text — переносимо SQLite/Postgres).
    conds: list[Any] = []
    if event_type:
        conds.append(AiQualityEvent.event_type == event_type)
    if severity:
        conds.append(AiQualityEvent.severity == severity)
    if status:
        conds.append(AiQualityEvent.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        from sqlalchemy import String, cast

        conds.append(
            or_(
                AiQualityEvent.model.ilike(pattern),
                AiQualityEvent.provider.ilike(pattern),
                cast(AiQualityEvent.details, String).ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(AiQualityEvent)
            .outerjoin(User, User.id == AiQualityEvent.user_id)
            .where(*conds)
        )
        or 0
    )
    rows = (
        await db.execute(
            select(AiQualityEvent, User)
            .outerjoin(User, User.id == AiQualityEvent.user_id)
            .where(*conds)
            .order_by(AiQualityEvent.created_at.desc(), AiQualityEvent.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "items": [_admin_quality_event_dict(row, user) for row, user in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


async def admin_update_quality_event(
    db: AsyncSession,
    admin: AdminUser,
    event_id: uuid.UUID,
    payload: AdminQualityEventPatchRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    row = await db.scalar(select(AiQualityEvent).where(AiQualityEvent.id == event_id))
    if row is None:
        raise not_found("quality_event_not_found", "Событие контроля качества не найдено.")
    old_status = row.status
    row.status = payload.status
    if payload.status == "resolved":
        if row.resolved_at is None:
            row.resolved_at = utcnow()
    else:
        row.resolved_at = None
    await db.flush()
    await audit(
        db,
        admin,
        "quality_event.update",
        "ai_quality_event",
        row.id,
        {
            "status": {"old": old_status, "new": row.status},
            "event_type": row.event_type,
            "severity": row.severity,
        },
        request=request,
    )
    await _commit(db)
    user = await db.scalar(select(User).where(User.id == row.user_id)) if row.user_id else None
    return _admin_quality_event_dict(row, user)


async def admin_quality_events_csv_rows(
    db: AsyncSession,
    *,
    event_type: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    q: str | None = None,
) -> list[list[Any]]:
    from sqlalchemy import String, cast

    conds: list[Any] = []
    if event_type:
        conds.append(AiQualityEvent.event_type == event_type)
    if severity:
        conds.append(AiQualityEvent.severity == severity)
    if status:
        conds.append(AiQualityEvent.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conds.append(
            or_(
                AiQualityEvent.model.ilike(pattern),
                AiQualityEvent.provider.ilike(pattern),
                cast(AiQualityEvent.details, String).ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    rows = (
        await db.execute(
            select(AiQualityEvent, User)
            .outerjoin(User, User.id == AiQualityEvent.user_id)
            .where(*conds)
            .order_by(AiQualityEvent.created_at.desc(), AiQualityEvent.id.desc())
        )
    ).all()
    return [
        [
            row.id,
            row.created_at,
            row.event_type,
            row.severity,
            row.status,
            row.resolved_at,
            row.user_id,
            user.email if user else "",
            user.display_name if user else "",
            row.tutor_session_id,
            row.tutor_message_id,
            row.task_id,
            row.provider,
            row.model,
            row.prompt_version,
            row.details,
        ]
        for row, user in rows
    ]


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------
async def admin_list_audit_logs(
    db: AsyncSession,
    *,
    action: str | None = None,
    entity_type: str | None = None,
    admin_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    conds: list[Any] = []
    if action:
        conds.append(AdminAuditLog.action == action)
    if entity_type:
        conds.append(AdminAuditLog.entity_type == entity_type)
    if admin_id is not None:
        conds.append(AdminAuditLog.admin_id == admin_id)
    total = int(
        await db.scalar(select(func.count()).select_from(AdminAuditLog).where(*conds)) or 0
    )
    rows = (
        await db.scalars(
            select(AdminAuditLog)
            .where(*conds)
            .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    items = [AdminAuditLogOut.model_validate(row).model_dump() for row in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


__all__ = [
    "AI_REPORT_CSV_HEADERS",
    "FEEDBACK_CSV_HEADERS",
    "QUALITY_EVENT_CSV_HEADERS",
    "REVIEW_CSV_HEADERS",
    "TICKET_CSV_HEADERS",
    "admin_ai_reports_csv_rows",
    "admin_feedback_csv_rows",
    "admin_get_ai_report",
    "admin_list_ai_reports",
    "admin_list_audit_logs",
    "admin_list_feedback",
    "admin_list_quality_events",
    "admin_list_reviews",
    "admin_list_tickets",
    "admin_quality_events_csv_rows",
    "admin_reply_ticket",
    "admin_reviews_csv_rows",
    "admin_ticket_detail",
    "admin_tickets_csv_rows",
    "admin_update_ai_report",
    "admin_update_feedback",
    "admin_update_quality_event",
    "admin_update_review",
    "admin_update_ticket",
    "audit",
    "user_brief",
]
