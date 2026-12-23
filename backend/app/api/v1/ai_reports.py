"""Жалобы на ответы AI: POST /ai-reports, GET /ai-reports/mine."""

from __future__ import annotations

from fastapi import APIRouter, Query, status

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.schemas.common import ErrorResponse
from app.schemas.feedback import AiReportCreate, AiReportCreateResponse, AiReportList
from app.services.feedback import create_ai_report, list_my_ai_reports

router = APIRouter(prefix="/ai-reports", tags=["ai-reports"], responses=PROTECTED_RESPONSES)


@router.post(
    "",
    response_model=AiReportCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Пожаловаться на ответ AI (создаёт обращение с контекстом)",
    responses={
        404: {"model": ErrorResponse, "description": "Сессия/сообщение не найдены или чужие."},
        409: {"model": ErrorResponse, "description": "Обращение уже создано."},
        429: {"model": ErrorResponse, "description": "Дневной лимит жалоб (Retry-After)."},
    },
)
async def post_ai_report(
    payload: AiReportCreate, user: CurrentUser, db: DbSession
) -> AiReportCreateResponse:
    return await create_ai_report(db, user, payload)


@router.get("/mine", response_model=AiReportList, summary="Мои жалобы на ответы AI")
async def get_my_ai_reports(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AiReportList:
    return await list_my_ai_reports(db, user, limit=limit, offset=offset)


__all__ = ["router"]
