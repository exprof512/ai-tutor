"""Биллинг ЭкзамТьютор: тарифы, права/квоты, платежи и экономическая аналитика.

Публичные точки входа:

* ``entitlements`` — effective plan, квоты, AI-бюджет, history_days:
  ``get_effective_plan(db, user_id) -> EffectivePlan``,
  ``get_own_entitlements(db, user_id)``,
  ``consume(db, user_id, "ai_messages"|"diagnostics"|"catalog_attempts", amount=1)``,
  ``refund_usage(db, user_id, metric, amount=1)`` (flush, без commit),
  ``get_usage``, ``check_cost_budget``, ``check_history_access``,
  ``is_history_allowed``, ``history_cutoff``, ``check_feature``.
* ``plans`` — чтение/обновление тарифов, ``seed_plans``.
* ``service`` — ``BillingService(db)``: checkout/cancel/resume/restore/verify/
  webhook/reconcile/refund + админ-хелперы ``admin_cancel_subscription``,
  ``refund_payment``, ``reconcile_due_subscriptions``, ``list_subscriptions_admin``.
* ``analytics`` — ``overview(db)``, ``economics(db, days=30)``, ``economics_csv``,
  ``export_dataset``.
* ``providers`` — ``PaymentProvider`` ABC, ``MockPaymentProvider``,
  ``GooglePlayPaymentProvider``, ``parse_rtdn``.
"""

from __future__ import annotations

from app.services.billing.entitlements import (
    EffectivePlan,
    EntitlementService,
    check_cost_budget,
    check_feature,
    check_history_access,
    consume,
    get_active_subscription,
    get_effective_plan,
    get_entitlements,
    get_own_entitlements,
    get_today_ai_cost_usd,
    get_usage,
    history_cutoff,
    is_history_allowed,
    refund_usage,
    release_usage,
    sync_entitlement_snapshot,
    sync_entitlement_snapshots,
)
from app.services.billing.errors import BillingError
from app.services.billing.plans import (
    get_plan,
    list_plan_dicts,
    list_plans,
    plan_public_dict,
    plan_to_dict,
    plans_response,
    seed_plans,
    update_plan,
)
from app.services.billing.service import (
    BillingService,
    admin_cancel_subscription,
    checkout,
    get_subscription_status,
    handle_google_play_webhook,
    list_payment_rows_admin,
    list_subscriptions_admin,
    payment_to_dict,
    reconcile_due_subscriptions,
    refund_payment,
    restore,
    subscription_to_dict,
    verify_google_play_purchase,
)
from app.services.billing import analytics, providers

__all__ = [
    "BillingError",
    "BillingService",
    "EffectivePlan",
    "EntitlementService",
    "admin_cancel_subscription",
    "analytics",
    "check_cost_budget",
    "check_feature",
    "check_history_access",
    "checkout",
    "consume",
    "get_active_subscription",
    "get_effective_plan",
    "get_entitlements",
    "get_own_entitlements",
    "get_plan",
    "get_subscription_status",
    "get_today_ai_cost_usd",
    "get_usage",
    "handle_google_play_webhook",
    "history_cutoff",
    "is_history_allowed",
    "list_payment_rows_admin",
    "list_plan_dicts",
    "list_plans",
    "list_subscriptions_admin",
    "payment_to_dict",
    "plan_public_dict",
    "plan_to_dict",
    "plans_response",
    "providers",
    "reconcile_due_subscriptions",
    "refund_payment",
    "refund_usage",
    "release_usage",
    "restore",
    "seed_plans",
    "subscription_to_dict",
    "sync_entitlement_snapshot",
    "sync_entitlement_snapshots",
    "update_plan",
    "verify_google_play_purchase",
]
