"""Жизненный цикл подписок, платежей и возвратов (``BillingService``).

Реализует:
* ``checkout`` (mock: trial/paid-активация; google_play: product_id для клиента);
* ``cancel`` / ``resume`` / ``restore``;
* ``verify_google_play_purchase`` и ``handle_google_play_webhook`` (идемпотентно);
* ``reconcile_due_subscriptions`` (истечение; mock-автопродление);
* ``refund_payment`` (полный возврат, админ);
* чтение: ``get_subscription_status``, ``list_payments``, ``list_subscriptions``.

Транзакции: мутирующие методы сами делают ``commit`` (роуты и админка вызывают
сервис как атомарную операцию). ``consume``-квоты живут отдельно в
``entitlements`` и не коммитят.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta
from typing import Any, Mapping

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import validation_error
from app.db.base import utcnow
from app.models import BillingEvent, Payment, Subscription, SubscriptionPlan, UserEntitlement
from app.services.billing.entitlements import (
    ACTIVE_SUBSCRIPTION_STATUSES,
    EffectivePlan,
    EntitlementService,
    sync_entitlement_snapshots,
)
from app.core.config import get_settings
from app.services.billing.errors import (
    BillingError,
    billing_not_configured,
    payment_not_found,
    plan_not_found,
    plan_not_purchasable,
    subscription_exists,
    subscription_not_found,
)
from app.services.billing.plans import (
    POPULAR_PLAN_CODES,
    get_plan,
    get_plan_map,
    list_plans,
    normalize_region,
    resolve_price,
)
from app.services.billing.providers import get_provider, verify_webhook_token
from app.services.billing.providers.base import (
    CheckoutIntent,
    PaymentProvider,
    ProviderResult,
    VerifiedPurchase,
    WebhookEvent,
)
from app.services.billing.timeutils import add_period, ensure_utc, iso_utc

BLOCKING_SUBSCRIPTION_STATUSES: tuple[str, ...] = ("active", "trialing", "past_due")
SUPPORTED_CHECKOUT_PROVIDERS: tuple[str, ...] = ("mock", "google_play")
SUPPORTED_RESTORE_PROVIDERS: tuple[str, ...] = ("mock", "google_play")
_GOOGLE_WEBHOOK_FALLBACK_CODES = frozenset(
    {
        "billing_not_configured",
        "provider_not_supported",
        "google_play_unavailable",
        "purchase_verification_failed",
        "purchase_not_found",
    }
)


# ---------------------------------------------------------------------------
# Сериализация (plain dict → Pydantic-схемы)
# ---------------------------------------------------------------------------
def subscription_to_dict(sub: Any, plan: Any = None) -> dict[str, Any]:
    """SubscriptionOut: ISO 8601 UTC строки; без purchase token и прочих секретов."""
    plan_obj = plan if plan is not None else getattr(sub, "plan", None)
    return {
        "id": str(sub.id),
        "plan_code": getattr(plan_obj, "code", None),
        "plan_name": getattr(plan_obj, "name", None),
        "status": sub.status,
        "billing_period": sub.billing_period,
        "provider": sub.provider,
        "current_period_start": iso_utc(sub.current_period_start),
        "current_period_end": iso_utc(sub.current_period_end),
        "trial_end": iso_utc(sub.trial_end),
        "cancel_at_period_end": bool(sub.cancel_at_period_end),
        "canceled_at": iso_utc(sub.canceled_at),
        "ended_at": iso_utc(sub.ended_at),
        "auto_renew": bool(sub.auto_renew),
        "last_payment_status": sub.last_payment_status,
        "created_at": iso_utc(sub.created_at),
        "updated_at": iso_utc(sub.updated_at),
    }


def payment_to_dict(payment: Any) -> dict[str, Any]:
    """PaymentOut: ISO 8601 UTC строки; без данных карт (их и нет); receipt — безопасные поля."""
    return {
        "id": str(payment.id),
        "subscription_id": str(payment.subscription_id) if payment.subscription_id else None,
        "provider": payment.provider,
        "provider_payment_id": payment.provider_payment_id,
        "amount_cents": int(payment.amount_cents or 0),
        "currency": payment.currency,
        "status": payment.status,
        "period_start": iso_utc(payment.period_start),
        "period_end": iso_utc(payment.period_end),
        "failure_reason": payment.failure_reason,
        "receipt": payment.receipt,
        "created_at": iso_utc(payment.created_at),
    }


def _fmt_day(value: datetime | None) -> str:
    if value is None:
        return "—"
    return ensure_utc(value).strftime("%d.%m.%Y")


def _now(now: datetime | None) -> datetime:
    return ensure_utc(now) if now is not None else utcnow()


def _as_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _token_key(token: str) -> str:
    """Purchase token в пределах колонки provider_subscription_id (200)."""
    return token[:200]


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Сервис
# ---------------------------------------------------------------------------
class BillingService:
    """Биллинг-операции поверх AsyncSession."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        providers: Mapping[str, PaymentProvider] | None = None,
        provider_name: str | None = None,
    ) -> None:
        self.db = db
        self._providers: dict[str, PaymentProvider] = dict(providers or {})
        self._default_provider = (
            provider_name or os.getenv("BILLING_PROVIDER") or "mock"
        ).strip().lower()

    # --- провайдеры -------------------------------------------------------
    @property
    def default_provider_name(self) -> str:
        return self._default_provider

    def _provider(self, name: str | None = None) -> PaymentProvider:
        key = (name or self._default_provider or "mock").strip().lower()
        if key in self._providers:
            return self._providers[key]
        return get_provider(key)

    # --- события ----------------------------------------------------------
    async def _add_event(
        self,
        *,
        event_type: str,
        user_id: uuid.UUID | None = None,
        subscription_id: uuid.UUID | None = None,
        provider: str | None = None,
        provider_event_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> tuple[BillingEvent | None, bool]:
        """Записать billing_event. Возвращает ``(event, created)``.

        Если ``provider_event_id`` уже есть у провайдера — событие не дублируется.
        """
        if provider and provider_event_id:
            existing = await self.db.scalar(
                select(BillingEvent).where(
                    BillingEvent.provider == provider,
                    BillingEvent.provider_event_id == provider_event_id,
                )
            )
            if existing is not None:
                return existing, False
        event = BillingEvent(
            user_id=user_id,
            subscription_id=subscription_id,
            provider=provider,
            event_type=event_type[:48],
            provider_event_id=(provider_event_id[:200] if provider_event_id else None),
            payload=payload or None,
        )
        try:
            async with self.db.begin_nested():
                self.db.add(event)
                await self.db.flush()
        except IntegrityError:
            if provider and provider_event_id:
                existing = await self.db.scalar(
                    select(BillingEvent).where(
                        BillingEvent.provider == provider,
                        BillingEvent.provider_event_id == provider_event_id,
                    )
                )
                return existing, False
            raise
        return event, True

    async def _has_event(self, provider: str, provider_event_id: str) -> bool:
        existing = await self.db.scalar(
            select(BillingEvent.id).where(
                BillingEvent.provider == provider,
                BillingEvent.provider_event_id == provider_event_id,
            )
        )
        return existing is not None

    # --- подписки: выборки -------------------------------------------------
    async def _blocking_subscription(
        self, user_id: uuid.UUID, moment: datetime, *, exclude_ids: list[uuid.UUID] | None = None
    ) -> Subscription | None:
        stmt = select(Subscription).where(
            Subscription.user_id == user_id,
            Subscription.status.in_(BLOCKING_SUBSCRIPTION_STATUSES),
            Subscription.current_period_end > moment,
        )
        if exclude_ids:
            stmt = stmt.where(Subscription.id.notin_(exclude_ids))
        stmt = stmt.order_by(Subscription.current_period_end.desc())
        return await self.db.scalar(stmt.limit(1))

    async def _all_subs(self, user_id: uuid.UUID) -> list[Subscription]:
        stmt = (
            select(Subscription)
            .where(Subscription.user_id == user_id)
            .order_by(Subscription.created_at.desc(), Subscription.id.desc())
        )
        return list((await self.db.scalars(stmt)).all())

    async def _prior_subscription_for_plan(
        self, user_id: uuid.UUID, plan_id: uuid.UUID
    ) -> Subscription | None:
        return await self.db.scalar(
            select(Subscription)
            .where(Subscription.user_id == user_id, Subscription.plan_id == plan_id)
            .limit(1)
        )

    # --- статус ------------------------------------------------------------
    async def get_subscription_status(
        self, user_id: uuid.UUID, *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Ответ ``GET /billing/subscription`` (SubscriptionStatus)."""
        moment = _now(now)
        ent = EntitlementService(self.db)
        eff = await ent.get_effective_plan(user_id, now=moment)
        usage = await ent.get_usage(user_id, now=moment)
        own_subs = await self._all_subs(user_id)
        history = [subscription_to_dict(sub) for sub in own_subs]
        return {
            "effective_plan": {
                "code": eff.code,
                "name": eff.name,
                "description": eff.description,
                "source": eff.source,
            },
            "source": eff.source,
            "subscription": (
                subscription_to_dict(eff.subscription) if eff.subscription is not None else None
            ),
            "entitlements": {"features": eff.features, "limits": eff.limits},
            "usage": usage,
            "history": history,
        }

    async def _effective_summary(self, user_id: uuid.UUID, moment: datetime) -> dict[str, Any]:
        eff = await EntitlementService(self.db).get_effective_plan(user_id, now=moment)
        return {"code": eff.code, "name": eff.name, "source": eff.source}

    # --- цена --------------------------------------------------------------
    @staticmethod
    def _resolve_amount(
        plan: SubscriptionPlan,
        period: str,
        region: str | None,
        *,
        strict: bool = False,
    ) -> tuple[int, str]:
        """Сумма к оплате в минимальных единицах.

        Приоритет: region_prices → price_* → 0 (placeholder sandbox). Если цена
        не задана и тариф НЕ placeholder, а ``strict`` — 422 ``pricing_not_configured``.
        """
        amount, currency = resolve_price(plan, period, region)
        if amount is None:
            if getattr(plan, "is_placeholder_pricing", False) or not strict:
                return 0, currency or str(getattr(plan, "currency", "RUB") or "RUB")
            raise BillingError(
                "pricing_not_configured",
                "Цена тарифа ещё не настроена. Обратитесь в поддержку.",
                422,
            )
        return int(amount), currency or str(getattr(plan, "currency", "RUB") or "RUB")

    @staticmethod
    def _validate_period(period: Any) -> str:
        value = str(period or "").strip().lower()
        if value not in {"monthly", "yearly"}:
            raise validation_error(
                "Некорректный период подписки.",
                details=[{"field": "period", "message": "Допустимо: monthly или yearly."}],
            )
        return value

    # ------------------------------------------------------------------
    # Checkout
    # ------------------------------------------------------------------
    async def checkout(
        self,
        user_id: uuid.UUID,
        plan_code: str,
        period: str = "monthly",
        region: str | None = None,
        *,
        provider: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Оформить подписку.

        * mock: trial (если положен) либо сразу active + succeeded payment;
        * google_play: возвращает product_id/requires_client_confirmation, НЕ активирует.

        Исключения: 404 ``plan_not_found``; 422 ``plan_not_purchasable``/``plan_inactive``/
        ``product_not_configured``; 409 ``subscription_exists``.
        """
        if not get_settings().billing_enabled:
            raise BillingError(
                "billing_disabled",
                "Платежи и подписки отключены: «ЭкзамТьютор» сейчас полностью бесплатный.",
                403,
            )
        moment = _now(now)
        code = str(plan_code or "").strip().lower()
        plan = await get_plan(self.db, code)
        if plan is None:
            raise plan_not_found()
        if code == "free":
            raise plan_not_purchasable("Тариф «Бесплатный» не требует оформления подписки.")
        if not plan.is_active:
            raise BillingError("plan_inactive", "Тариф временно недоступен для оформления.", 422)
        period_value = self._validate_period(period)
        norm_region = normalize_region(region)

        provider_name = str(provider or self._default_provider or "mock").strip().lower()
        if provider_name not in SUPPORTED_CHECKOUT_PROVIDERS:
            raise BillingError(
                "provider_not_supported",
                f"Платёжный провайдер «{provider_name}» не поддерживается для checkout.",
                422,
            )

        if await self._blocking_subscription(user_id, moment) is not None:
            raise subscription_exists()

        prov = self._provider(provider_name)
        intent: CheckoutIntent = await prov.create_checkout(
            user_id=user_id, plan=plan, period=period_value, region=norm_region
        )

        if provider_name == "google_play":
            # Ничего не активируем и не создаём «оплату» до серверной проверки токена.
            return {
                "provider": "google_play",
                "requires_client_confirmation": True,
                "product_id": intent.product_id,
                "plan_code": plan.code,
                "period": period_value,
                "subscription": None,
                "payment": None,
                "trial_applied": False,
                "message": intent.message
                or "Подтвердите покупку в Google Play и отправьте purchase_token на проверку.",
            }

        return await self._start_mock_subscription(
            user_id=user_id,
            plan=plan,
            period=period_value,
            region=norm_region,
            moment=moment,
        )

    async def _start_mock_subscription(
        self,
        *,
        user_id: uuid.UUID,
        plan: SubscriptionPlan,
        period: str,
        region: str,
        moment: datetime,
    ) -> dict[str, Any]:
        """Trial (если положен) или платная mock-подписка + платёж + снимок прав."""
        trial_days = int(plan.trial_days or 0)
        prior = await self._prior_subscription_for_plan(user_id, plan.id)
        trial_applied = trial_days > 0 and prior is None

        if trial_applied:
            trial_end = moment + timedelta(days=trial_days)
            sub = Subscription(
                user_id=user_id,
                plan=plan,
                plan_id=plan.id,
                status="trialing",
                billing_period=period,
                provider="mock",
                current_period_start=moment,
                current_period_end=trial_end,
                trial_end=trial_end,
                cancel_at_period_end=False,
                canceled_at=None,
                ended_at=None,
                auto_renew=True,
                last_payment_status=None,
            )
            self.db.add(sub)
            await self.db.flush()
            await self._add_event(
                event_type="subscription_trial_started",
                user_id=user_id,
                subscription_id=sub.id,
                provider="mock",
                payload={
                    "plan_code": plan.code,
                    "period": period,
                    "trial_days": trial_days,
                    "trial_end": iso_utc(trial_end),
                    "provider": "mock",
                },
            )
            await sync_entitlement_snapshots(self.db, user_id, now=moment)
            await self.db.commit()
            return {
                "provider": "mock",
                "requires_client_confirmation": False,
                "subscription": subscription_to_dict(sub, plan),
                "payment": None,
                "trial_applied": True,
                "message": (
                    f"Пробный период «{plan.name}» активирован на {trial_days} дн. "
                    f"до {_fmt_day(trial_end)}. Оплата не списывается."
                ),
            }

        amount, currency = self._resolve_amount(plan, period, region, strict=True)
        period_end = add_period(moment, period)
        sub = Subscription(
            user_id=user_id,
            plan=plan,
            plan_id=plan.id,
            status="active",
            billing_period=period,
            provider="mock",
            current_period_start=moment,
            current_period_end=period_end,
            trial_end=None,
            cancel_at_period_end=False,
            canceled_at=None,
            ended_at=None,
            auto_renew=True,
            last_payment_status="succeeded",
        )
        self.db.add(sub)
        await self.db.flush()
        payment = Payment(
            user_id=user_id,
            subscription_id=sub.id,
            provider="mock",
            provider_payment_id=f"mock_pay_{uuid.uuid4().hex}",
            amount_cents=amount,
            currency=currency,
            status="succeeded",
            period_start=moment,
            period_end=period_end,
            failure_reason=None,
            receipt={
                "provider": "mock",
                "sandbox": True,
                "plan_code": plan.code,
                "billing_period": period,
                "region": region,
                "pricing_placeholder": bool(plan.is_placeholder_pricing),
                "pricing_configured": bool(resolve_price(plan, period, region)[0] is not None),
                "trial_used": prior is not None,
            },
        )
        self.db.add(payment)
        await self.db.flush()
        await self._add_event(
            event_type="subscription_activated",
            user_id=user_id,
            subscription_id=sub.id,
            provider="mock",
            payload={
                "plan_code": plan.code,
                "period": period,
                "provider": "mock",
                "payment_id": str(payment.id),
                "amount_cents": amount,
                "currency": currency,
                "trial_applied": False,
            },
        )
        await sync_entitlement_snapshots(self.db, user_id, now=moment)
        await self.db.commit()
        return {
            "provider": "mock",
            "requires_client_confirmation": False,
            "subscription": subscription_to_dict(sub, plan),
            "payment": payment_to_dict(payment),
            "trial_applied": False,
            "message": (
                f"Подписка «{plan.name}» активирована до {_fmt_day(period_end)}."
            ),
        }

    # ------------------------------------------------------------------
    # Cancel / resume (user-facing, ownership enforced)
    # ------------------------------------------------------------------
    async def _load_owned(
        self, user_id: uuid.UUID, subscription_id: Any
    ) -> Subscription:
        sid = _as_uuid(subscription_id)
        if sid is None:
            raise subscription_not_found()
        sub = await self.db.get(Subscription, sid)
        # Чужая подписка неотличима от несуществующей → 404.
        if sub is None or sub.user_id != user_id:
            raise subscription_not_found()
        return sub

    async def _do_cancel(
        self,
        sub: Subscription,
        *,
        immediate: bool,
        reason: str | None,
        moment: datetime,
        actor: str | None = None,
    ) -> dict[str, Any]:
        """Отмена (общая для пользователя и админа). Возвращает action-dict."""
        plan = getattr(sub, "plan", None)
        plan_code = getattr(plan, "code", None)
        if sub.status in ("canceled", "expired"):
            eff = await self._effective_summary(sub.user_id, moment)
            return {
                "subscription": subscription_to_dict(sub, plan),
                "effective_plan": eff,
                "message": "Подписка уже неактивна.",
            }

        # Период уже истёк, но reconcile ещё не выполнялся — фиксируем expired.
        if sub.status in ACTIVE_SUBSCRIPTION_STATUSES and ensure_utc(sub.current_period_end) <= moment:
            sub.status = "expired"
            sub.ended_at = sub.ended_at or moment
            sub.cancel_at_period_end = False
            sub.auto_renew = False
            await self._add_event(
                event_type="subscription_expired",
                user_id=sub.user_id,
                subscription_id=sub.id,
                provider=sub.provider,
                payload={"reason": "period_ended", "previous_status": "active", "actor": actor},
            )
            await sync_entitlement_snapshots(self.db, sub.user_id, now=moment)
            await self.db.commit()
            return {
                "subscription": subscription_to_dict(sub, plan),
                "effective_plan": await self._effective_summary(sub.user_id, moment),
                "message": "Срок подписки уже истёк.",
            }

        previous_status = sub.status
        # Внешняя отмена автопродления у провайдера (mock — no-op; google_play — API).
        if sub.provider in ("mock", "google_play"):
            prov = self._provider(sub.provider)
            await prov.cancel(
                subscription=sub,
                immediate=bool(immediate),
                product_id=(
                    getattr(plan, "google_play_product_monthly", None)
                    if sub.billing_period == "monthly"
                    else getattr(plan, "google_play_product_yearly", None)
                ),
            )

        if immediate:
            sub.status = "canceled"
            sub.cancel_at_period_end = False
            sub.canceled_at = sub.canceled_at or moment
            sub.ended_at = moment
            sub.auto_renew = False
            message = "Подписка отменена. Доступ к платным функциям прекращён."
        else:
            sub.cancel_at_period_end = True
            sub.auto_renew = False
            sub.canceled_at = sub.canceled_at or moment
            message = (
                "Автопродление отключено. Подписка останется активной до "
                f"{_fmt_day(sub.current_period_end)}."
            )

        await self._add_event(
            event_type="subscription_canceled",
            user_id=sub.user_id,
            subscription_id=sub.id,
            provider=sub.provider,
            payload={
                "immediate": bool(immediate),
                "reason": reason,
                "previous_status": previous_status,
                "cancel_at_period_end": bool(sub.cancel_at_period_end),
                "actor": actor,
            },
        )
        await sync_entitlement_snapshots(self.db, sub.user_id, now=moment)
        await self.db.commit()
        return {
            "subscription": subscription_to_dict(sub, plan),
            "effective_plan": await self._effective_summary(sub.user_id, moment),
            "message": message,
        }

    async def cancel(
        self,
        user_id: uuid.UUID,
        subscription_id: Any,
        immediate: bool = False,
        reason: str | None = None,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Отменить свою подписку: ``cancel_at_period_end`` или сразу ``canceled``."""
        moment = _now(now)
        sub = await self._load_owned(user_id, subscription_id)
        return await self._do_cancel(
            sub,
            immediate=bool(immediate),
            reason=(reason or None),
            moment=moment,
            actor="user",
        )

    async def resume(
        self,
        user_id: uuid.UUID,
        subscription_id: Any,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Возобновить автопродление (если было ``cancel_at_period_end``)."""
        moment = _now(now)
        sub = await self._load_owned(user_id, subscription_id)
        plan = getattr(sub, "plan", None)
        if sub.status not in ACTIVE_SUBSCRIPTION_STATUSES or ensure_utc(sub.current_period_end) <= moment:
            raise BillingError(
                "subscription_not_active",
                "Подписка уже неактивна — оформите новую подписку.",
                409,
            )
        if not sub.cancel_at_period_end and sub.auto_renew:
            return {
                "subscription": subscription_to_dict(sub, plan),
                "effective_plan": await self._effective_summary(user_id, moment),
                "message": "Подписка уже продлевается автоматически.",
            }
        if sub.provider in ("mock", "google_play"):
            prov = self._provider(sub.provider)
            await prov.resume(subscription=sub, plan=plan)
        sub.cancel_at_period_end = False
        sub.auto_renew = True
        sub.canceled_at = None
        sub.ended_at = None
        await self._add_event(
            event_type="subscription_resumed",
            user_id=user_id,
            subscription_id=sub.id,
            provider=sub.provider,
            payload={"actor": "user", "billing_period": sub.billing_period},
        )
        await sync_entitlement_snapshots(self.db, user_id, now=moment)
        await self.db.commit()
        return {
            "subscription": subscription_to_dict(sub, plan),
            "effective_plan": await self._effective_summary(user_id, moment),
            "message": "Автопродление возобновлено.",
        }

    # ------------------------------------------------------------------
    # Restore
    # ------------------------------------------------------------------
    async def restore(
        self,
        user_id: uuid.UUID,
        provider: str | None = None,
        purchases: list[dict[str, str]] | None = None,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Восстановить покупки и вернуть SubscriptionStatus.

        * ``{}``/без provider — безопасно, возвращает текущий статус;
        * ``mock`` — возвращает текущий статус;
        * ``google_play`` + ``purchases`` — серверно проверяет каждый токен.
        """
        moment = _now(now)
        provider_name = str(provider or "").strip().lower() or None
        if provider_name is not None and provider_name not in SUPPORTED_RESTORE_PROVIDERS:
            raise validation_error(
                "Некорректный провайдер для restore.",
                details=[{"field": "provider", "message": "Допустимо: mock или google_play."}],
            )
        # purchases без явного provider трактуем как Google Play (восстановление покупок).
        if provider_name is None and purchases:
            provider_name = "google_play"
        if provider_name == "google_play" and purchases:
            if not isinstance(purchases, list):
                raise validation_error(
                    "purchases должен быть списком.",
                    details=[{"field": "purchases", "message": "Ожидается список покупок."}],
                )
            for item in purchases:
                if not isinstance(item, dict) or not item.get("product_id") or not item.get("purchase_token"):
                    raise validation_error(
                        "Каждая покупка должна содержать product_id и purchase_token.",
                        details=[
                            {
                                "field": "purchases",
                                "message": "Нужны product_id и purchase_token для каждой покупки.",
                            }
                        ],
                    )
            for item in purchases:
                await self.verify_google_play_purchase(
                    user_id,
                    str(item["product_id"]),
                    str(item["purchase_token"]),
                    now=moment,
                )
        return await self.get_subscription_status(user_id, now=moment)

    # ------------------------------------------------------------------
    # Google Play: verify + webhook
    # ------------------------------------------------------------------
    async def _plan_for_product(self, product_id: str) -> tuple[SubscriptionPlan | None, str]:
        """Найти тариф и период по Google Play product id."""
        plans = await list_plans(self.db, include_inactive=True)
        for plan in plans:
            if product_id and plan.google_play_product_monthly == product_id:
                return plan, "monthly"
            if product_id and plan.google_play_product_yearly == product_id:
                return plan, "yearly"
        return None, "monthly"

    async def _find_sub_by_token(self, token: str | None) -> Subscription | None:
        if not token:
            return None
        key = _token_key(token)
        return await self.db.scalar(
            select(Subscription).where(
                Subscription.provider == "google_play",
                Subscription.provider_subscription_id == key,
            )
        )

    def _google_payment_id(self, token: str, verified: VerifiedPurchase | None = None) -> str:
        if verified is not None and verified.order_id:
            return str(verified.order_id)[:200]
        return f"gp_{hashlib.sha256(token.encode('utf-8')).hexdigest()[:32]}"

    async def _upsert_google_subscription(
        self,
        *,
        user_id: uuid.UUID,
        plan: SubscriptionPlan,
        period: str,
        product_id: str,
        verified: VerifiedPurchase,
        moment: datetime,
    ) -> Subscription:
        """Создать/обновить google_play-подписку по результату серверной проверки."""
        token = verified.purchase_token.strip()
        token_key = _token_key(token)
        existing_by_token = await self._find_sub_by_token(token)
        if existing_by_token is not None and existing_by_token.user_id != user_id:
            raise BillingError(
                "purchase_already_used",
                "Эта покупка Google Play уже привязана к другому аккаунту.",
                409,
            )
        sub = existing_by_token
        blockers = await self._blocking_subscription(
            user_id, moment, exclude_ids=[sub.id] if sub is not None else None
        )
        if blockers is not None:
            raise subscription_exists()

        status_value = verified.status if verified.status in {
            "active",
            "trialing",
            "past_due",
            "canceled",
            "expired",
            "pending",
        } else "pending"
        expiry = verified.expiry_at

        if sub is None:
            start = verified.start_at or moment
            end = expiry or add_period(start, period)
            if end <= moment and status_value in ("active", "trialing"):
                end = add_period(moment, period)
            sub = Subscription(
                user_id=user_id,
                plan=plan,
                plan_id=plan.id,
                status=status_value,
                billing_period=period,
                provider="google_play",
                provider_subscription_id=token_key,
                current_period_start=start,
                current_period_end=end,
                trial_end=(end if status_value == "trialing" else None),
                cancel_at_period_end=bool(verified.cancel_at_period_end),
                canceled_at=(moment if verified.cancel_at_period_end else None),
                ended_at=(moment if status_value in ("expired", "canceled") else None),
                auto_renew=bool(verified.auto_renew),
                last_payment_status=None,
            )
            self.db.add(sub)
            await self.db.flush()
        else:
            prev_end = ensure_utc(sub.current_period_end)
            sub.plan = plan
            sub.plan_id = plan.id
            sub.billing_period = period
            sub.provider_subscription_id = token_key
            if expiry is not None:
                if expiry > prev_end:
                    sub.current_period_start = prev_end
                    sub.current_period_end = expiry
                elif expiry < prev_end or status_value in ("expired", "canceled"):
                    sub.current_period_end = expiry
            sub.status = status_value
            sub.auto_renew = bool(verified.auto_renew)
            sub.cancel_at_period_end = bool(verified.cancel_at_period_end)
            if verified.cancel_at_period_end:
                sub.canceled_at = sub.canceled_at or moment
            else:
                sub.canceled_at = None
            if status_value in ("expired", "canceled"):
                sub.ended_at = sub.ended_at or moment
            else:
                sub.ended_at = None
            if status_value == "trialing":
                sub.trial_end = sub.trial_end or expiry or sub.current_period_end
            await self.db.flush()

        # Платёж: идемпотентно по (provider, order_id).
        payment_id = self._google_payment_id(token, verified)
        payment = await self.db.scalar(
            select(Payment).where(
                Payment.provider == "google_play",
                Payment.provider_payment_id == payment_id,
            )
        )
        if payment is None and status_value in ("active", "trialing"):
            amount, currency = self._resolve_amount(plan, period, None, strict=False)
            if verified.amount_cents is not None:
                amount = int(verified.amount_cents)
            if verified.currency:
                currency = str(verified.currency)[:8]
            payment = Payment(
                user_id=user_id,
                subscription_id=sub.id,
                provider="google_play",
                provider_payment_id=payment_id,
                amount_cents=amount,
                currency=currency,
                status="succeeded",
                period_start=sub.current_period_start,
                period_end=sub.current_period_end,
                failure_reason=None,
                receipt={
                    "provider": "google_play",
                    "plan_code": plan.code,
                    "product_id": product_id or verified.product_id,
                    "order_id": verified.order_id,
                    "pricing_placeholder": bool(plan.is_placeholder_pricing),
                    "purchase_token_hash": _token_hash(token),
                    "acknowledged": bool(verified.acknowledged),
                    "verification": verified.raw,
                },
            )
            self.db.add(payment)
            await self.db.flush()

        if status_value in ("active", "trialing"):
            sub.last_payment_status = "succeeded" if (payment is None or payment.status == "succeeded") else payment.status
        elif status_value == "past_due":
            sub.last_payment_status = "failed"
        elif status_value in ("expired", "canceled"):
            sub.last_payment_status = sub.last_payment_status or "canceled"
        return sub

    async def verify_google_play_purchase(
        self,
        user_id: uuid.UUID,
        product_id: str,
        purchase_token: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Серверно проверить purchase token и активировать/обновить подписку.

        Возвращает SubscriptionStatus. 503 ``billing_not_configured`` — если
        Google Play не настроен; 409 ``subscription_exists``/``purchase_pending``/
        ``purchase_not_active``; 422 ``unknown_product``/``purchase_verification_failed``.
        """
        moment = _now(now)
        product = str(product_id or "").strip()
        token = str(purchase_token or "").strip()
        if not product or not token:
            raise validation_error(
                "Нужны product_id и purchase_token.",
                details=[
                    {"field": "product_id" if not product else "purchase_token", "message": "Обязательное поле."}
                ],
            )
        plan, period = await self._plan_for_product(product)
        if plan is None:
            raise BillingError(
                "unknown_product",
                "Продукт Google Play не соответствует ни одному тарифу.",
                422,
            )
        if plan.code == "free" or not plan.is_active:
            raise plan_not_purchasable("Этот тариф недоступен для покупки в Google Play.")

        provider = self._provider("google_play")
        verified: VerifiedPurchase = await provider.verify_purchase(
            product_id=product, purchase_token=token, plan=plan
        )
        if verified.status == "pending":
            raise BillingError(
                "purchase_pending",
                "Платёж Google Play ещё обрабатывается. Повторите проверку позже.",
                409,
            )
        if verified.status in ("expired", "canceled"):
            existing = await self._find_sub_by_token(token)
            if existing is not None:
                # Синхронизируем локальное состояние с Google (покупка больше не активна).
                existing.status = "expired"
                existing.ended_at = existing.ended_at or moment
                existing.auto_renew = False
                existing.cancel_at_period_end = False
                exp = verified.expiry_at
                if exp is not None and exp < ensure_utc(existing.current_period_end):
                    existing.current_period_end = exp
                await self._add_event(
                    event_type="google_play_purchase_inactive",
                    user_id=existing.user_id,
                    subscription_id=existing.id,
                    provider="google_play",
                    provider_event_id=f"inactive:{self._google_payment_id(token, verified)}",
                    payload={"order_id": verified.order_id, "status": verified.status},
                )
                await sync_entitlement_snapshots(self.db, existing.user_id, now=moment)
                await self.db.commit()
            raise BillingError(
                "purchase_not_active",
                "Покупка Google Play истекла или отменена и не даёт доступа.",
                409,
            )

        sub = await self._upsert_google_subscription(
            user_id=user_id,
            plan=plan,
            period=period,
            product_id=product,
            verified=verified,
            moment=moment,
        )
        order_key = self._google_payment_id(token, verified)
        await self._add_event(
            event_type="google_play_purchase_verified",
            user_id=user_id,
            subscription_id=sub.id,
            provider="google_play",
            provider_event_id=f"verify:{order_key}",
            payload={
                "plan_code": plan.code,
                "period": period,
                "product_id": product,
                "order_id": verified.order_id,
                "status": verified.status,
                "expiry_at": iso_utc(verified.expiry_at),
                "purchase_token_hash": _token_hash(token),
            },
        )
        # Best-effort acknowledge (Play требует подтвердить покупку в течение 3 дней).
        if not verified.acknowledged:
            ack = getattr(provider, "acknowledge", None)
            if callable(ack):
                try:
                    await ack(subscription=sub, product_id=product)
                except BillingError:
                    pass
        await sync_entitlement_snapshots(self.db, user_id, now=moment)
        await self.db.commit()
        return await self.get_subscription_status(user_id, now=moment)

    async def handle_google_play_webhook(
        self,
        payload: Any,
        query_token: str | None,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Обработать RTDN webhook: secret, идемпотентность, синхронизация.

        * секрет не настроен → 503 ``billing_not_configured``;
        * неверный/пустой token → 401 ``invalid_webhook_token``;
        * повторная доставка (тот же provider_event_id) → ``{"ok": true, "idempotent": true}``.
        """
        verify_webhook_token(query_token)
        moment = _now(now)
        provider = self._provider("google_play")
        event: WebhookEvent = await provider.parse_webhook(payload)
        event_type = f"webhook_{event.event_type}"[:48]

        existing = await self.db.scalar(
            select(BillingEvent).where(
                BillingEvent.provider == "google_play",
                BillingEvent.provider_event_id == event.provider_event_id,
            )
        )
        if existing is not None:
            return {
                "ok": True,
                "idempotent": True,
                "event_type": event.event_type,
                "processed": False,
                "message": "Событие уже обработано ранее.",
            }

        sub = await self._find_sub_by_token(event.purchase_token)
        processed = False
        message = ""
        try:
            if event.event_type in ("test",) or not event.purchase_token:
                message = "Служебное/пустое событие: изменений нет."
            elif sub is None:
                message = "Подписка с таким purchase_token не найдена: активация невозможна без user_id."
            elif event.event_type == "voided":
                await self._apply_voided(sub, event, moment)
                processed = True
                message = "Покупка аннулирована: подписка отменена, платёж помечен refunded."
            else:
                processed = await self._apply_webhook_event(sub, event, moment)
                message = (
                    "Состояние подписки синхронизировано."
                    if processed
                    else "Событие не требует изменения состояния."
                )
        except BillingError as exc:
            # Не записываем событие — Google может повторить доставку после устранения причины.
            raise exc

        await self._add_event(
            event_type=event_type,
            user_id=(sub.user_id if sub is not None else None),
            subscription_id=(sub.id if sub is not None else None),
            provider="google_play",
            provider_event_id=event.provider_event_id,
            payload={
                **event.raw,
                "processed": processed,
                "message": message,
                "purchase_token_hash": _token_hash(event.purchase_token or ""),
                "subscription_id": str(sub.id) if sub is not None else None,
            },
        )
        if processed and sub is not None:
            await sync_entitlement_snapshots(self.db, sub.user_id, now=moment)
        await self.db.commit()
        return {
            "ok": True,
            "idempotent": False,
            "event_type": event.event_type,
            "processed": processed,
            "message": message,
        }

    async def _apply_voided(
        self, sub: Subscription, event: WebhookEvent, moment: datetime
    ) -> None:
        sub.status = "canceled"
        sub.ended_at = moment
        sub.auto_renew = False
        sub.cancel_at_period_end = False
        sub.canceled_at = sub.canceled_at or moment
        stmt = select(Payment).where(
            Payment.provider == "google_play", Payment.status == "succeeded"
        )
        if event.order_id:
            stmt = stmt.where(Payment.provider_payment_id == event.order_id)
        else:
            stmt = stmt.where(Payment.subscription_id == sub.id)
        payments = list((await self.db.scalars(stmt)).all())
        for payment in payments:
            payment.status = "refunded"
            receipt = dict(payment.receipt or {})
            receipt["voided"] = {"at": iso_utc(moment), "event_type": event.event_type}
            payment.receipt = receipt
        await self.db.flush()

    async def _apply_webhook_event(
        self, sub: Subscription, event: WebhookEvent, moment: datetime
    ) -> bool:
        """Применить RTDN-событие к существующей подписке.

        Если Google Play настроен — перепроверяем покупку через API (source of
        truth). Если нет — применяем событие по типу (webhook аутентифицирован
        общим секретом): отмена/истечение/возобновление/продление.
        """
        provider = self._provider("google_play")
        token = event.purchase_token or sub.provider_subscription_id or ""
        plan: SubscriptionPlan | None = getattr(sub, "plan", None)

        verified: VerifiedPurchase | None = None
        try:
            verified = await provider.verify_purchase(
                product_id=event.product_id or "", purchase_token=token, plan=plan
            )
        except BillingError as exc:
            if exc.code not in _GOOGLE_WEBHOOK_FALLBACK_CODES:
                raise
            verified = None

        if verified is not None:
            resolved_plan, period = await self._plan_for_product(verified.product_id or event.product_id or "")
            plan = resolved_plan or plan
            if plan is None:
                return False
            if verified.status in ("expired", "canceled"):
                sub.status = "expired" if verified.status == "expired" else "canceled"
                sub.ended_at = sub.ended_at or moment
                sub.auto_renew = False
                sub.cancel_at_period_end = False
                if verified.expiry_at is not None and verified.expiry_at < ensure_utc(sub.current_period_end):
                    sub.current_period_end = verified.expiry_at
                await self.db.flush()
                return True
            await self._upsert_google_subscription(
                user_id=sub.user_id,
                plan=plan,
                period=period or sub.billing_period,
                product_id=verified.product_id or event.product_id or "",
                verified=verified,
                moment=moment,
            )
            return True

        # --- Fallback без Google API (webhook доверенный: secret проверен) ---
        etype = event.event_type
        if etype == "canceled":
            sub.cancel_at_period_end = True
            sub.auto_renew = False
            sub.canceled_at = sub.canceled_at or moment
            if ensure_utc(sub.current_period_end) <= moment:
                sub.status = "expired"
                sub.ended_at = moment
            await self.db.flush()
            return True
        if etype == "expired":
            sub.status = "expired"
            sub.ended_at = sub.ended_at or moment
            sub.auto_renew = False
            sub.cancel_at_period_end = False
            await self.db.flush()
            return True
        if etype == "revoked":
            sub.status = "canceled"
            sub.ended_at = moment
            sub.canceled_at = sub.canceled_at or moment
            sub.auto_renew = False
            sub.cancel_at_period_end = False
            payments = list(
                (
                    await self.db.scalars(
                        select(Payment).where(
                            Payment.subscription_id == sub.id,
                            Payment.provider == "google_play",
                            Payment.status == "succeeded",
                        )
                    )
                ).all()
            )
            for payment in payments:
                payment.status = "refunded"
                receipt = dict(payment.receipt or {})
                receipt["revoked"] = {"at": iso_utc(moment), "event_type": etype}
                payment.receipt = receipt
            await self.db.flush()
            return True
        if etype in ("on_hold", "in_grace_period", "paused"):
            sub.status = "past_due"
            sub.last_payment_status = "failed"
            await self.db.flush()
            return True
        if etype in ("purchased", "renewed", "recovered", "restarted"):
            was_trial = sub.status == "trialing"
            base = max(ensure_utc(sub.current_period_end), moment)
            end = add_period(base, sub.billing_period)
            amount, currency = self._resolve_amount(plan, sub.billing_period, None, strict=False) if plan else (0, sub.plan.currency if getattr(sub, "plan", None) else "RUB")
            sub.current_period_start = base
            sub.current_period_end = end
            sub.status = "active"
            sub.auto_renew = True
            sub.cancel_at_period_end = False
            sub.canceled_at = None
            sub.ended_at = None
            if was_trial:
                sub.trial_end = sub.trial_end or base
            payment_id = f"rtdn_{event.provider_event_id}"[:200]
            existing_payment = await self.db.scalar(
                select(Payment).where(
                    Payment.provider == "google_play", Payment.provider_payment_id == payment_id
                )
            )
            if existing_payment is None:
                self.db.add(
                    Payment(
                        user_id=sub.user_id,
                        subscription_id=sub.id,
                        provider="google_play",
                        provider_payment_id=payment_id,
                        amount_cents=amount,
                        currency=currency,
                        status="succeeded",
                        period_start=base,
                        period_end=end,
                        receipt={
                            "provider": "google_play",
                            "source": "rtdn",
                            "event_type": etype,
                            "event_id": event.provider_event_id,
                            "pricing_placeholder": bool(plan.is_placeholder_pricing) if plan else True,
                        },
                    )
                )
            sub.last_payment_status = "succeeded"
            await self.db.flush()
            return True
        return False

    # ------------------------------------------------------------------
    # Reconcile
    # ------------------------------------------------------------------
    async def reconcile_due_subscriptions(
        self, *, now: datetime | None = None, mock_renew: bool = True
    ) -> dict[str, Any]:
        """Сверить подписки: истёкшие → expired; mock active/trialing → продлить.

        Продлеваются только mock-подписки со ``auto_renew=True`` и
        ``cancel_at_period_end=False`` (новый succeeded-платёж + период).
        Остальные (google_play/manual, cancel_at_period_end, auto_renew=False,
        past_due) по достижении конца периода → expired. Права пересчитываются.
        """
        moment = _now(now)
        due = list(
            (
                await self.db.scalars(
                    select(Subscription).where(
                        Subscription.status.in_(("active", "trialing", "past_due")),
                        Subscription.current_period_end <= moment,
                    )
                )
            ).all()
        )
        renewed: list[dict[str, Any]] = []
        expired: list[dict[str, Any]] = []
        affected_users: list[uuid.UUID] = []

        for sub in due:
            plan = getattr(sub, "plan", None)
            plan_code = getattr(plan, "code", None)
            can_renew = bool(
                mock_renew
                and sub.provider == "mock"
                and sub.status in ("active", "trialing")
                and sub.auto_renew
                and not sub.cancel_at_period_end
                and plan is not None
            )
            if can_renew and plan is not None:
                was_trial = sub.status == "trialing"
                start = max(ensure_utc(sub.current_period_end), moment)
                end = add_period(start, sub.billing_period)
                amount, currency = self._resolve_amount(
                    plan, sub.billing_period, None, strict=False
                )
                sub.current_period_start = start
                sub.current_period_end = end
                sub.status = "active"
                sub.ended_at = None
                sub.canceled_at = None
                sub.cancel_at_period_end = False
                sub.auto_renew = True
                sub.last_payment_status = "succeeded"
                payment = Payment(
                    user_id=sub.user_id,
                    subscription_id=sub.id,
                    provider="mock",
                    provider_payment_id=f"mock_renew_{uuid.uuid4().hex}",
                    amount_cents=amount,
                    currency=currency,
                    status="succeeded",
                    period_start=start,
                    period_end=end,
                    failure_reason=None,
                    receipt={
                        "provider": "mock",
                        "sandbox": True,
                        "renewal": True,
                        "plan_code": plan_code,
                        "from_trial": was_trial,
                        "pricing_placeholder": bool(plan.is_placeholder_pricing),
                    },
                )
                self.db.add(payment)
                await self.db.flush()
                await self._add_event(
                    event_type="subscription_renewed",
                    user_id=sub.user_id,
                    subscription_id=sub.id,
                    provider="mock",
                    payload={
                        "plan_code": plan_code,
                        "payment_id": str(payment.id),
                        "amount_cents": amount,
                        "currency": currency,
                        "period_start": iso_utc(start),
                        "period_end": iso_utc(end),
                        "from_trial": was_trial,
                    },
                )
                renewed.append(
                    {
                        "subscription_id": str(sub.id),
                        "user_id": str(sub.user_id),
                        "plan_code": plan_code,
                        "payment_id": str(payment.id),
                        "amount_cents": amount,
                        "currency": currency,
                        "period_start": iso_utc(start),
                        "period_end": iso_utc(end),
                        "from_trial": was_trial,
                    }
                )
            else:
                previous_status = sub.status
                if sub.cancel_at_period_end:
                    reason = "cancel_at_period_end"
                elif not sub.auto_renew:
                    reason = "auto_renew_disabled"
                elif sub.provider != "mock":
                    reason = "provider_reconcile"
                elif sub.status == "past_due":
                    reason = "past_due"
                else:
                    reason = "period_ended"
                sub.status = "expired"
                sub.ended_at = sub.ended_at or moment
                sub.auto_renew = False
                await self._add_event(
                    event_type="subscription_expired",
                    user_id=sub.user_id,
                    subscription_id=sub.id,
                    provider=sub.provider,
                    payload={
                        "previous_status": previous_status,
                        "plan_code": plan_code,
                        "reason": reason,
                        "auto_renew": False,
                        "cancel_at_period_end": bool(sub.cancel_at_period_end),
                    },
                )
                expired.append(
                    {
                        "subscription_id": str(sub.id),
                        "user_id": str(sub.user_id),
                        "plan_code": plan_code,
                        "previous_status": previous_status,
                        "reason": reason,
                    }
                )
            if sub.user_id not in affected_users:
                affected_users.append(sub.user_id)

        for owner_id in affected_users:
            await sync_entitlement_snapshots(self.db, owner_id, now=moment)
        await self.db.commit()
        return {
            "now": iso_utc(moment),
            "checked": len(due),
            "renewed": len(renewed),
            "expired": len(expired),
            "renewals": renewed,
            "expirations": expired,
            "affected_users": [str(uid) for uid in affected_users],
            "mock_renew": bool(mock_renew),
        }

    # ------------------------------------------------------------------
    # Refund (admin)
    # ------------------------------------------------------------------
    async def refund_payment(
        self,
        payment_id: Any,
        reason: str | None = None,
        amount_cents: int | None = None,
        *,
        admin: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Полный возврат платежа (MVP): refunded + отмена подписки + пересчёт прав.

        * неизвестный платёж → 404 ``payment_not_found``;
        * pending/failed → 409 ``payment_not_refundable``;
        * уже refunded → идемпотентный ответ (``already_refunded=true``);
        * частичный возврат не поддерживается → 422 ``partial_refund_not_supported``.
        """
        moment = _now(now)
        pid = _as_uuid(payment_id)
        if pid is None:
            raise payment_not_found()
        payment = await self.db.get(Payment, pid)
        if payment is None:
            raise payment_not_found()
        plan = None

        if payment.status == "refunded":
            sub = (
                await self.db.get(Subscription, payment.subscription_id)
                if payment.subscription_id
                else None
            )
            return {
                "payment": payment_to_dict(payment),
                "subscription": subscription_to_dict(sub) if sub is not None else None,
                "refunded": True,
                "already_refunded": True,
                "provider_refund_id": None,
                "effective_plan": await self._effective_summary(payment.user_id, moment),
                "message": "Платёж уже возвращён.",
            }
        if payment.status != "succeeded":
            raise BillingError(
                "payment_not_refundable",
                "Возврат возможен только для успешно проведённого платежа.",
                409,
            )
        if amount_cents is not None:
            if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
                raise validation_error(
                    "amount_cents должен быть целым числом.",
                    details=[{"field": "amount_cents", "message": "Ожидается целое число."}],
                )
            if amount_cents != int(payment.amount_cents or 0):
                raise BillingError(
                    "partial_refund_not_supported",
                    "Частичный возврат не поддерживается: укажите полную сумму платежа или не указывайте amount_cents.",
                    422,
                )

        sub = (
            await self.db.get(Subscription, payment.subscription_id)
            if payment.subscription_id
            else None
        )
        provider_name = payment.provider
        provider_refund_id: str | None = None
        provider_message = ""
        if provider_name in ("mock", "google_play"):
            prov = self._provider(provider_name)
            result: ProviderResult = await prov.refund(
                payment=payment,
                subscription=sub,
                amount_cents=amount_cents,
                reason=reason,
            )
            provider_refund_id = result.provider_refund_id
            provider_message = result.message
        elif provider_name == "manual":
            provider_message = "Ручной платёж: возврат отмечен локально."

        # 1) платёж → refunded
        receipt = dict(payment.receipt or {})
        receipt["refund"] = {
            "reason": reason,
            "amount_cents": int(payment.amount_cents or 0),
            "refunded_at": iso_utc(moment),
            "provider_refund_id": provider_refund_id,
            "admin": admin,
        }
        payment.receipt = receipt
        payment.status = "refunded"
        payment.failure_reason = None

        # 2) подписка → canceled (немедленно)
        if sub is not None and sub.status in ("active", "trialing", "past_due"):
            sub.status = "canceled"
            sub.ended_at = moment
            sub.canceled_at = sub.canceled_at or moment
            sub.cancel_at_period_end = False
            sub.auto_renew = False
            sub.last_payment_status = "refunded"

        await self.db.flush()
        await self._add_event(
            event_type="payment_refunded",
            user_id=payment.user_id,
            subscription_id=(sub.id if sub is not None else None),
            provider=provider_name,
            payload={
                "payment_id": str(payment.id),
                "amount_cents": int(payment.amount_cents or 0),
                "currency": payment.currency,
                "reason": reason,
                "provider_refund_id": provider_refund_id,
                "admin": admin,
                "subscription_canceled": bool(sub is not None),
            },
        )
        # 3) пересчёт effective plan + снимки (владелец и его активные дети)
        await sync_entitlement_snapshots(self.db, payment.user_id, now=moment)
        await self.db.commit()
        message = "Возврат средств выполнен, подписка отменена."
        if provider_message:
            message = f"{message} {provider_message}".strip()
        return {
            "payment": payment_to_dict(payment),
            "subscription": subscription_to_dict(sub) if sub is not None else None,
            "refunded": True,
            "already_refunded": False,
            "provider_refund_id": provider_refund_id,
            "effective_plan": await self._effective_summary(payment.user_id, moment),
            "message": message,
        }

    # ------------------------------------------------------------------
    # Чтение: платежи / подписки
    # ------------------------------------------------------------------
    async def list_payments(
        self, user_id: uuid.UUID, *, limit: int | None = None
    ) -> list[dict[str, Any]]:
        stmt = (
            select(Payment)
            .where(Payment.user_id == user_id)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
        )
        if limit is not None:
            stmt = stmt.limit(max(1, min(int(limit), 200)))
        rows = list((await self.db.scalars(stmt)).all())
        return [payment_to_dict(row) for row in rows]

    async def list_subscriptions(self, user_id: uuid.UUID) -> list[dict[str, Any]]:
        return [subscription_to_dict(sub) for sub in await self._all_subs(user_id)]


# ---------------------------------------------------------------------------
# Модульные обёртки
# ---------------------------------------------------------------------------
async def checkout(
    db: AsyncSession,
    user_id: uuid.UUID,
    plan_code: str,
    period: str = "monthly",
    region: str | None = None,
    *,
    provider: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    return await BillingService(db).checkout(
        user_id, plan_code, period, region, provider=provider, now=now
    )


async def get_subscription_status(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> dict[str, Any]:
    return await BillingService(db).get_subscription_status(user_id, now=now)


async def restore(
    db: AsyncSession,
    user_id: uuid.UUID,
    provider: str | None = None,
    purchases: list[dict[str, str]] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    return await BillingService(db).restore(user_id, provider, purchases, now=now)


async def verify_google_play_purchase(
    db: AsyncSession,
    user_id: uuid.UUID,
    product_id: str,
    purchase_token: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    return await BillingService(db).verify_google_play_purchase(
        user_id, product_id, purchase_token, now=now
    )


async def handle_google_play_webhook(
    db: AsyncSession,
    payload: Any,
    query_token: str | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    return await BillingService(db).handle_google_play_webhook(payload, query_token, now=now)


async def reconcile_due_subscriptions(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    mock_renew: bool = True,
) -> dict[str, Any]:
    """Сверить/продлить/истечь подписки (для cron/startup/админки)."""
    if not get_settings().billing_enabled:
        return {"skipped": True, "reason": "billing_disabled"}
    return await BillingService(db).reconcile_due_subscriptions(now=now, mock_renew=mock_renew)


async def admin_cancel_subscription(
    db: AsyncSession,
    subscription_id: Any,
    *,
    immediate: bool = False,
    reason: str | None = None,
    admin: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Отмена подписки администратором (без проверки owner; 404 если нет)."""
    sid = _as_uuid(subscription_id)
    if sid is None:
        raise subscription_not_found()
    sub = await db.get(Subscription, sid)
    if sub is None:
        raise subscription_not_found()
    return await BillingService(db)._do_cancel(
        sub,
        immediate=bool(immediate),
        reason=reason,
        moment=_now(now),
        actor=(admin or "admin"),
    )


async def refund_payment(
    db: AsyncSession,
    payment_id: Any,
    reason: str | None = None,
    amount_cents: int | None = None,
    *,
    admin: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Полный возврат платежа администратором (см. ``BillingService.refund_payment``)."""
    return await BillingService(db).refund_payment(
        payment_id, reason=reason, amount_cents=amount_cents, admin=admin, now=now
    )


def _parse_uuid_filter(value: Any, field: str) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    parsed = _as_uuid(value)
    if parsed is None:
        raise validation_error(
            "Некорректный идентификатор.",
            details=[{"field": field, "message": "Ожидается UUID."}],
        )
    return parsed


async def list_subscriptions_admin(
    db: AsyncSession,
    *,
    status: str | None = None,
    user_id: Any = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Subscription], int]:
    """Список подписок для админки: ``(rows, total)``; фильтры status/user_id."""
    stmt = select(Subscription)
    count_stmt = select(func.count()).select_from(Subscription)
    if status:
        status_value = str(status).strip().lower()
        if status_value not in ("trialing", "active", "past_due", "canceled", "expired"):
            raise validation_error(
                "Некорректный статус подписки.",
                details=[
                    {
                        "field": "status",
                        "message": "Допустимо: trialing, active, past_due, canceled, expired.",
                    }
                ],
            )
        stmt = stmt.where(Subscription.status == status_value)
        count_stmt = count_stmt.where(Subscription.status == status_value)
    uid = _parse_uuid_filter(user_id, "user_id")
    if uid is not None:
        stmt = stmt.where(Subscription.user_id == uid)
        count_stmt = count_stmt.where(Subscription.user_id == uid)
    limit_value = max(1, min(int(limit or 50), 200))
    offset_value = max(0, int(offset or 0))
    stmt = (
        stmt.order_by(Subscription.created_at.desc(), Subscription.id.desc())
        .limit(limit_value)
        .offset(offset_value)
    )
    rows = list((await db.scalars(stmt)).all())
    total = int(await db.scalar(count_stmt) or 0)
    return rows, total


async def list_payment_rows_admin(
    db: AsyncSession, *, user_id: Any = None, limit: int = 100, offset: int = 0
) -> tuple[list[Payment], int]:
    """Список платежей для админки/экспорта: ``(rows, total)``."""
    stmt = select(Payment)
    count_stmt = select(func.count()).select_from(Payment)
    uid = _parse_uuid_filter(user_id, "user_id")
    if uid is not None:
        stmt = stmt.where(Payment.user_id == uid)
        count_stmt = count_stmt.where(Payment.user_id == uid)
    limit_value = max(1, min(int(limit or 100), 1000))
    offset_value = max(0, int(offset or 0))
    stmt = stmt.order_by(Payment.created_at.desc(), Payment.id.desc()).limit(limit_value).offset(offset_value)
    rows = list((await db.scalars(stmt)).all())
    total = int(await db.scalar(count_stmt) or 0)
    return rows, total


__all__ = [
    "BLOCKING_SUBSCRIPTION_STATUSES",
    "BillingService",
    "SUPPORTED_CHECKOUT_PROVIDERS",
    "admin_cancel_subscription",
    "checkout",
    "get_subscription_status",
    "handle_google_play_webhook",
    "list_payment_rows_admin",
    "list_subscriptions_admin",
    "payment_to_dict",
    "reconcile_due_subscriptions",
    "refund_payment",
    "restore",
    "subscription_to_dict",
    "verify_google_play_purchase",
]
