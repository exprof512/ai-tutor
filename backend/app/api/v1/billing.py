"""Маршруты биллинга: ``/api/v1/billing/*`` (EXTENSION_SPEC §2.4, §3).

* ``GET /billing/plans`` — публичный/авторизованный (опциональный Bearer);
* остальные — ``CurrentUser``;
* ``POST /billing/webhooks/google-play`` — без пользовательской авторизации,
  только ``?token=<GOOGLE_PLAY_WEBHOOK_SECRET>`` (constant-time compare).

Ошибки — единый конверт ``{"error": {"code", "message", "details"?}}``.
402-квоты возвращают ``details``-объект (см. ``BillingError``).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select

from app.api.v1.deps import CurrentUser, DbSession, bearer_scheme
from app.api.v1.responses import PROTECTED_RESPONSES
from app.core.security import TokenError, decode_access_token
from app.models import User
from app.schemas.billing import (
    CancelRequest,
    CheckoutRequest,
    CheckoutResponse,
    GooglePlayVerifyRequest,
    PaymentOut,
    PlansResponse,
    RestoreRequest,
    SubscriptionActionResponse,
    SubscriptionStatus,
    WebhookResponse,
)
from app.schemas.common import ErrorResponse
from app.services.billing.entitlements import EntitlementService
from app.services.billing.errors import BillingError
from app.services.billing.plans import plans_response
from app.services.billing.service import BillingService

router = APIRouter(prefix="/billing", tags=["billing"])

_BILLING_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **PROTECTED_RESPONSES,
    402: {
        "description": (
            "Лимит исчерпан: code=quota_exceeded | cost_limit_reached | history_expired. "
            "details — объект {metric, limit, period, used, resets_at, upgrade_required, message}."
        ),
    },
    404: {"model": ErrorResponse, "description": "Тариф/подписка/платёж не найден (в т.ч. чужая подписка → 404)."},
    409: {"model": ErrorResponse, "description": "Конфликт состояния (subscription_exists, subscription_not_active и т.п.)."},
    503: {"model": ErrorResponse, "description": "Платёжный провайдер не настроен (billing_not_configured)."},
}


async def get_optional_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: DbSession,
) -> User | None:
    """Опциональная авторизация для публичного ``GET /billing/plans``.

    Нет/невалидный/просроченный токен → аноним (``is_current=false`` у всех
    тарифов). Валидный токен → пользователь, чтобы отметить его effective plan.
    """
    if credentials is None or not credentials.credentials:
        return None
    try:
        claims = decode_access_token(credentials.credentials)
    except (TokenError, ValueError):
        return None
    user = await db.scalar(select(User).where(User.id == claims.user_id))
    if user is None or not user.is_active:
        return None
    return user


@router.get(
    "/plans",
    response_model=PlansResponse,
    summary="Тарифы (цены с учётом региона; is_current — effective plan)",
    responses={422: {"model": ErrorResponse, "description": "Некорректный регион."}},
)
async def get_plans(
    db: DbSession,
    user: Annotated[User | None, Depends(get_optional_user)],
    region: str | None = Query(default=None, max_length=8, description="Код региона, например RU (по умолчанию RU)."),
) -> PlansResponse:
    current_plan_code: str | None = None
    if user is not None:
        effective = await EntitlementService(db).get_effective_plan(user.id)
        current_plan_code = effective.code
    payload = await plans_response(db, region=region, current_plan_code=current_plan_code)
    return PlansResponse.model_validate(payload)


@router.get(
    "/subscription",
    response_model=SubscriptionStatus,
    summary="Текущая подписка, effective plan, права, использование и история",
    responses=_BILLING_ERROR_RESPONSES,
)
async def get_subscription(user: CurrentUser, db: DbSession) -> SubscriptionStatus:
    payload = await BillingService(db).get_subscription_status(user.id)
    return SubscriptionStatus.model_validate(payload)


@router.post(
    "/checkout",
    response_model=CheckoutResponse,
    summary="Оформить подписку (mock — сразу; google_play — product_id для клиента)",
    responses=_BILLING_ERROR_RESPONSES,
)
async def post_checkout(
    payload: CheckoutRequest, user: CurrentUser, db: DbSession
) -> CheckoutResponse:
    result = await BillingService(db).checkout(
        user.id,
        payload.plan_code,
        payload.period,
        payload.region,
        provider=payload.provider,
    )
    return CheckoutResponse.model_validate(result)


@router.post(
    "/subscriptions/{subscription_id}/cancel",
    response_model=SubscriptionActionResponse,
    summary="Отменить подписку (в конце периода или сразу)",
    responses=_BILLING_ERROR_RESPONSES,
)
async def cancel_subscription(
    subscription_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    payload: CancelRequest | None = None,
) -> SubscriptionActionResponse:
    immediate = bool(payload.immediate) if payload is not None else False
    reason = payload.reason if payload is not None else None
    result = await BillingService(db).cancel(
        user.id, subscription_id, immediate=immediate, reason=reason
    )
    return SubscriptionActionResponse.model_validate(result)


@router.post(
    "/subscriptions/{subscription_id}/resume",
    response_model=SubscriptionActionResponse,
    summary="Возобновить автопродление (если отмена запланирована)",
    responses=_BILLING_ERROR_RESPONSES,
)
async def resume_subscription(
    subscription_id: uuid.UUID, user: CurrentUser, db: DbSession
) -> SubscriptionActionResponse:
    result = await BillingService(db).resume(user.id, subscription_id)
    return SubscriptionActionResponse.model_validate(result)


@router.post(
    "/restore",
    response_model=SubscriptionStatus,
    summary="Восстановить покупки (mock — текущий статус; google_play — проверить токены)",
    responses=_BILLING_ERROR_RESPONSES,
)
async def restore_purchases(
    user: CurrentUser,
    db: DbSession,
    payload: RestoreRequest | None = None,
) -> SubscriptionStatus:
    provider = payload.provider if payload is not None else None
    purchases = (
        [item.model_dump() for item in payload.purchases]
        if payload is not None and payload.purchases
        else None
    )
    result = await BillingService(db).restore(user.id, provider, purchases)
    return SubscriptionStatus.model_validate(result)


@router.get(
    "/payments",
    response_model=list[PaymentOut],
    summary="История платежей пользователя (новые первыми)",
    responses=_BILLING_ERROR_RESPONSES,
)
async def list_my_payments(
    user: CurrentUser,
    db: DbSession,
    limit: int | None = Query(default=None, ge=1, le=200, description="Необязательный лимит (1..200)."),
) -> list[PaymentOut]:
    rows = await BillingService(db).list_payments(user.id, limit=limit)
    return [PaymentOut.model_validate(row) for row in rows]


@router.post(
    "/google-play/verify",
    response_model=SubscriptionStatus,
    summary="Серверно проверить purchase token Google Play и активировать подписку",
    responses=_BILLING_ERROR_RESPONSES,
)
async def verify_google_play(
    payload: GooglePlayVerifyRequest, user: CurrentUser, db: DbSession
) -> SubscriptionStatus:
    result = await BillingService(db).verify_google_play_purchase(
        user.id, payload.product_id, payload.purchase_token
    )
    return SubscriptionStatus.model_validate(result)


@router.post(
    "/webhooks/google-play",
    response_model=WebhookResponse,
    summary="RTDN webhook Google Play (без user-auth; ?token=<shared secret>)",
    responses={
        400: {"model": ErrorResponse, "description": "Некорректный payload вебхука."},
        401: {"model": ErrorResponse, "description": "Неверный token вебхука."},
        503: {"model": ErrorResponse, "description": "Вебхук не настроен (GOOGLE_PLAY_WEBHOOK_SECRET)."},
    },
)
async def google_play_webhook(
    request: Request,
    db: DbSession,
    token: str | None = Query(default=None, description="Общий секрет GOOGLE_PLAY_WEBHOOK_SECRET."),
) -> WebhookResponse:
    try:
        payload = await request.json()
    except Exception as exc:  # noqa: BLE001 - любой невалидный JSON → 400
        raise BillingError(
            "invalid_webhook_payload", "Ожидается JSON-тело вебхука Google Play.", 400
        ) from exc
    result = await BillingService(db).handle_google_play_webhook(payload, token)
    return WebhookResponse.model_validate(result)


__all__ = ["get_optional_user", "router"]
