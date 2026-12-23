"""In-app уведомления: создание, список, прочтение.

Публичные helper'ы для других сервисов (tutor, diagnostics, admin/support,
billing, family):

* :func:`create_notification` — создать уведомление пользователю (flush без commit);
* :func:`notify_parents_of_child` — разослать уведомление родителям ребёнка,
  у которых есть **active**-связь и разрешение ``receive_notifications``.

Обе функции не коммитят транзакцию: caller сам решает, когда делать commit.
Если пользователь не найден/деактивирован, ``create_notification`` возвращает
``None`` (не роняет основной сценарий). Неизвестный тип — ``ValueError``.
"""

from __future__ import annotations

import uuid
from typing import Any, Iterable

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import not_found
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Notification, ParentStudentLink, ParentalPermission, User
from app.schemas.notifications import (
    NotificationListOut,
    NotificationOut,
    NotificationReadAllOut,
)

logger = get_logger("exam_tutor.notifications")

# Должно совпадать с CHECK-ограничением notifications.type (см. EXTENSION_SPEC §2.2).
NOTIFICATION_TYPES: frozenset[str] = frozenset(
    {
        "diagnostic_completed",
        "tutor_solved",
        "ticket_reply",
        "subscription_activated",
        "subscription_canceled",
        "report_ready",
        "family_link",
    }
)

_TITLE_MAX = 160
_MAX_LIMIT = 100


def _as_uuid(value: uuid.UUID | str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def _normalize_type(value: str | None) -> str:
    normalized = str(value or "").strip()
    if normalized not in NOTIFICATION_TYPES:
        raise ValueError(
            "Неизвестный тип уведомления: "
            f"{normalized!r}. Допустимые: {', '.join(sorted(NOTIFICATION_TYPES))}."
        )
    return normalized


async def create_notification(
    db: AsyncSession,
    user_id: uuid.UUID | str,
    notification_type: str | None = None,
    title: str | None = None,
    body: str = "",
    data: dict[str, Any] | None = None,
    *,
    type: str | None = None,  # noqa: A002 - совместимый алиас для keyword-вызова
) -> Notification | None:
    """Создать уведомление пользователю. ``flush`` без ``commit``.

    Допустимы оба варианта вызова::

        await create_notification(db, user.id, "ticket_reply", "Ответ поддержки", text, {"ticket_id": ...})
        await create_notification(db, user.id, notification_type="ticket_reply", title=..., body=..., data=...)

    Возвращает созданный ``Notification`` или ``None``, если пользователь
    не найден/деактивирован (уведомление не создаётся, исключение не бросается).
    """
    resolved_type = _normalize_type(notification_type if notification_type is not None else type)
    if title is None or not str(title).strip():
        raise ValueError("create_notification: непустой title обязателен.")
    try:
        uid = _as_uuid(user_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("create_notification: некорректный user_id.") from exc

    exists = await db.scalar(
        select(User.id).where(User.id == uid, User.is_active.is_(True)).limit(1)
    )
    if exists is None:
        logger.info(
            "notification_skipped_unknown_user",
            extra={"event": "notification_skipped_unknown_user", "user_id": str(uid)},
        )
        return None

    notification = Notification(
        user_id=uid,
        type=resolved_type,
        title=str(title).strip()[:_TITLE_MAX] or "Уведомление",
        body=str(body or ""),
        data=dict(data) if data is not None else None,
        read_at=None,
        created_at=utcnow(),
    )
    db.add(notification)
    await db.flush()
    return notification


async def notify_parents_of_child(
    db: AsyncSession,
    child_id: uuid.UUID | str,
    notification_type: str | None = None,
    title: str | None = None,
    body: str = "",
    data: dict[str, Any] | None = None,
    *,
    type: str | None = None,  # noqa: A002 - совместимый алиас
) -> list[Notification]:
    """Уведомить родителей ребёнка с active-связью и ``receive_notifications=true``.

    В ``data`` добавляются ``child_id`` и ``link_id`` (если caller их не задал) —
    по ним строится счётчик «непрочитанные по ребёнку» в кабинете родителя.
    Не коммитит. Никогда не падает из-за отсутствия связей/разрешений.
    """
    resolved_type = _normalize_type(notification_type if notification_type is not None else type)
    if title is None:
        raise ValueError("notify_parents_of_child: title обязателен.")
    try:
        cid = _as_uuid(child_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("notify_parents_of_child: некорректный child_id.") from exc

    links = (
        await db.scalars(
            select(ParentStudentLink)
            .where(
                ParentStudentLink.student_user_id == cid,
                ParentStudentLink.status == "active",
            )
            .order_by(ParentStudentLink.accepted_at.asc(), ParentStudentLink.id.asc())
        )
    ).all()
    if not links:
        return []

    link_ids = [link.id for link in links]
    permission_rows = (
        await db.scalars(
            select(ParentalPermission).where(ParentalPermission.link_id.in_(link_ids))
        )
    ).all()
    permissions_by_link = {perm.link_id: perm for perm in permission_rows}

    created: list[Notification] = []
    seen_parents: set[uuid.UUID] = set()
    for link in links:
        # Нет строки разрешений (legacy) — действуют дефолты модели (все true).
        # Явный receive_notifications=false — уважаем и не шлём.
        perm = permissions_by_link.get(link.id)
        if perm is not None and not perm.receive_notifications:
            continue
        if link.parent_user_id in seen_parents:
            continue
        payload: dict[str, Any] = dict(data or {})
        payload.setdefault("child_id", str(cid))
        payload.setdefault("link_id", str(link.id))
        notification = await create_notification(
            db,
            link.parent_user_id,
            resolved_type,
            title,
            body,
            payload,
        )
        if notification is not None:
            created.append(notification)
            seen_parents.add(link.parent_user_id)
    return created


# ---------------------------------------------------------------------------
# Чтение / прочтение (GET /notifications, POST /notifications/{id}/read, read-all)
# ---------------------------------------------------------------------------
async def _unread_count(db: AsyncSession, user_id: uuid.UUID) -> int:
    rows = (
        await db.scalars(
            select(Notification.id).where(
                Notification.user_id == user_id, Notification.read_at.is_(None)
            )
        )
    ).all()
    return len(rows)


async def list_notifications(
    db: AsyncSession,
    user: User,
    *,
    unread_only: bool = False,
    limit: int = 30,
    offset: int = 0,
) -> NotificationListOut:
    safe_limit = max(1, min(int(limit), _MAX_LIMIT))
    safe_offset = max(0, int(offset))
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = (
        await db.scalars(
            stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset(safe_offset)
            .limit(safe_limit)
        )
    ).all()
    unread = await _unread_count(db, user.id)
    return NotificationListOut(
        items=[NotificationOut.model_validate(row) for row in rows],
        unread_count=unread,
    )


async def mark_notification_read(
    db: AsyncSession, user: User, notification_id: uuid.UUID
) -> NotificationOut:
    notification = await db.scalar(
        select(Notification).where(
            Notification.id == notification_id, Notification.user_id == user.id
        )
    )
    if notification is None:
        raise not_found("notification_not_found", "Уведомление не найдено.")
    if notification.read_at is None:
        notification.read_at = utcnow()
    await db.commit()
    await db.refresh(notification)
    return NotificationOut.model_validate(notification)


async def mark_all_notifications_read(db: AsyncSession, user: User) -> NotificationReadAllOut:
    now = utcnow()
    result = await db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=now)
    )
    await db.commit()
    updated = int(result.rowcount or 0)
    return NotificationReadAllOut(updated=updated, unread_count=0)


__all__ = [
    "NOTIFICATION_TYPES",
    "create_notification",
    "list_notifications",
    "mark_all_notifications_read",
    "mark_notification_read",
    "notify_parents_of_child",
]
