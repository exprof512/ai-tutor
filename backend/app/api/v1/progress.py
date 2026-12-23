"""Маршрут прогресса: GET /progress?days=30."""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.schemas.progress import ProgressOut
from app.services.progress import build_progress

router = APIRouter(prefix="/progress", tags=["progress"], responses=PROTECTED_RESPONSES)


@router.get("", response_model=ProgressOut, summary="Прогресс, статистика и индикатор готовности")
async def get_progress(
    user: CurrentUser,
    db: DbSession,
    days: int = Query(default=30, ge=7, le=90, description="Окно динамики, 7–90 дней"),
) -> ProgressOut:
    """Готовность доступна только при attempts_count>=10, topics_covered>=3 и завершённой диагностике.

    До этого status="insufficient_data", percent=null/level=null; basis объясняет,
    чего не хватает. Балл экзамена не прогнозируется.
    """
    return await build_progress(db, user, days=days)


__all__ = ["router"]
