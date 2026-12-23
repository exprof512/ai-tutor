"""Маршруты обратной связи: POST /feedback, GET /feedback/mine."""

from __future__ import annotations

from fastapi import APIRouter, Query, status

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.schemas.common import ErrorResponse
from app.schemas.feedback import FeedbackCreate, FeedbackList, FeedbackOut
from app.services.feedback import create_feedback, list_my_feedback

router = APIRouter(prefix="/feedback", tags=["feedback"], responses=PROTECTED_RESPONSES)


@router.post(
    "",
    response_model=FeedbackOut,
    status_code=status.HTTP_201_CREATED,
    summary="Оставить обратную связь (идея/баг/контент)",
    responses={
        429: {"model": ErrorResponse, "description": "Дневной лимит обратной связи (Retry-After)."}
    },
)
async def post_feedback(
    payload: FeedbackCreate, user: CurrentUser, db: DbSession
) -> FeedbackOut:
    return await create_feedback(db, user, payload)


@router.get("/mine", response_model=FeedbackList, summary="Моя обратная связь")
async def get_my_feedback(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> FeedbackList:
    return await list_my_feedback(db, user, limit=limit, offset=offset)


__all__ = ["router"]
