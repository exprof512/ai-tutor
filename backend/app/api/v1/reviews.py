"""Маршруты отзывов о приложении: POST /reviews, GET /reviews/mine, DELETE /reviews/{id}."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Response, status

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.schemas.common import ErrorResponse
from app.schemas.feedback import ReviewCreate, ReviewList, ReviewOut
from app.services.feedback import create_review, delete_review, list_my_reviews

router = APIRouter(prefix="/reviews", tags=["reviews"], responses=PROTECTED_RESPONSES)


@router.post(
    "",
    response_model=ReviewOut,
    status_code=status.HTTP_201_CREATED,
    summary="Оставить отзыв о приложении (1–5)",
    responses={
        429: {"model": ErrorResponse, "description": "Дневной лимит отзывов (Retry-After)."}
    },
)
async def post_review(payload: ReviewCreate, user: CurrentUser, db: DbSession) -> ReviewOut:
    return await create_review(db, user, payload)


@router.get("/mine", response_model=ReviewList, summary="Мои отзывы")
async def get_my_reviews(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ReviewList:
    return await list_my_reviews(db, user, limit=limit, offset=offset)


@router.delete(
    "/{review_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Удалить свой отзыв",
    responses={404: {"model": ErrorResponse, "description": "Отзыв не найден (в т.ч. чужой)."}},
)
async def remove_review(review_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    await delete_review(db, user, review_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
