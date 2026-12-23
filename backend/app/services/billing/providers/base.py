"""Абстракция платёжного провайдера (``PaymentProvider``) и её DTO.

Провайдеры не знают о БД и не принимают решений о правах доступа: они лишь
выполняют внешние операции (создание намерения оплаты, серверная проверка
покупки, отмена/возврат) и возвращают нормализованные dataclass-результаты.
Жизненный цикл подписки ведёт ``BillingService``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

# Нормализованные статусы проверенной покупки.
PURCHASE_STATUSES = {"active", "trialing", "past_due", "canceled", "expired", "pending"}


@dataclass
class CheckoutIntent:
    """Результат ``create_checkout``: либо локальная активация, либо Play-покупка."""

    provider: str
    requires_client_confirmation: bool = False
    product_id: str | None = None
    provider_subscription_id: str | None = None
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerifiedPurchase:
    """Нормализованное состояние покупки после серверной проверки у провайдера."""

    provider: str
    product_id: str
    purchase_token: str
    status: str = "active"
    order_id: str | None = None
    start_at: datetime | None = None
    expiry_at: datetime | None = None
    auto_renew: bool = True
    cancel_at_period_end: bool = False
    acknowledged: bool = False
    amount_cents: int | None = None
    currency: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderResult:
    """Результат операции провайдера (cancel/resume/refund/reconcile/restore)."""

    ok: bool = True
    code: str | None = None
    message: str = ""
    provider_refund_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class WebhookEvent:
    """Разобранное webhook-событие провайдера (ещё не применённое к БД)."""

    provider: str
    event_type: str
    provider_event_id: str
    purchase_token: str | None = None
    product_id: str | None = None
    notification_type: int | None = None
    event_time: datetime | None = None
    order_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class PaymentProvider(ABC):
    """Контракт платёжного провайдера.

    * ``create_checkout`` — намерение оплаты (для Google Play — product_id,
      активация только после ``verify_purchase``).
    * ``verify_purchase`` — серверная проверка покупки; обязана вернуть
      ``VerifiedPurchase`` только при подтверждённом статусе.
    * ``cancel`` / ``resume`` — управление продлением на стороне провайдера.
    * ``restore`` — восстановление покупок (для Google Play — проверка токенов).
    * ``refund`` — возврат/отзыв на стороне провайдера.
    * ``parse_webhook`` — разбор входящего события (без проверки секрета —
      её выполняет ``BillingService`` до вызова).
    * ``reconcile`` — сверка состояния подписки у провайдера.
    """

    name: ClassVar[str] = "base"

    @abstractmethod
    async def create_checkout(
        self,
        *,
        user_id: Any,
        plan: Any,
        period: str,
        region: str | None = None,
    ) -> CheckoutIntent:  # pragma: no cover - интерфейс
        raise NotImplementedError

    @abstractmethod
    async def verify_purchase(
        self,
        *,
        product_id: str,
        purchase_token: str,
        plan: Any = None,
    ) -> VerifiedPurchase:  # pragma: no cover - интерфейс
        raise NotImplementedError

    @abstractmethod
    async def cancel(
        self,
        *,
        subscription: Any,
        immediate: bool = False,
        product_id: str | None = None,
    ) -> ProviderResult:  # pragma: no cover - интерфейс
        raise NotImplementedError

    @abstractmethod
    async def resume(self, *, subscription: Any, plan: Any = None) -> ProviderResult:  # pragma: no cover
        raise NotImplementedError

    @abstractmethod
    async def restore(
        self,
        *,
        user_id: Any,
        purchases: list[dict[str, str]],
    ) -> list[VerifiedPurchase]:  # pragma: no cover - интерфейс
        raise NotImplementedError

    @abstractmethod
    async def refund(
        self,
        *,
        payment: Any,
        subscription: Any = None,
        amount_cents: int | None = None,
        reason: str | None = None,
    ) -> ProviderResult:  # pragma: no cover - интерфейс
        raise NotImplementedError

    @abstractmethod
    async def parse_webhook(
        self,
        payload: Any,
        headers: dict[str, str] | None = None,
    ) -> WebhookEvent:  # pragma: no cover - интерфейс
        raise NotImplementedError

    @abstractmethod
    async def reconcile(
        self,
        *,
        subscription: Any,
        now: datetime | None = None,
    ) -> ProviderResult:  # pragma: no cover - интерфейс
        raise NotImplementedError


__all__ = [
    "CheckoutIntent",
    "PURCHASE_STATUSES",
    "PaymentProvider",
    "ProviderResult",
    "VerifiedPurchase",
    "WebhookEvent",
]
