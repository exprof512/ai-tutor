"""Маршруты адаптивной диагностики: /diagnostics/*."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, status

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.core.roles import require_student
from app.schemas.common import ErrorResponse
from app.schemas.diagnostics import (
    DiagnosticAnswerRequest,
    DiagnosticAnswerResponse,
    DiagnosticResult,
    DiagnosticStartRequest,
    DiagnosticState,
)
from app.services.diagnostics import (
    answer_diagnostic,
    get_diagnostic_result,
    get_diagnostic_state,
    start_diagnostic,
)

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"], responses=PROTECTED_RESPONSES)


@router.post(
    "/start",
    response_model=DiagnosticState,
    status_code=status.HTTP_201_CREATED,
    summary="Начать или продолжить адаптивную диагностику (до 10 вопросов, 900 секунд)",
    responses={
        402: {"model": ErrorResponse, "description": "quota_exceeded (diagnostics_per_month)."},
        409: {"model": ErrorResponse, "description": "profile_required и др."},
    },
)
async def post_start(
    payload: DiagnosticStartRequest, user: CurrentUser, db: DbSession
) -> DiagnosticState:
    """Активная сессия того же экзамена возобновляется (без списания квоты);
    новая сессия списывает квоту ``diagnostics`` (402 при превышении);
    истёкшие сессии завершаются, после чего создаётся новая."""
    # Extension v2: диагностика — только для ученика (родитель → 403 role_forbidden).
    require_student(user)
    return await start_diagnostic(db, user, payload)


@router.get(
    "/{session_id}",
    response_model=DiagnosticState,
    summary="Состояние диагностики (автозавершение по времени)",
    responses={404: {"model": ErrorResponse, "description": "diagnostic_not_found."}},
)
async def get_state(session_id: UUID, user: CurrentUser, db: DbSession) -> DiagnosticState:
    return await get_diagnostic_state(db, user, session_id)


@router.post(
    "/{session_id}/answer",
    response_model=DiagnosticAnswerResponse,
    summary="Ответить на текущий вопрос",
    responses={
        404: {"model": ErrorResponse, "description": "diagnostic_not_found."},
        409: {
            "model": ErrorResponse,
            "description": "diagnostic_wrong_task / diagnostic_already_completed / diagnostic_expired.",
        },
    },
)
async def post_answer(
    session_id: UUID,
    payload: DiagnosticAnswerRequest,
    user: CurrentUser,
    db: DbSession,
) -> DiagnosticAnswerResponse:
    """is_correct/эталон до завершения не возвращаются; early-stop после ≥8
    ответов при высокой confidence (≥6 навыков, средняя ≥0.78), иначе после
    10-го ответа — result. В ответе также stop_reason/confidence."""
    require_student(user)
    return await answer_diagnostic(db, user, session_id, payload)


@router.get(
    "/{session_id}/result",
    response_model=DiagnosticResult,
    summary="Результат диагностики",
    responses={
        404: {"model": ErrorResponse, "description": "diagnostic_not_found."},
        409: {"model": ErrorResponse, "description": "diagnostic_not_completed."},
    },
)
async def get_result(session_id: UUID, user: CurrentUser, db: DbSession) -> DiagnosticResult:
    return await get_diagnostic_result(db, user, session_id)


__all__ = ["router"]
