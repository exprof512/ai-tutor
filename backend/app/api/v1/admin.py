"""Административная панель: аутентификация админов, поддержка, модерация,
аналитика, тарифы/подписки, материалы, верификация, аудит.

Полный путь — ``/api/v1/admin/*`` (роутер подключается в ``api/v1/router.py``
под общим префиксом). UI отдаётся отдельным роутером ``app.admin_web_router``
на ``/admin`` без префикса ``/api/v1``.

Admin JWT — отдельный тип ``admin_access`` (claim ``scope="admin"``,
``admin_id``), TTL 8 часов. Обычный access-токен ученика/родителя не проходит
``get_current_admin``; admin-токен не проходит ``get_current_user``.

RBAC (``admin_users.role``): superadmin — всё; support — обращения/отзывы/
фидбек/AI-жалобы/quality events; analyst — только чтение (аналитика/экспорт,
подписки, аудит); content_manager — материалы и ручная верификация. Отказ →
403 ``admin_forbidden`` + запись ``admin.access_denied`` в аудите.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

import jwt
from fastapi import APIRouter, Depends, Path as PathParam, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_db
from app.core.config import Settings, get_settings
from app.core.errors import AppError, forbidden, rate_limited
from app.core.logging import get_logger
from app.core.security import (
    TokenError,
    dummy_verify,
    new_jti,
    utcnow,
    verify_password,
)
from app.models import AdminUser
from app.schemas.admin import (
    AdminAiReportPatchRequest,
    AdminFeedbackPatchRequest,
    AdminLoginRequest,
    AdminLoginResponse,
    AdminManualReviewRequest,
    AdminMaterialTaskPatchRequest,
    AdminOut,
    AdminPlanPatchRequest,
    AdminQualityEventPatchRequest,
    AdminReviewPatchRequest,
    AdminSubscriptionCancelRequest,
    AdminSubscriptionRefundRequest,
    AdminTicketPatchRequest,
    AdminTicketReplyRequest,
    AdminVerificationRulePatchRequest,
)
from app.schemas.feedback import (
    AiReportStatus,
    FeedbackStatus,
    QualityEventSeverity,
    QualityEventStatus,
    QualityEventType,
    ReviewStatus,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)
from app.services import admin_billing, admin_materials, admin_support
from app.services.admin_csv import csv_response
from app.services.admin_materials import TASKS_CSV_HEADERS
from app.services.admin_support import (
    AI_REPORT_CSV_HEADERS,
    FEEDBACK_CSV_HEADERS,
    QUALITY_EVENT_CSV_HEADERS,
    REVIEW_CSV_HEADERS,
    TICKET_CSV_HEADERS,
)

logger = get_logger("exam_tutor.admin")

router = APIRouter(prefix="/admin", tags=["admin"])

# ---------------------------------------------------------------------------
# Admin JWT
# ---------------------------------------------------------------------------
ADMIN_TOKEN_TYPE = "admin_access"
ADMIN_SCOPE = "admin"
ADMIN_TOKEN_TTL_SECONDS = 8 * 3600

admin_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="AdminBearer",
    bearerFormat="JWT",
    description="JWT администратора: `Authorization: Bearer <admin access_token>` (TTL 8 ч).",
)


class AdminTokenError(TokenError):
    """Admin-токен отсутствует/просрочен/имеет неверный тип."""


@dataclass(frozen=True, slots=True)
class AdminClaims:
    admin_id: uuid.UUID
    jti: str
    type: str
    scope: str
    exp: datetime
    iat: datetime
    role: str | None = None


def create_admin_token(
    admin: AdminUser,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
    ttl_seconds: int = ADMIN_TOKEN_TTL_SECONDS,
) -> tuple[str, datetime]:
    """Выпустить admin_access JWT (claims: admin_id, scope=admin, type=admin_access)."""
    settings = settings or get_settings()
    issued_at = now or utcnow()
    expires_at = issued_at + timedelta(seconds=int(ttl_seconds))
    payload: dict[str, Any] = {
        "sub": str(admin.id),
        "admin_id": str(admin.id),
        "type": ADMIN_TOKEN_TYPE,
        "scope": ADMIN_SCOPE,
        "role": admin.role,
        "jti": new_jti(),
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    token = jwt.encode(payload, settings.signing_key, algorithm=settings.jwt_algorithm)
    return token, expires_at


def decode_admin_token(token: str, *, settings: Settings | None = None) -> AdminClaims:
    """Проверить admin JWT. Бросает AdminTokenError (обычные user-токены отклоняются)."""
    settings = settings or get_settings()
    if not token or not isinstance(token, str):
        raise AdminTokenError("empty admin token")
    try:
        payload = jwt.decode(
            token,
            settings.signing_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["exp", "iat", "sub", "type", "jti", "admin_id", "scope"]},
        )
    except jwt.PyJWTError as exc:
        raise AdminTokenError("invalid admin token") from exc
    if str(payload.get("type") or "") != ADMIN_TOKEN_TYPE:
        raise AdminTokenError("wrong token type for admin")
    if str(payload.get("scope") or "") != ADMIN_SCOPE:
        raise AdminTokenError("missing admin scope")
    try:
        admin_id = uuid.UUID(str(payload.get("admin_id") or ""))
        exp = datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc)
        iat = datetime.fromtimestamp(int(payload["iat"]), tz=timezone.utc)
    except (ValueError, KeyError, TypeError) as exc:
        raise AdminTokenError("malformed admin claims") from exc
    jti = str(payload.get("jti") or "")
    if not jti:
        raise AdminTokenError("missing jti")
    return AdminClaims(
        admin_id=admin_id,
        jti=jti,
        type=ADMIN_TOKEN_TYPE,
        scope=ADMIN_SCOPE,
        exp=exp,
        iat=iat,
        role=payload.get("role"),
    )


async def resolve_admin_from_token(db: AsyncSession, token: str) -> AdminUser | None:
    """Вернуть активного админа по валидному admin-токену, иначе None (без исключений)."""
    try:
        claims = decode_admin_token(token)
    except TokenError:
        return None
    admin = await db.scalar(select(AdminUser).where(AdminUser.id == claims.admin_id))
    if admin is None or not admin.is_active:
        return None
    return admin


def _admin_unauthorized(message: str = "Требуется авторизация администратора.") -> AppError:
    return AppError(
        "admin_unauthorized",
        message,
        401,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_admin(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(admin_bearer)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminUser:
    """Admin-зависимость: только admin_access JWT активного администратора."""
    if credentials is None or not credentials.credentials:
        raise _admin_unauthorized(
            "Требуется авторизация администратора. Передайте admin-токен в заголовке Authorization."
        )
    admin = await resolve_admin_from_token(db, credentials.credentials)
    if admin is None:
        raise _admin_unauthorized("Токен администратора недействителен или истёк.")
    request.state.admin_id = str(admin.id)
    return admin


DbSession = Annotated[AsyncSession, Depends(get_db)]
CurrentAdmin = Annotated[AdminUser, Depends(get_current_admin)]


# ---------------------------------------------------------------------------
# RBAC: роли администраторов (admin_users.role)
# ---------------------------------------------------------------------------
# superadmin      — все разделы и мутации;
# support         — обращения, отзывы, фидбек, жалобы на AI, quality events;
# analyst         — только чтение: аналитика/экспорт, подписки, аудит;
# content_manager — материалы (задания/правила/навыки) и ручная верификация.
ROLE_DESCRIPTIONS: dict[str, str] = {
    "superadmin": "все разделы и операции",
    "support": "обращения, отзывы, фидбек, жалобы на AI, quality events",
    "analyst": "чтение аналитики/экспорта, подписок и аудита",
    "content_manager": "материалы и ручная проверка ответов",
}


def _admin_forbidden() -> AppError:
    return AppError(
        "admin_forbidden",
        "Недостаточно прав для этого действия. Обратитесь к суперадминистратору.",
        403,
    )


def require_roles(*roles: str):
    """Фабрика admin-зависимости: superadmin всегда; иначе роль должна быть в ``roles``.

    Отказ → 403 ``admin_forbidden``; попытка фиксируется в ``admin_audit_logs``
    (action ``admin.access_denied``) и не ломает ответ, даже если аудит недоступен.
    """
    allowed = frozenset(roles)

    async def _dependency(
        admin: Annotated[AdminUser, Depends(get_current_admin)],
        request: Request,
        db: Annotated[AsyncSession, Depends(get_db)],
    ) -> AdminUser:
        if admin.role == "superadmin" or admin.role in allowed:
            return admin
        try:
            await admin_support.audit(
                db,
                admin,
                "admin.access_denied",
                "admin_endpoint",
                request.url.path[:64],
                {
                    "method": request.method,
                    "path": request.url.path[:300],
                    "role": admin.role,
                    "required_roles": sorted(allowed) or ["superadmin"],
                },
                request=request,
            )
            await db.commit()
        except Exception:  # noqa: BLE001 - аудит отказа не должен менять код ошибки
            try:
                await db.rollback()
            except Exception:  # pragma: no cover
                pass
            logger.warning(
                "admin_denial_audit_failed",
                extra={"event": "admin_denial_audit_failed"},
            )
        raise _admin_forbidden()

    return _dependency


# Алиасы для маршрутов (FastAPI кэширует get_current_admin/get_db на запрос).
SupportAdmin = Annotated[AdminUser, Depends(require_roles("support"))]
AnalystAdmin = Annotated[AdminUser, Depends(require_roles("analyst"))]
ContentAdmin = Annotated[AdminUser, Depends(require_roles("content_manager"))]
SuperAdmin = Annotated[AdminUser, Depends(require_roles())]


# ---------------------------------------------------------------------------
# Login rate limiting (in-memory; только неудачные попытки)
# ---------------------------------------------------------------------------
_LOGIN_WINDOW_SECONDS = 300
_LOGIN_MAX_FAILURES = 10
_login_failures: dict[str, list[float]] = defaultdict(list)
_login_lock = asyncio.Lock()


def _login_key(request: Request, email: str) -> str:
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) or "unknown"
    forwarded = request.headers.get("x-forwarded-for", "")
    ip = forwarded.split(",")[0].strip() if forwarded else str(host)
    return f"{ip}:{email.strip().lower()}"


def _prune_failures(key: str, now: float) -> list[float]:
    cutoff = now - _LOGIN_WINDOW_SECONDS
    items = [stamp for stamp in _login_failures.get(key, []) if stamp > cutoff]
    if items:
        _login_failures[key] = items
    else:
        _login_failures.pop(key, None)
    return items


async def _check_login_rate(key: str) -> None:
    async with _login_lock:
        now = time.monotonic()
        items = _prune_failures(key, now)
        if len(items) >= _LOGIN_MAX_FAILURES:
            retry_after = max(1, int(_LOGIN_WINDOW_SECONDS - (now - items[0])) + 1)
            raise AppError(
                "rate_limited",
                "Слишком много неудачных попыток входа. Попробуйте позже.",
                429,
                headers={"Retry-After": str(retry_after)},
            )


async def _record_login_failure(key: str) -> None:
    async with _login_lock:
        now = time.monotonic()
        items = _prune_failures(key, now)
        items.append(now)
        _login_failures[key] = items


async def _clear_login_failures(key: str) -> None:
    async with _login_lock:
        _login_failures.pop(key, None)


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
@router.post(
    "/auth/login",
    response_model=AdminLoginResponse,
    summary="Вход администратора",
)
async def admin_login(payload: AdminLoginRequest, request: Request, db: DbSession) -> AdminLoginResponse:
    email = payload.email.strip().lower()
    key = _login_key(request, email)
    await _check_login_rate(key)

    admin = await db.scalar(select(AdminUser).where(AdminUser.email == email))
    if admin is None:
        dummy_verify()
        await _record_login_failure(key)
        raise AppError("invalid_credentials", "Неверный email или пароль.", 401)
    if not admin.is_active or not verify_password(payload.password, admin.password_hash):
        await _record_login_failure(key)
        raise AppError("invalid_credentials", "Неверный email или пароль.", 401)

    await _clear_login_failures(key)
    now = utcnow()
    admin.last_login_at = now
    token, _expires = create_admin_token(admin, now=now)
    admin_out = AdminOut.model_validate(admin)
    await admin_support.audit(
        db, admin, "admin.login", "admin_user", admin.id, {"email": admin.email}, request=request
    )
    await db.commit()
    logger.info("admin_logged_in", extra={"event": "admin_logged_in", "admin_id": str(admin.id)})
    return AdminLoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=ADMIN_TOKEN_TTL_SECONDS,
        admin=admin_out,
    )


@router.get("/me", response_model=AdminOut, summary="Текущий администратор")
async def admin_me(admin: CurrentAdmin) -> AdminOut:
    return AdminOut.model_validate(admin)


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------
@router.get("/tickets/export", summary="Экспорт обращений (CSV)")
async def export_tickets(
    admin: SupportAdmin,
    db: DbSession,
    status: TicketStatus | None = Query(default=None),
    category: TicketCategory | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
) -> Any:
    rows = await admin_support.admin_tickets_csv_rows(
        db, status=status, category=category, q=q
    )
    return csv_response(
        f"tickets_{utcnow():%Y%m%d}.csv", TICKET_CSV_HEADERS, rows
    )


@router.get("/tickets", summary="Список обращений (фильтры/поиск)")
async def list_tickets(
    admin: SupportAdmin,
    db: DbSession,
    status: TicketStatus | None = Query(default=None),
    category: TicketCategory | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200, description="Поиск: номер, тема, email, текст"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_support.admin_list_tickets(
        db, status=status, category=category, q=q, limit=limit, offset=offset
    )


@router.get("/tickets/{ticket_id}", summary="Обращение: переписка, вложения, AI-контекст")
async def get_ticket(ticket_id: uuid.UUID, admin: SupportAdmin, db: DbSession) -> dict[str, Any]:
    return await admin_support.admin_ticket_detail(db, ticket_id)


@router.post("/tickets/{ticket_id}/messages", summary="Ответ администратора / внутренняя заметка")
async def reply_ticket(
    ticket_id: uuid.UUID,
    payload: AdminTicketReplyRequest,
    request: Request,
    admin: SupportAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_support.admin_reply_ticket(
        db, admin, ticket_id, payload, request=request
    )


@router.patch("/tickets/{ticket_id}", summary="Изменить статус/приоритет обращения")
async def patch_ticket(
    ticket_id: uuid.UUID,
    payload: AdminTicketPatchRequest,
    request: Request,
    admin: SupportAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_support.admin_update_ticket(
        db, admin, ticket_id, payload, request=request
    )


# ---------------------------------------------------------------------------
# Reviews
# ---------------------------------------------------------------------------
@router.get("/reviews/export", summary="Экспорт отзывов (CSV)")
async def export_reviews(
    admin: SupportAdmin,
    db: DbSession,
    rating: int | None = Query(default=None, ge=1, le=5),
    status: ReviewStatus | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
) -> Any:
    rows = await admin_support.admin_reviews_csv_rows(db, rating=rating, status=status, q=q)
    return csv_response(f"reviews_{utcnow():%Y%m%d}.csv", REVIEW_CSV_HEADERS, rows)


@router.get("/reviews", summary="Список отзывов")
async def list_reviews(
    admin: SupportAdmin,
    db: DbSession,
    rating: int | None = Query(default=None, ge=1, le=5),
    status: ReviewStatus | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_support.admin_list_reviews(
        db, rating=rating, status=status, q=q, limit=limit, offset=offset
    )


@router.patch("/reviews/{review_id}", summary="Модерация отзыва (published/hidden)")
async def patch_review(
    review_id: uuid.UUID,
    payload: AdminReviewPatchRequest,
    request: Request,
    admin: SupportAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_support.admin_update_review(
        db, admin, review_id, payload, request=request
    )


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------
@router.get("/feedback/export", summary="Экспорт обратной связи (CSV)")
async def export_feedback(
    admin: SupportAdmin,
    db: DbSession,
    status: FeedbackStatus | None = Query(default=None),
    category: Literal["suggestion", "bug", "content", "other"] | None = Query(default=None),
    rating: int | None = Query(default=None, ge=1, le=5),
    q: str | None = Query(default=None, max_length=200),
) -> Any:
    rows = await admin_support.admin_feedback_csv_rows(
        db, status=status, category=category, rating=rating, q=q
    )
    return csv_response(f"feedback_{utcnow():%Y%m%d}.csv", FEEDBACK_CSV_HEADERS, rows)


@router.get("/feedback", summary="Список обратной связи")
async def list_feedback(
    admin: SupportAdmin,
    db: DbSession,
    status: FeedbackStatus | None = Query(default=None),
    category: Literal["suggestion", "bug", "content", "other"] | None = Query(default=None),
    rating: int | None = Query(default=None, ge=1, le=5),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_support.admin_list_feedback(
        db,
        status=status,
        category=category,
        rating=rating,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.patch("/feedback/{feedback_id}", summary="Обработать сообщение обратной связи")
async def patch_feedback(
    feedback_id: uuid.UUID,
    payload: AdminFeedbackPatchRequest,
    request: Request,
    admin: SupportAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_support.admin_update_feedback(
        db, admin, feedback_id, payload, request=request
    )


# ---------------------------------------------------------------------------
# AI error reports
# ---------------------------------------------------------------------------
@router.get("/ai-reports/export", summary="Экспорт жалоб на ответ AI (CSV)")
async def export_ai_reports(
    admin: SupportAdmin,
    db: DbSession,
    status: AiReportStatus | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
) -> Any:
    rows = await admin_support.admin_ai_reports_csv_rows(db, status=status, q=q)
    return csv_response(f"ai_reports_{utcnow():%Y%m%d}.csv", AI_REPORT_CSV_HEADERS, rows)


@router.get("/ai-reports", summary="Список жалоб на ответ AI")
async def list_ai_reports(
    admin: SupportAdmin,
    db: DbSession,
    status: AiReportStatus | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_support.admin_list_ai_reports(
        db, status=status, q=q, limit=limit, offset=offset
    )


@router.get("/ai-reports/{report_id}", summary="Жалоба на ответ AI: контекст и связи")
async def get_ai_report(
    report_id: uuid.UUID, admin: SupportAdmin, db: DbSession
) -> dict[str, Any]:
    return await admin_support.admin_get_ai_report(db, report_id)


@router.patch("/ai-reports/{report_id}", summary="Обработать жалобу на ответ AI")
async def patch_ai_report(
    report_id: uuid.UUID,
    payload: AdminAiReportPatchRequest,
    request: Request,
    admin: SupportAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_support.admin_update_ai_report(
        db, admin, report_id, payload, request=request
    )


# ---------------------------------------------------------------------------
# Quality events
# ---------------------------------------------------------------------------
@router.get("/quality-events/export", summary="Экспорт событий контроля качества (CSV)")
async def export_quality_events(
    admin: SupportAdmin,
    db: DbSession,
    event_type: QualityEventType | None = Query(default=None),
    severity: QualityEventSeverity | None = Query(default=None),
    status: QualityEventStatus | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
) -> Any:
    rows = await admin_support.admin_quality_events_csv_rows(
        db, event_type=event_type, severity=severity, status=status, q=q
    )
    return csv_response(
        f"quality_events_{utcnow():%Y%m%d}.csv", QUALITY_EVENT_CSV_HEADERS, rows
    )


@router.get("/quality-events", summary="События контроля качества AI")
async def list_quality_events(
    admin: SupportAdmin,
    db: DbSession,
    event_type: QualityEventType | None = Query(default=None),
    severity: QualityEventSeverity | None = Query(default=None),
    status: QualityEventStatus | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_support.admin_list_quality_events(
        db,
        event_type=event_type,
        severity=severity,
        status=status,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.patch("/quality-events/{event_id}", summary="Изменить статус события качества")
async def patch_quality_event(
    event_id: uuid.UUID,
    payload: AdminQualityEventPatchRequest,
    request: Request,
    admin: SupportAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_support.admin_update_quality_event(
        db, admin, event_id, payload, request=request
    )


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------
@router.get("/analytics/overview", summary="Обзор: пользователи, подписки, поддержка")
async def analytics_overview(admin: AnalystAdmin, db: DbSession) -> dict[str, Any]:
    return await admin_billing.admin_analytics_overview(db)


@router.get("/analytics/economics", summary="Экономика AI и подписок")
async def analytics_economics(
    admin: AnalystAdmin,
    db: DbSession,
    days: int = Query(default=30, ge=1, le=365),
) -> dict[str, Any]:
    return await admin_billing.admin_analytics_economics(db, days=days)


@router.get("/analytics/export", summary="Экспорт аналитики/данных (CSV)")
async def analytics_export(
    admin: AnalystAdmin,
    db: DbSession,
    dataset: Literal["economics", "users", "tickets", "payments"] = Query(default="economics"),
    format_: Literal["csv"] = Query(default="csv", alias="format"),
    days: int = Query(default=30, ge=1, le=365),
    status: TicketStatus | None = Query(default=None),
    category: TicketCategory | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
) -> Any:
    return await admin_billing.admin_analytics_export(
        db,
        dataset=dataset,
        days=days,
        status=status,
        category=category,
        q=q,
    )


# ---------------------------------------------------------------------------
# Plans / subscriptions / billing
# ---------------------------------------------------------------------------
@router.get("/plans", summary="Тарифы (включая неактивные)")
async def list_plans(admin: SuperAdmin, db: DbSession) -> dict[str, Any]:
    return await admin_billing.admin_list_plans(db)


@router.patch("/plans/{code}", summary="Изменить тариф (цены/лимиты/признаки)")
async def patch_plan(
    code: str = PathParam(min_length=1, max_length=16),
    *,
    payload: AdminPlanPatchRequest,
    request: Request,
    admin: SuperAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_billing.admin_update_plan(
        db, admin, code, payload, request=request
    )


@router.get("/subscriptions", summary="Подписки пользователей")
async def list_subscriptions(
    admin: AnalystAdmin,
    db: DbSession,
    status: Literal["trialing", "active", "past_due", "canceled", "expired"] | None = Query(
        default=None
    ),
    user_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_billing.admin_list_subscriptions(
        db, status=status, user_id=user_id, limit=limit, offset=offset
    )


@router.post("/subscriptions/{subscription_id}/cancel", summary="Отменить подписку")
async def cancel_subscription(
    subscription_id: uuid.UUID,
    payload: AdminSubscriptionCancelRequest,
    request: Request,
    admin: SuperAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_billing.admin_cancel_subscription(
        db, admin, subscription_id, payload, request=request
    )


@router.post("/subscriptions/{subscription_id}/refund", summary="Вернуть платёж по подписке")
async def refund_subscription(
    subscription_id: uuid.UUID,
    payload: AdminSubscriptionRefundRequest,
    request: Request,
    admin: SuperAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_billing.admin_refund_subscription(
        db, admin, subscription_id, payload, request=request
    )


@router.post("/billing/reconcile", summary="Сверка подписок (продления/истечения)")
async def billing_reconcile(
    request: Request, admin: SuperAdmin, db: DbSession
) -> dict[str, Any]:
    return await admin_billing.admin_reconcile_billing(db, admin, request=request)


# ---------------------------------------------------------------------------
# Materials: tasks / rules / skills
# ---------------------------------------------------------------------------
@router.get("/materials/tasks/export", summary="Экспорт заданий (CSV)")
async def export_materials_tasks(
    admin: ContentAdmin,
    db: DbSession,
    q: str | None = Query(default=None, max_length=200),
    exam_type: Literal["oge", "ege"] | None = Query(default=None),
    is_verified: bool | None = Query(default=None),
) -> Any:
    rows = await admin_materials.admin_tasks_csv_rows(
        db, q=q, exam_type=exam_type, is_verified=is_verified
    )
    return csv_response(f"tasks_{utcnow():%Y%m%d}.csv", TASKS_CSV_HEADERS, rows)


@router.get("/materials/tasks", summary="Задания: поиск и фильтры")
async def list_materials_tasks(
    admin: ContentAdmin,
    db: DbSession,
    q: str | None = Query(default=None, max_length=200),
    exam_type: Literal["oge", "ege"] | None = Query(default=None),
    is_verified: bool | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_materials.admin_list_tasks(
        db, q=q, exam_type=exam_type, is_verified=is_verified, limit=limit, offset=offset
    )


@router.get("/materials/tasks/{task_id}", summary="Задание: полный контент, ответ, правила, навыки")
async def get_material_task(
    task_id: uuid.UUID, admin: ContentAdmin, db: DbSession
) -> dict[str, Any]:
    return await admin_materials.admin_get_task(db, task_id)


@router.patch("/materials/tasks/{task_id}", summary="Изменить условие/решение/эталон/верификацию")
async def patch_material_task(
    task_id: uuid.UUID,
    payload: AdminMaterialTaskPatchRequest,
    request: Request,
    admin: ContentAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_materials.admin_update_task(
        db, admin, task_id, payload, request=request
    )


@router.get("/materials/verification-rules", summary="Правила проверки")
async def list_material_rules(
    admin: ContentAdmin,
    db: DbSession,
    task_id: uuid.UUID | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_materials.admin_list_verification_rules(
        db, task_id=task_id, is_active=is_active, q=q, limit=limit, offset=offset
    )


@router.patch("/materials/verification-rules/{rule_id}", summary="Изменить правило проверки")
async def patch_material_rule(
    rule_id: uuid.UUID,
    payload: AdminVerificationRulePatchRequest,
    request: Request,
    admin: ContentAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_materials.admin_update_verification_rule(
        db, admin, rule_id, payload, request=request
    )


@router.get("/materials/skills", summary="Граф навыков (read-only)")
async def list_material_skills(
    admin: ContentAdmin,
    db: DbSession,
    q: str | None = Query(default=None, max_length=200),
    exam_type: Literal["oge", "ege"] | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_materials.admin_list_skills(
        db, q=q, exam_type=exam_type, limit=limit, offset=offset
    )


# ---------------------------------------------------------------------------
# Verification results / manual review
# ---------------------------------------------------------------------------
@router.get("/verification/results", summary="Результаты проверки ответов")
async def list_verification_results(
    admin: ContentAdmin,
    db: DbSession,
    needs_review: bool | None = Query(default=None),
    status: Literal["confirmed", "needs_review", "overridden"] | None = Query(default=None),
    task_id: uuid.UUID | None = Query(default=None),
    user_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_materials.admin_list_verification_results(
        db,
        needs_review=needs_review,
        status=status,
        task_id=task_id,
        user_id=user_id,
        limit=limit,
        offset=offset,
    )


@router.post("/verification/results/{result_id}/review", summary="Ручная проверка экспертом")
async def review_verification_result(
    result_id: uuid.UUID,
    payload: AdminManualReviewRequest,
    request: Request,
    admin: ContentAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await admin_materials.admin_review_verification_result(
        db, admin, result_id, payload, request=request
    )


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------
@router.get("/audit-logs", summary="Журнал действий администраторов")
async def list_audit_logs(
    admin: AnalystAdmin,
    db: DbSession,
    action: str | None = Query(default=None, max_length=80),
    entity_type: str | None = Query(default=None, max_length=64),
    admin_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await admin_support.admin_list_audit_logs(
        db,
        action=action,
        entity_type=entity_type,
        admin_id=admin_id,
        limit=limit,
        offset=offset,
    )


__all__ = [
    "ADMIN_SCOPE",
    "ADMIN_TOKEN_TTL_SECONDS",
    "ADMIN_TOKEN_TYPE",
    "AdminClaims",
    "AnalystAdmin",
    "ContentAdmin",
    "CurrentAdmin",
    "ROLE_DESCRIPTIONS",
    "SuperAdmin",
    "SupportAdmin",
    "admin_bearer",
    "create_admin_token",
    "decode_admin_token",
    "get_current_admin",
    "require_roles",
    "resolve_admin_from_token",
    "router",
]
