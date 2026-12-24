"""AI-тьютор: /api/v1/tutor/* (контракт docs/API.md §6).

Владелец — ai-rag. Роутер подключается backend-core в ``api/v1/router.py``
с префиксом ``/api/v1`` (здесь только ``/tutor``).

* ownership: чужая сессия → 404 ``tutor_session_not_found`` (не раскрываем
  существование чужого ресурса);
* AI rate limit: ``Depends(ai_rate_limit)`` на создании сессии и отправке
  сообщений (hint/explain — тоже AI-маршрут); rewind/list/get не лимитируются
  AI-лимитом (общий лимит — middleware backend-core);
* ошибки AI маппятся в единый error-envelope: ``ai_not_configured`` 503,
  ``ai_unavailable`` 503, ``ai_invalid_response`` 502.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.v1.deps import CurrentUser, DbSession
from app.core.errors import AppError
from app.core.rate_limit import ai_rate_limit
from app.core.roles import require_student
from app.schemas.tutor import (
    TutorMessageCreate,
    TutorSessionCreate,
    TutorSessionList,
    TutorSessionOut,
)
from app.services.ai.errors import AIError
from app.services.ai.service import AIService, get_ai_service
from app.services.billing import check_cost_budget, consume as consume_quota
from app.services.rag.service import RAGService, get_rag_service
from app.services.tutor.service import TutorService

router = APIRouter(prefix="/tutor", tags=["AI Tutor"])

_AI_CODES = {
    "ai_not_configured": 503,
    "ai_unavailable": 503,
    "ai_invalid_response": 502,
}


def _to_app_error(exc: AIError) -> AppError:
    code = exc.code if exc.code in _AI_CODES else "ai_unavailable"
    return AppError(code, exc.message, _AI_CODES[code])


def _service(
    db: DbSession,
    ai_service: AIService = Depends(get_ai_service),
    rag_service: RAGService = Depends(get_rag_service),
) -> TutorService:
    return TutorService(db, ai_service=ai_service, rag_service=rag_service)


@router.post(
    "/sessions",
    response_model=TutorSessionOut,
    status_code=status.HTTP_201_CREATED,
    summary="Создать сессию тьютора и приветствие",
)
async def create_tutor_session(
    payload: TutorSessionCreate,
    user: CurrentUser,
    db: DbSession,
    _rate: None = Depends(ai_rate_limit),
    ai_service: AIService = Depends(get_ai_service),
    rag_service: RAGService = Depends(get_rag_service),
) -> TutorSessionOut:
    require_student(user)
    # Extension v2: entitlement-квоты и ограничение расходов на пользователя.
    await check_cost_budget(db, user.id)
    await consume_quota(db, user.id, "ai_messages")
    service = TutorService(db, ai_service=ai_service, rag_service=rag_service)
    try:
        return await service.create_session(user, payload)
    except AIError as exc:
        raise _to_app_error(exc) from exc


@router.get(
    "/sessions",
    response_model=TutorSessionList,
    summary="Последние сессии тьютора пользователя",
)
async def list_tutor_sessions(
    user: CurrentUser,
    db: DbSession,
    task_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=50),
) -> TutorSessionList:
    service = TutorService(db)
    return await service.list_sessions(user, task_id=task_id, limit=limit)


@router.get(
    "/sessions/{session_id}",
    response_model=TutorSessionOut,
    summary="Восстановить чат сессии",
)
async def get_tutor_session(
    session_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
) -> TutorSessionOut:
    service = TutorService(db)
    return await service.get_session(user, session_id)


@router.post(
    "/sessions/{session_id}/messages",
    response_model=TutorSessionOut,
    summary="Отправить сообщение / запросить подсказку или объяснение",
)
async def post_tutor_message(
    session_id: uuid.UUID,
    payload: TutorMessageCreate,
    user: CurrentUser,
    db: DbSession,
    _rate: None = Depends(ai_rate_limit),
    ai_service: AIService = Depends(get_ai_service),
    rag_service: RAGService = Depends(get_rag_service),
) -> TutorSessionOut:
    require_student(user)
    # Extension v2: каждый AI-ход расходует дневную/месячную квоту и бюджет.
    await check_cost_budget(db, user.id)
    await consume_quota(db, user.id, "ai_messages")
    service = TutorService(db, ai_service=ai_service, rag_service=rag_service)
    try:
        return await service.post_message(user, session_id, payload)
    except AIError as exc:
        raise _to_app_error(exc) from exc


@router.post(
    "/sessions/{session_id}/rewind",
    response_model=TutorSessionOut,
    summary="Откатить последнюю пару ход-ответ",
)
async def rewind_tutor_session(
    session_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
) -> TutorSessionOut:
    require_student(user)
    service = TutorService(db)
    return await service.rewind(user, session_id)


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Удалить диалог тьютора (только владелец)",
)
async def delete_tutor_session(
    session_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
) -> Response:
    require_student(user)
    service = TutorService(db)
    await service.delete_session(user, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
