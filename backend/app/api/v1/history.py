"""Маршруты истории и работы над ошибками (Extension v2).

* ``GET /history`` — объединённая история (tutor / standalone attempts / diagnostics);
* ``GET /history/{activity_type}/{id}`` — полная карточка записи;
* ``GET /mistakes``, ``POST /mistakes/{id}/resolve`` — работа над ошибками.

Родительские маршруты ``/family/children/{id}/history...`` и ``.../mistakes``
живут в :mod:`app.api.v1.family` и переиспользуют те же сервисы после проверки
active-связи и разрешений.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.schemas.common import ErrorResponse
from app.schemas.history import (
    HistoryDetailOut,
    HistoryListOut,
    MistakeListOut,
    MistakeOut,
)
from app.services.history import get_history_detail, list_history, list_mistakes, resolve_mistake

router = APIRouter(tags=["history"], responses=PROTECTED_RESPONSES)

HistoryActivityQuery = Literal[
    "all", "tutor", "tutor_session", "task_attempt", "diagnostic"
]
HistoryResultQuery = Literal[
    "all",
    "correct",
    "incorrect",
    "partial",
    "solved",
    "solution_shown",
    "in_progress",
    "completed",
    "abandoned",
]
MistakeStatusQuery = Literal["all", "open", "resolved"]


async def history_query(
    activity_type: HistoryActivityQuery = Query(
        default="all",
        description="all | tutor (tutor_session) | task_attempt | diagnostic",
    ),
    subject_code: str | None = Query(default=None, min_length=1, max_length=32),
    date_from: date | None = Query(default=None, description="Начало периода (UTC), включительно"),
    date_to: date | None = Query(default=None, description="Конец периода (UTC), включительно"),
    topic_id: int | None = Query(default=None, ge=1),
    result: HistoryResultQuery | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Общие query-параметры ``GET /history`` и родительского ``.../history``."""
    return {
        "activity_type": activity_type,
        "subject_code": subject_code,
        "date_from": date_from,
        "date_to": date_to,
        "topic_id": topic_id,
        "result": result,
        "q": q,
        "limit": limit,
        "offset": offset,
    }


async def mistake_query(
    status: MistakeStatusQuery = Query(default="all", description="all | open | resolved"),
    subject_code: str | None = Query(default=None, min_length=1, max_length=32),
    topic_id: int | None = Query(default=None, ge=1),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Общие query-параметры ``GET /mistakes`` и родительского ``.../mistakes``."""
    return {
        "status": status,
        "subject_code": subject_code,
        "topic_id": topic_id,
        "q": q,
        "limit": limit,
        "offset": offset,
    }


@router.get(
    "/history",
    response_model=HistoryListOut,
    summary="История действий: тьютор, попытки, диагностики",
)
async def get_history(
    user: CurrentUser,
    db: DbSession,
    filters: dict[str, Any] = Depends(history_query),
) -> HistoryListOut:
    """Список с фильтрами; записи старше лимита тарифа ``history_days`` скрыты.

    ``history_limited=true`` означает, что часть подходящих записей скрыта
    тарифом. Подробности старых записей → 402 ``history_expired``.
    """
    return await list_history(db, user, **filters)


@router.get(
    "/history/{activity_type}/{item_id}",
    response_model=HistoryDetailOut,
    summary="Полная запись истории",
    responses={
        402: {"model": ErrorResponse, "description": "history_expired: запись старше лимита тарифа."},
        404: {"model": ErrorResponse, "description": "history_item_not_found: нет записи или она чужая."},
    },
)
async def get_history_item(
    activity_type: str,
    item_id: UUID,
    user: CurrentUser,
    db: DbSession,
) -> HistoryDetailOut:
    """``activity_type``: ``tutor_session`` | ``task_attempt`` | ``diagnostic``."""
    return await get_history_detail(db, user, activity_type, item_id)


@router.get(
    "/mistakes",
    response_model=MistakeListOut,
    summary="Работа над ошибками",
)
async def get_mistakes(
    user: CurrentUser,
    db: DbSession,
    filters: dict[str, Any] = Depends(mistake_query),
) -> MistakeListOut:
    return await list_mistakes(db, user, **filters)


@router.post(
    "/mistakes/{mistake_id}/resolve",
    response_model=MistakeOut,
    summary="Отметить ошибку проработанной",
    responses={404: {"model": ErrorResponse, "description": "mistake_not_found."}},
)
async def post_resolve_mistake(
    mistake_id: UUID, user: CurrentUser, db: DbSession
) -> MistakeOut:
    """Идемпотентно: повторный вызов возвращает уже resolved-ошибку."""
    return await resolve_mistake(db, user, mistake_id)


__all__ = ["history_query", "mistake_query", "router"]
