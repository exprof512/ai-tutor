"""Маршруты индивидуального плана: /study-plan, /study-plan/refresh."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.core.errors import not_found
from app.schemas.common import ErrorResponse
from app.schemas.study_plan import StudyPlanOut
from app.services.planner import get_plan_out, refresh_plan

router = APIRouter(prefix="/study-plan", tags=["study-plan"], responses=PROTECTED_RESPONSES)

_PLAN_NOT_FOUND = {
    404: {
        "model": ErrorResponse,
        "description": "plan_not_found: диагностика не пройдена или профиль не заполнен.",
    }
}


@router.get(
    "",
    response_model=StudyPlanOut,
    summary="Активный индивидуальный план",
    responses=_PLAN_NOT_FOUND,
)
async def get_study_plan(user: CurrentUser, db: DbSession) -> StudyPlanOut:
    plan = await get_plan_out(db, user)
    if plan is None:
        raise not_found("plan_not_found", "План ещё не сформирован. Заполните профиль и пройдите диагностику.")
    return plan


@router.post(
    "/refresh",
    response_model=StudyPlanOut,
    summary="Пересчитать план по актуальной карте знаний",
    responses=_PLAN_NOT_FOUND,
)
async def post_refresh(user: CurrentUser, db: DbSession) -> StudyPlanOut:
    """Идемпотентно по смыслу: version растёт только при изменении состава/порядка."""
    plan = await refresh_plan(db, user)
    if plan is None:
        raise not_found("plan_not_found", "План ещё не сформирован. Заполните профиль и пройдите диагностику.")
    return plan


__all__ = ["router"]
