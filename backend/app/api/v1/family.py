"""Семейные маршруты: /family/* (Extension v2).

Роли:

* родитель: ``POST /family/link-requests``, ``GET /family/children*``;
* ученик: ``GET/POST /family/link-requests*``, ``PATCH /family/links/{id}/permissions``;
* обе роли: ``GET /family/links``, ``DELETE /family/links/{id}``, уведомления
  (см. :mod:`app.api.v1.notifications`).

Доступ к данным ребёнка: только ``active``-связь (иначе 404 ``child_not_found``)
и соответствующее разрешение (иначе 403 ``permission_denied``).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.history import history_query, mistake_query
from app.api.v1.responses import PROTECTED_RESPONSES
from app.schemas.common import ErrorResponse
from app.schemas.diagnostics import DiagnosticResult
from app.schemas.family import (
    FamilyChildDiagnosticsOut,
    FamilyChildOverview,
    FamilyChildProgressOut,
    FamilyChildrenOut,
    FamilyLinkOut,
    FamilyLinkRequestsOut,
    FamilyLinksOut,
    FamilyReportOut,
    LinkCreateRequest,
    LinkRespondRequest,
    PermissionsUpdateRequest,
)
from app.schemas.history import HistoryDetailOut, HistoryListOut, MistakeListOut
from app.schemas.study_plan import StudyPlanOut
from app.services import family as family_service

router = APIRouter(prefix="/family", tags=["family"], responses=PROTECTED_RESPONSES)

_NOT_FOUND_LINK = {404: {"model": ErrorResponse, "description": "link_not_found / link_request_not_found."}}
_CHILD_ACCESS = {
    403: {"model": ErrorResponse, "description": "permission_denied / role_forbidden."},
    404: {"model": ErrorResponse, "description": "child_not_found: нет active-связи с ребёнком."},
}


# ---------------------------------------------------------------------------
# Связи и заявки
# ---------------------------------------------------------------------------
@router.get(
    "/links",
    response_model=FamilyLinksOut,
    summary="Связи родителя/ученика и pending-заявки",
)
async def get_links(user: CurrentUser, db: DbSession) -> FamilyLinksOut:
    """Обе роли. ``links`` (алиас ``items``) + ``pending_requests``.

    ``direction`` — относительно текущего пользователя: ``outgoing`` у
    родителя, ``incoming`` у ученика; ``counterpart`` — вторая сторона.
    """
    return await family_service.get_family_links(db, user)


@router.post(
    "/link-requests",
    response_model=FamilyLinkOut,
    status_code=status.HTTP_201_CREATED,
    summary="Родитель: отправить запрос на привязку ученику",
    responses={
        402: {"model": ErrorResponse, "description": "quota_exceeded: лимит max_children тарифа."},
        403: {"model": ErrorResponse, "description": "role_forbidden: только родитель."},
        404: {"model": ErrorResponse, "description": "student_not_found."},
        409: {"model": ErrorResponse, "description": "link_already_exists: pending/active уже есть."},
        422: {"model": ErrorResponse, "description": "cannot_link_self / валидация."},
    },
)
async def post_link_request(
    payload: LinkCreateRequest, user: CurrentUser, db: DbSession
) -> FamilyLinkOut:
    """Создаёт pending-заявку; ученик увидит её в ``GET /family/link-requests``."""
    return await family_service.create_link_request(db, user, payload)


@router.get(
    "/link-requests",
    response_model=FamilyLinkRequestsOut,
    summary="Ученик: входящие pending-заявки родителей",
    responses={403: {"model": ErrorResponse, "description": "role_forbidden: только ученик."}},
)
async def get_link_requests(user: CurrentUser, db: DbSession) -> FamilyLinkRequestsOut:
    return await family_service.get_link_requests(db, user)


@router.post(
    "/link-requests/{link_id}/respond",
    response_model=FamilyLinkOut,
    summary="Ученик: принять или отклонить запрос родителя",
    responses={
        403: {"model": ErrorResponse, "description": "role_forbidden: только ученик."},
        404: {"model": ErrorResponse, "description": "link_request_not_found (чужая/несуществующая)."},
        409: {"model": ErrorResponse, "description": "link_not_pending: уже обработан."},
        **_NOT_FOUND_LINK,
    },
)
async def post_respond(
    link_id: UUID, payload: LinkRespondRequest, user: CurrentUser, db: DbSession
) -> FamilyLinkOut:
    """``accept=true`` → active + permissions + family_members(child) + consent.

    ``share_history`` (если передан) переопределяет ``view_tutor_history``;
    иначе используется значение из заявки.
    """
    return await family_service.respond_link_request(db, user, link_id, payload)


@router.patch(
    "/links/{link_id}/permissions",
    response_model=FamilyLinkOut,
    summary="Ученик: изменить разрешения родителя",
    responses={
        403: {"model": ErrorResponse, "description": "role_forbidden: только ученик."},
        404: {"model": ErrorResponse, "description": "link_not_found."},
        409: {"model": ErrorResponse, "description": "link_not_active: связь не active."},
    },
)
async def patch_permissions(
    link_id: UUID,
    payload: PermissionsUpdateRequest,
    user: CurrentUser,
    db: DbSession,
) -> FamilyLinkOut:
    """Любое подмножество 6 разрешений. ``share_history`` зеркалит ``view_tutor_history``.

    Изменения действуют немедленно. Родитель не может менять свои разрешения
    (403 ``role_forbidden``).
    """
    return await family_service.update_link_permissions(db, user, link_id, payload)


@router.delete(
    "/links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Родитель или ученик: отозвать связь (немедленно)",
    responses={
        404: {"model": ErrorResponse, "description": "link_not_found."},
        **_NOT_FOUND_LINK,
    },
)
async def delete_link(link_id: UUID, user: CurrentUser, db: DbSession) -> Response:
    """Статус → ``revoked``; ребёнок удаляется из ``family_members``; событие
    ``revoked``. После отзыва родитель может отправить новую заявку."""
    await family_service.revoke_link(db, user, link_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Дети: сводки и чтение данных
# ---------------------------------------------------------------------------
@router.get(
    "/children",
    response_model=FamilyChildrenOut,
    summary="Родитель: дети с краткими сводками",
    responses=_CHILD_ACCESS,
)
async def get_children(user: CurrentUser, db: DbSession) -> FamilyChildrenOut:
    """Только active-связи. ``items`` (алиас ``children``) + ``pending_requests``.

    Если ученик выключил ``view_progress``, сводка по нему ограничена
    (``restricted=true``, ``summary/readiness/plan_progress=null``), но карточка
    и разрешения остаются видны.
    """
    return await family_service.get_children(db, user)


@router.get(
    "/children/{student_id}/overview",
    response_model=FamilyChildOverview,
    summary="Родитель: обзор ребёнка (профиль, прогресс, диагностика, план, ошибки)",
    responses=_CHILD_ACCESS,
)
async def get_child_overview(
    student_id: UUID, user: CurrentUser, db: DbSession
) -> FamilyChildOverview:
    """Требует ``view_progress``; секции дополнительно гейтятся своими
    разрешениями (``view_diagnostics`` → latest_diagnostic, ``view_plan`` →
    plan, ``view_statistics`` → statistics)."""
    return await family_service.get_overview(db, user, student_id)


@router.get(
    "/children/{student_id}/progress",
    response_model=FamilyChildProgressOut,
    summary="Родитель: прогресс ребёнка (+ skills, если доступны)",
    responses=_CHILD_ACCESS,
)
async def get_child_progress(
    student_id: UUID,
    user: CurrentUser,
    db: DbSession,
    days: int = Query(default=30, ge=7, le=90, description="Окно динамики, 7–90 дней"),
) -> FamilyChildProgressOut:
    """``view_progress``. Форма — как ``GET /progress`` + ``skills``/``student``/``permissions``."""
    return await family_service.get_child_progress(db, user, student_id, days=days)


@router.get(
    "/children/{student_id}/diagnostics",
    response_model=FamilyChildDiagnosticsOut,
    summary="Родитель: завершённые диагностики ребёнка",
    responses=_CHILD_ACCESS,
)
async def get_child_diagnostics(
    student_id: UUID, user: CurrentUser, db: DbSession
) -> FamilyChildDiagnosticsOut:
    """``view_diagnostics``. Только completed-сессии (новые сверху)."""
    return await family_service.get_child_diagnostics(db, user, student_id)


@router.get(
    "/children/{student_id}/diagnostics/{session_id}",
    response_model=DiagnosticResult,
    summary="Родитель: результат диагностики ребёнка",
    responses={
        **_CHILD_ACCESS,
        409: {"model": ErrorResponse, "description": "diagnostic_not_completed."},
        404: {"model": ErrorResponse, "description": "diagnostic_not_found / child_not_found."},
    },
)
async def get_child_diagnostic(
    student_id: UUID,
    session_id: UUID,
    user: CurrentUser,
    db: DbSession,
) -> DiagnosticResult:
    """``view_diagnostics`` + существующий ownership-сервис результата для ребёнка."""
    return await family_service.get_child_diagnostic_result(db, user, student_id, session_id)


@router.get(
    "/children/{student_id}/plan",
    response_model=StudyPlanOut,
    summary="Родитель: активный учебный план ребёнка",
    responses={
        **_CHILD_ACCESS,
        404: {"model": ErrorResponse, "description": "child_not_found / plan_not_found."},
    },
)
async def get_child_plan(
    student_id: UUID, user: CurrentUser, db: DbSession
) -> StudyPlanOut:
    """``view_plan``. Если плана ещё нет — 404 ``plan_not_found``."""
    return await family_service.get_child_plan(db, user, student_id)


@router.get(
    "/children/{student_id}/history",
    response_model=HistoryListOut,
    summary="Родитель: история ребёнка (фильтры как в GET /history)",
    responses=_CHILD_ACCESS,
)
async def get_child_history(
    student_id: UUID,
    user: CurrentUser,
    db: DbSession,
    filters: dict[str, Any] = Depends(history_query),
) -> HistoryListOut:
    """``view_tutor_history``. ``history_days`` — effective-план ребёнка
    (включая план родителя). Записи старше лимита скрыты (``history_limited``)."""
    return await family_service.get_child_history(db, user, student_id, **filters)


@router.get(
    "/children/{student_id}/history/{activity_type}/{item_id}",
    response_model=HistoryDetailOut,
    summary="Родитель: полная запись истории ребёнка",
    responses={
        **_CHILD_ACCESS,
        402: {"model": ErrorResponse, "description": "history_expired: старше лимита тарифа."},
        404: {"model": ErrorResponse, "description": "child_not_found / history_item_not_found."},
    },
)
async def get_child_history_item(
    student_id: UUID,
    activity_type: str,
    item_id: UUID,
    user: CurrentUser,
    db: DbSession,
) -> HistoryDetailOut:
    """``view_tutor_history``. Чужая запись → 404 ``history_item_not_found``;
    запись старше лимита тарифа → 402 ``history_expired``."""
    return await family_service.get_child_history_detail(
        db, user, student_id, activity_type, item_id
    )


@router.get(
    "/children/{student_id}/mistakes",
    response_model=MistakeListOut,
    summary="Родитель: ошибки ребёнка (работа над ошибками)",
    responses=_CHILD_ACCESS,
)
async def get_child_mistakes(
    student_id: UUID,
    user: CurrentUser,
    db: DbSession,
    filters: dict[str, Any] = Depends(mistake_query),
) -> MistakeListOut:
    """``view_progress``; форма как ``GET /mistakes``."""
    return await family_service.get_child_mistakes(db, user, student_id, **filters)


@router.get(
    "/children/{student_id}/report",
    response_model=FamilyReportOut,
    summary="Родитель: отчёт о подготовке ребёнка за период",
    responses=_CHILD_ACCESS,
)
async def get_child_report(
    student_id: UUID,
    user: CurrentUser,
    db: DbSession,
    days: int = Query(default=30, ge=1, le=365, description="Период отчёта, дней (1–365)"),
) -> FamilyReportOut:
    """``view_progress``. ``extended=true`` (сравнение/динамика/навыки) — только
    при feature ``family_reports`` (тариф FAMILY); иначе базовая версия."""
    return await family_service.get_child_report(db, user, student_id, days=days)


__all__ = ["router"]
