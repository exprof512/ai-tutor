"""Pydantic-схемы биллинга (EXTENSION_SPEC §2.4, §3).

Деньги — в минимальных единицах валюты (центы/копейки), время — ISO 8601 UTC.
Секреты/токены платёжных провайдеров в ответы не попадают.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Period = Literal["monthly", "yearly"]
CheckoutProvider = Literal["mock", "google_play"]


class BillingModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Планы
# ---------------------------------------------------------------------------
class PlanOut(BillingModel):
    code: str
    name: str
    description: str = ""
    is_current: bool = False
    sort_order: int = 0
    price_monthly_cents: int | None = None
    price_yearly_cents: int | None = None
    currency: str = "RUB"
    trial_days: int = 0
    features: dict[str, Any] = Field(default_factory=dict)
    limits: dict[str, Any] = Field(default_factory=dict)
    pricing_configured: bool = False
    google_play_available: bool = False
    is_popular: bool = False


class PlansResponse(BillingModel):
    region: str
    currency: str
    plans: list[PlanOut]


# ---------------------------------------------------------------------------
# Подписки / платежи
# ---------------------------------------------------------------------------
class SubscriptionOut(BillingModel):
    id: str
    plan_code: str | None = None
    plan_name: str | None = None
    status: Literal["trialing", "active", "past_due", "canceled", "expired"]
    billing_period: Literal["monthly", "yearly"]
    provider: Literal["mock", "google_play", "manual"]
    current_period_start: datetime
    current_period_end: datetime
    trial_end: datetime | None = None
    cancel_at_period_end: bool = False
    canceled_at: datetime | None = None
    ended_at: datetime | None = None
    auto_renew: bool = True
    last_payment_status: str | None = None
    created_at: datetime
    updated_at: datetime


class PaymentOut(BillingModel):
    id: str
    subscription_id: str | None = None
    provider: Literal["mock", "google_play", "manual"]
    provider_payment_id: str | None = None
    amount_cents: int = 0
    currency: str = "RUB"
    status: Literal["pending", "succeeded", "failed", "refunded"]
    period_start: datetime | None = None
    period_end: datetime | None = None
    failure_reason: str | None = None
    receipt: dict[str, Any] | None = None
    created_at: datetime


class EffectivePlanOut(BillingModel):
    code: str
    name: str
    description: str = ""
    source: Literal["free", "own", "family"] = "free"


class EffectivePlanBrief(BillingModel):
    code: str
    name: str
    description: str = ""
    source: str = "free"


class EntitlementsOut(BillingModel):
    features: dict[str, Any] = Field(default_factory=dict)
    limits: dict[str, Any] = Field(default_factory=dict)


class SubscriptionStatus(BillingModel):
    """``GET /billing/subscription``, restore, google-play verify."""

    effective_plan: EffectivePlanOut
    source: Literal["free", "own", "family"]
    subscription: SubscriptionOut | None = None
    entitlements: EntitlementsOut
    usage: dict[str, Any] = Field(default_factory=dict)
    history: list[SubscriptionOut] = Field(default_factory=list)


class SubscriptionActionResponse(BillingModel):
    subscription: SubscriptionOut
    effective_plan: EffectivePlanBrief
    message: str = ""


# ---------------------------------------------------------------------------
# Запросы
# ---------------------------------------------------------------------------
class CheckoutRequest(BillingModel):
    plan_code: str = Field(min_length=1, max_length=16)
    period: Period = "monthly"
    region: str | None = Field(default=None, max_length=8)
    # Необязательный выбор провайдера: Android передаёт "google_play";
    # по умолчанию — env BILLING_PROVIDER (mock в локальной/demo-среде).
    provider: CheckoutProvider | None = None

    @field_validator("plan_code", mode="before")
    @classmethod
    def _norm_plan(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("period", mode="before")
    @classmethod
    def _norm_period(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("region", mode="before")
    @classmethod
    def _norm_region(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip().upper()
            return cleaned or None
        return value

    @field_validator("provider", mode="before")
    @classmethod
    def _norm_provider(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or None
        return value


class CancelRequest(BillingModel):
    immediate: bool = False
    reason: str | None = Field(default=None, max_length=500)


class RestorePurchase(BillingModel):
    product_id: str = Field(min_length=1, max_length=100)
    purchase_token: str = Field(min_length=1, max_length=4096)


class RestoreRequest(BillingModel):
    provider: Literal["mock", "google_play"] | None = None
    purchases: list[RestorePurchase] | None = Field(default=None, max_length=20)


class GooglePlayVerifyRequest(BillingModel):
    product_id: str = Field(min_length=1, max_length=100)
    purchase_token: str = Field(min_length=1, max_length=4096)


class CheckoutResponse(BillingModel):
    provider: Literal["mock", "google_play"]
    requires_client_confirmation: bool = False
    # mock: subscription/payment заполнены (payment=null для trial).
    # google_play: заполнены product_id/plan_code/period, активация — после verify.
    subscription: SubscriptionOut | None = None
    payment: PaymentOut | None = None
    product_id: str | None = None
    plan_code: str | None = None
    period: Literal["monthly", "yearly"] | None = None
    trial_applied: bool = False
    message: str = ""


class WebhookResponse(BillingModel):
    ok: bool = True
    idempotent: bool = False
    event_type: str | None = None
    processed: bool | None = None
    message: str | None = None


__all__ = [
    "BillingModel",
    "CancelRequest",
    "CheckoutProvider",
    "CheckoutRequest",
    "CheckoutResponse",
    "EffectivePlanBrief",
    "EffectivePlanOut",
    "EntitlementsOut",
    "GooglePlayVerifyRequest",
    "PaymentOut",
    "Period",
    "PlanOut",
    "PlansResponse",
    "RestorePurchase",
    "RestoreRequest",
    "SubscriptionActionResponse",
    "SubscriptionOut",
    "SubscriptionStatus",
    "WebhookResponse",
]
