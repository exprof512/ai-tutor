"""Платёжные провайдеры биллинга: mock, Google Play, manual."""

from __future__ import annotations

from app.services.billing.errors import BillingError
from app.services.billing.providers.base import (
    CheckoutIntent,
    PaymentProvider,
    ProviderResult,
    VerifiedPurchase,
    WebhookEvent,
)
from app.services.billing.providers.google_play import (
    GooglePlayPaymentProvider,
    get_package_name,
    get_webhook_secret,
    is_google_play_configured,
    parse_rtdn,
    verify_webhook_token,
)
from app.services.billing.providers.mock import MockPaymentProvider

_MOCK_SINGLETON = MockPaymentProvider()
_GOOGLE_SINGLETON: GooglePlayPaymentProvider | None = None


def get_provider(name: str) -> PaymentProvider:
    """Вернуть провайдера по имени (``mock`` | ``google_play``)."""
    global _GOOGLE_SINGLETON
    key = (name or "").strip().lower()
    if key == "mock":
        return _MOCK_SINGLETON
    if key == "google_play":
        if _GOOGLE_SINGLETON is None:
            _GOOGLE_SINGLETON = GooglePlayPaymentProvider()
        return _GOOGLE_SINGLETON
    raise BillingError("provider_not_supported", f"Платёжный провайдер «{name}» не поддерживается.", 422)


def reset_provider_singletons() -> None:
    """Сбросить кэш провайдеров (для тестов)."""
    global _GOOGLE_SINGLETON
    _GOOGLE_SINGLETON = None


__all__ = [
    "CheckoutIntent",
    "GooglePlayPaymentProvider",
    "MockPaymentProvider",
    "PaymentProvider",
    "ProviderResult",
    "VerifiedPurchase",
    "WebhookEvent",
    "get_package_name",
    "get_provider",
    "get_webhook_secret",
    "is_google_play_configured",
    "parse_rtdn",
    "reset_provider_singletons",
    "verify_webhook_token",
]
