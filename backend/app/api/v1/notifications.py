"""Маршруты in-app уведомлений: /notifications/*."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.schemas.common import ErrorResponse
from app.schemas.notifications import (
    NotificationListOut,
    NotificationOut,
    NotificationReadAllOut,
)
from app.services.notifications import (
    list_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)

router = APIRouter(prefix="/notifications", tags=["notifications"], responses=PROTECTED_RESPONSES)


@router.get(
    "",
    response_model=NotificationListOut,
    summary="Уведомления пользователя (ученик/родитель)",
)
async def get_notifications(
    user: CurrentUser,
    db: DbSession,
    unread_only: bool = Query(default=False),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> NotificationListOut:
    """``unread_count`` — общее число непрочитанных (не зависит от limit/фильтра)."""
    return await list_notifications(db, user, unread_only=unread_only, limit=limit, offset=offset)


@router.post(
    "/read-all",
    response_model=NotificationReadAllOut,
    summary="Отметить все уведомления прочитанными",
)
async def post_read_all(user: CurrentUser, db: DbSession) -> NotificationReadAllOut:
    return await mark_all_notifications_read(db, user)


@router.post(
    "/{notification_id}/read",
    response_model=NotificationOut,
    summary="Отметить уведомление прочитанным",
    responses={404: {"model": ErrorResponse, "description": "notification_not_found."}},
)
async def post_read(
    notification_id: UUID, user: CurrentUser, db: DbSession
) -> NotificationOut:
    """Чужое/несуществующее уведомление → 404 (не раскрываем существование)."""
    return await mark_notification_read(db, user, notification_id)


__all__ = ["router"]
