"""Mock-провайдер для локального/demo-режима.

Полностью рабочий локальный flow: оплата «песочная», данные карт не собираются
и не хранятся. Суммы берёт из конфигурации тарифа ``BillingService``; сам
провайдер денег не считает. Продление и истечение подписок выполняет
``BillingService.reconcile_due_subscriptions`` (Mock-провайдер ничего не
блокирует во внешнем мире).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.services.billing.errors import BillingError
from app.services.billing.providers.base import (
    CheckoutIntent,
    PaymentProvider,
    ProviderResult,
    VerifiedPurchase,
    WebhookEvent,
)


class MockPaymentProvider(PaymentProvider):
    """Локальный sandbox-провайдер (без внешних вызовов)."""

    name = "mock"

    async def create_checkout(
        self,
        *,
        user_id: Any,
        plan: Any,
        period: str,
        region: str | None = None,
    ) -> CheckoutIntent:
        return CheckoutIntent(
            provider=self.name,
            requires_client_confirmation=False,
            message="Mock-платёж: подписка активируется сразу, без оплаты картой.",
            raw={"sandbox": True, "plan_code": getattr(plan, "code", None), "period": period},
        )

    async def verify_purchase(
        self,
        *,
        product_id: str,
        purchase_token: str,
        plan: Any = None,
    ) -> VerifiedPurchase:
        raise BillingError(
            "provider_not_supported",
            "Mock-провайдер не использует проверку покупок: активация происходит при checkout.",
            400,
        )

    async def cancel(
        self,
        *,
        subscription: Any,
        immediate: bool = False,
        product_id: str | None = None,
    ) -> ProviderResult:
        return ProviderResult(
            ok=True,
            message="Mock-подписка отменена локально.",
            raw={"sandbox": True, "immediate": bool(immediate)},
        )

    async def resume(self, *, subscription: Any, plan: Any = None) -> ProviderResult:
        return ProviderResult(ok=True, message="Mock-подписка возобновлена.", raw={"sandbox": True})

    async def restore(
        self,
        *,
        user_id: Any,
        purchases: list[dict[str, str]],
    ) -> list[VerifiedPurchase]:
        # В mock-режиме восстанавливать нечего: текущее состояние читается из БД.
        return []

    async def refund(
        self,
        *,
        payment: Any,
        subscription: Any = None,
        amount_cents: int | None = None,
        reason: str | None = None,
    ) -> ProviderResult:
        return ProviderResult(
            ok=True,
            provider_refund_id=f"mock_refund_{uuid.uuid4().hex}",
            message="Возврат средств (mock) выполнен.",
            raw={
                "sandbox": True,
                "amount_cents": int(amount_cents if amount_cents is not None else getattr(payment, "amount_cents", 0)),
            },
        )

    async def parse_webhook(
        self,
        payload: Any,
        headers: dict[str, str] | None = None,
    ) -> WebhookEvent:
        raise BillingError("provider_not_supported", "Mock-провайдер не принимает вебхуки.", 400)

    async def reconcile(
        self,
        *,
        subscription: Any,
        now: datetime | None = None,
    ) -> ProviderResult:
        # Продление/истечение mock-подписок выполняет BillingService локально.
        return ProviderResult(ok=True, message="mock: сверка выполняется локально.", raw={"sandbox": True})


__all__ = ["MockPaymentProvider"]
