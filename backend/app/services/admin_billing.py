"""Административные операции биллинга и аналитики.

Делегирует расчёты ``app.services.billing`` (analytics, plans, service), но
содержит безопасные fallback-запросы на случай, если billing-модуль ещё не
подключён. Все мутации пишут ``admin_audit_logs``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, not_found
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import (
    AdminUser,
    AiErrorReport,
    AiQualityEvent,
    AiUsageLog,
    AppReview,
    BillingEvent,
    DiagnosticSession,
    Payment,
    Subscription,
    SubscriptionPlan,
    SupportTicket,
    TaskAttempt,
    TutorMessage,
    TutorSession,
    User,
)
from app.schemas.admin import (
    AdminPlanPatchRequest,
    AdminSubscriptionCancelRequest,
    AdminSubscriptionRefundRequest,
)
from app.services.admin_csv import csv_response
from app.services.admin_support import audit, user_brief
from app.services.admin_support import admin_tickets_csv_rows, TICKET_CSV_HEADERS

logger = get_logger("exam_tutor.admin_billing")

# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------
def subscription_admin_dict(
    sub: Subscription, user: User | None = None, plan: SubscriptionPlan | None = None
) -> dict[str, Any]:
    plan = plan or getattr(sub, "plan", None)
    return {
        "id": sub.id,
        "user_id": sub.user_id,
        "user": user_brief(user) if user is not None else None,
        "plan_id": sub.plan_id,
        "plan_code": plan.code if plan is not None else None,
        "plan_name": plan.name if plan is not None else None,
        "status": sub.status,
        "billing_period": sub.billing_period,
        "provider": sub.provider,
        "provider_subscription_id": sub.provider_subscription_id,
        "current_period_start": sub.current_period_start,
        "current_period_end": sub.current_period_end,
        "trial_end": sub.trial_end,
        "cancel_at_period_end": bool(sub.cancel_at_period_end),
        "canceled_at": sub.canceled_at,
        "ended_at": sub.ended_at,
        "auto_renew": bool(sub.auto_renew),
        "last_payment_status": sub.last_payment_status,
        "created_at": sub.created_at,
        "updated_at": sub.updated_at,
    }


def payment_admin_dict(payment: Payment, user: User | None = None) -> dict[str, Any]:
    return {
        "id": payment.id,
        "user_id": payment.user_id,
        "user": user_brief(user) if user is not None else None,
        "subscription_id": payment.subscription_id,
        "provider": payment.provider,
        "provider_payment_id": payment.provider_payment_id,
        "amount_cents": payment.amount_cents,
        "currency": payment.currency,
        "status": payment.status,
        "period_start": payment.period_start,
        "period_end": payment.period_end,
        "failure_reason": payment.failure_reason,
        "created_at": payment.created_at,
        "updated_at": payment.updated_at,
    }


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------
async def _plan_to_dict_safe(plan: SubscriptionPlan) -> dict[str, Any]:
    try:
        from app.services.billing.plans import plan_to_dict

        return plan_to_dict(plan)
    except ImportError:  # pragma: no cover - fallback
        return {
            "id": str(plan.id),
            "code": plan.code,
            "name": plan.name,
            "description": plan.description or "",
            "sort_order": int(plan.sort_order or 0),
            "is_active": bool(plan.is_active),
            "currency": plan.currency,
            "price_monthly_cents": plan.price_monthly_cents,
            "price_yearly_cents": plan.price_yearly_cents,
            "trial_days": int(plan.trial_days or 0),
            "features": dict(plan.features or {}),
            "limits": dict(plan.limits or {}),
            "region_prices": plan.region_prices,
            "google_play_product_monthly": plan.google_play_product_monthly,
            "google_play_product_yearly": plan.google_play_product_yearly,
            "is_placeholder_pricing": bool(plan.is_placeholder_pricing),
            "created_at": plan.created_at,
            "updated_at": plan.updated_at,
        }


async def admin_list_plans(db: AsyncSession) -> dict[str, Any]:
    try:
        from app.services.billing.plans import list_plan_dicts

        items = await list_plan_dicts(db, include_inactive=True)
        return {"items": items, "total": len(items)}
    except ImportError:  # pragma: no cover
        plans = (
            await db.scalars(
                select(SubscriptionPlan).order_by(
                    SubscriptionPlan.sort_order.asc(), SubscriptionPlan.code.asc()
                )
            )
        ).all()
        items = [await _plan_to_dict_safe(plan) for plan in plans]
        return {"items": items, "total": len(items)}


async def admin_update_plan(
    db: AsyncSession,
    admin: AdminUser,
    code: str,
    payload: AdminPlanPatchRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    """PATCH тарифа: только разрешённые поля; code не меняется; аудит."""
    normalized_code = str(code or "").strip().lower()
    try:
        from app.services.billing.plans import (
            get_plan,
            plan_to_dict,
            update_plan,
        )
    except ImportError:  # pragma: no cover - fallback
        get_plan = None
        plan_to_dict = None
        update_plan = None

    if get_plan is not None:
        plan = await get_plan(db, normalized_code)
    else:
        plan = await db.scalar(
            select(SubscriptionPlan).where(SubscriptionPlan.code == normalized_code)
        )
    if plan is None:
        raise not_found("plan_not_found", "Тариф не найден.")
    old = plan_to_dict(plan) if plan_to_dict is not None else await _plan_to_dict_safe(plan)
    data = payload.model_dump(exclude_unset=True, mode="python")
    if not data:  # pragma: no cover - защита от пустого PATCH
        raise AppError("validation_error", "Нет полей для обновления.", 422)

    if update_plan is not None:
        updated = await update_plan(db, normalized_code, data, commit=False)
    else:  # pragma: no cover
        allowed = {
            "name",
            "description",
            "sort_order",
            "is_active",
            "currency",
            "price_monthly_cents",
            "price_yearly_cents",
            "trial_days",
            "features",
            "limits",
            "region_prices",
            "google_play_product_monthly",
            "google_play_product_yearly",
            "is_placeholder_pricing",
        }
        for field, value in data.items():
            if field in allowed:
                setattr(plan, field, value)
        await db.flush()
        updated = plan

    new = plan_to_dict(updated) if plan_to_dict is not None else await _plan_to_dict_safe(updated)
    changes: dict[str, Any] = {}
    for field, new_value in new.items():
        if field in {"updated_at", "created_at", "id"}:
            continue
        old_value = old.get(field)
        if old_value != new_value:
            changes[field] = {"old": old_value, "new": new_value}
    await audit(
        db,
        admin,
        "plan.update",
        "subscription_plan",
        updated.id,
        {"code": updated.code, "changes": changes, "fields": sorted(changes)},
        request=request,
    )
    await _commit_or_rollback(db)
    # Свежее чтение после commit (expire_on_commit=False в проде, но безопасно).
    fresh = (
        await get_plan(db, normalized_code)
        if get_plan is not None
        else await db.scalar(
            select(SubscriptionPlan).where(SubscriptionPlan.code == normalized_code)
        )
    )
    return plan_to_dict(fresh) if (fresh is not None and plan_to_dict is not None) else (
        await _plan_to_dict_safe(fresh) if fresh is not None else new
    )


# ---------------------------------------------------------------------------
# Subscriptions / payments
# ---------------------------------------------------------------------------
async def _commit_or_rollback(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise


async def _get_subscription_or_404(db: AsyncSession, subscription_id: uuid.UUID) -> Subscription:
    sub = await db.scalar(select(Subscription).where(Subscription.id == subscription_id))
    if sub is None:
        raise not_found("subscription_not_found", "Подписка не найдена.")
    return sub


def _lookup_plan_map(plans: list[SubscriptionPlan]) -> dict[uuid.UUID, SubscriptionPlan]:
    return {plan.id: plan for plan in plans}


async def admin_list_subscriptions(
    db: AsyncSession,
    *,
    status: str | None = None,
    user_id: uuid.UUID | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    subs: list[Subscription]
    total: int
    try:
        from app.services.billing.service import list_subscriptions_admin

        subs, total = await list_subscriptions_admin(
            db, status=status, user_id=user_id, limit=limit, offset=offset
        )
    except (ImportError, AttributeError):  # pragma: no cover - fallback
        conds: list[Any] = []
        if status:
            conds.append(Subscription.status == status)
        if user_id is not None:
            conds.append(Subscription.user_id == user_id)
        total = int(
            await db.scalar(
                select(func.count()).select_from(Subscription).where(*conds)
            )
            or 0
        )
        subs = list(
            (
                await db.scalars(
                    select(Subscription)
                    .where(*conds)
                    .order_by(Subscription.created_at.desc(), Subscription.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )

    user_ids = {sub.user_id for sub in subs}
    plan_ids = {sub.plan_id for sub in subs}
    users_map: dict[uuid.UUID, User] = {}
    if user_ids:
        users = (await db.scalars(select(User).where(User.id.in_(user_ids)))).all()
        users_map = {user.id: user for user in users}
    plans_map: dict[uuid.UUID, SubscriptionPlan] = {}
    if plan_ids:
        plans = (
            await db.scalars(select(SubscriptionPlan).where(SubscriptionPlan.id.in_(plan_ids)))
        ).all()
        plans_map = _lookup_plan_map(list(plans))

    items = [
        subscription_admin_dict(sub, users_map.get(sub.user_id), plans_map.get(sub.plan_id))
        for sub in subs
    ]
    return {"items": items, "total": int(total), "limit": limit, "offset": offset}


async def admin_cancel_subscription(
    db: AsyncSession,
    admin: AdminUser,
    subscription_id: uuid.UUID,
    payload: AdminSubscriptionCancelRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    """Отменить подписку (immediate или в конце периода). Аудит + billing_events."""
    service_used = False
    try:
        from app.services.billing.service import admin_cancel_subscription as billing_cancel

        result = await billing_cancel(
            db,
            subscription_id,
            immediate=bool(payload.immediate),
            reason=payload.reason,
            admin=admin.email,
        )
        service_used = True
    except ImportError:  # pragma: no cover - fallback
        result = None

    sub = await db.scalar(select(Subscription).where(Subscription.id == subscription_id))
    if sub is None:
        raise not_found("subscription_not_found", "Подписка не найдена.")

    if not service_used:
        if sub.status in {"canceled", "expired"}:
            raise conflict("subscription_not_active", "Подписка уже отменена или истекла.")
        now = utcnow()
        if payload.immediate:
            sub.status = "canceled"
            sub.canceled_at = now
            sub.ended_at = now
            sub.cancel_at_period_end = False
            sub.auto_renew = False
        else:
            sub.cancel_at_period_end = True
            if sub.canceled_at is None:
                sub.canceled_at = now
            sub.auto_renew = False
        sub.updated_at = now
        db.add(
            BillingEvent(
                user_id=sub.user_id,
                subscription_id=sub.id,
                provider=sub.provider,
                event_type="admin_cancel",
                provider_event_id=None,
                payload={
                    "immediate": bool(payload.immediate),
                    "reason": payload.reason,
                    "admin": admin.email,
                },
                created_at=now,
            )
        )
        await db.flush()

    await audit(
        db,
        admin,
        "subscription.cancel",
        "subscription",
        sub.id,
        {
            "user_id": str(sub.user_id),
            "immediate": bool(payload.immediate),
            "reason": payload.reason,
            "status": sub.status,
            "cancel_at_period_end": bool(sub.cancel_at_period_end),
            "service": "billing" if service_used else "fallback",
        },
        request=request,
    )
    await _commit_or_rollback(db)

    sub = await _get_subscription_or_404(db, subscription_id)
    user = await db.scalar(select(User).where(User.id == sub.user_id))
    out: dict[str, Any] = {
        "subscription": subscription_admin_dict(sub, user),
        "message": "Подписка отменена немедленно."
        if payload.immediate
        else "Подписка будет отменена в конце оплаченного периода.",
    }
    if isinstance(result, dict):
        for key in ("message",):
            if result.get(key):
                out[key] = result[key]
    return out


async def admin_refund_subscription(
    db: AsyncSession,
    admin: AdminUser,
    subscription_id: uuid.UUID,
    payload: AdminSubscriptionRefundRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    """Возврат платежа по подписке (полный; частичный — 422 от billing)."""
    sub = await _get_subscription_or_404(db, subscription_id)
    payment = await db.scalar(
        select(Payment)
        .where(Payment.subscription_id == sub.id, Payment.status == "succeeded")
        .order_by(Payment.created_at.desc(), Payment.id.desc())
        .limit(1)
    )
    if payment is None:
        raise conflict(
            "no_refundable_payment",
            "По подписке нет успешного платежа для возврата.",
        )

    service_used = False
    result: Any = None
    try:
        from app.services.billing.service import refund_payment as billing_refund

        result = await billing_refund(
            db,
            payment.id,
            reason=payload.reason,
            amount_cents=payload.amount_cents,
            admin=admin.email,
        )
        service_used = True
    except ImportError:  # pragma: no cover - fallback
        result = None

    if not service_used:
        if payload.amount_cents is not None and payload.amount_cents != payment.amount_cents:
            raise AppError(
                "partial_refund_not_supported",
                "Поддерживается только полный возврат платежа.",
                422,
            )
        now = utcnow()
        payment.status = "refunded"
        payment.updated_at = now
        if sub.status not in {"canceled", "expired"}:
            sub.status = "canceled"
        sub.canceled_at = sub.canceled_at or now
        sub.ended_at = sub.ended_at or now
        sub.cancel_at_period_end = False
        sub.auto_renew = False
        sub.updated_at = now
        db.add(
            BillingEvent(
                user_id=payment.user_id,
                subscription_id=sub.id,
                provider=payment.provider,
                event_type="admin_refund",
                provider_event_id=None,
                payload={
                    "payment_id": str(payment.id),
                    "amount_cents": payment.amount_cents,
                    "reason": payload.reason,
                    "admin": admin.email,
                },
                created_at=now,
            )
        )
        await db.flush()

    # Перечитать после возможного commit внутри billing-сервиса.
    payment = await db.scalar(select(Payment).where(Payment.id == payment.id))
    sub = await db.scalar(select(Subscription).where(Subscription.id == subscription_id))
    assert payment is not None and sub is not None  # noqa: S101 - только что существовали
    user = await db.scalar(select(User).where(User.id == sub.user_id))

    await audit(
        db,
        admin,
        "subscription.refund",
        "subscription",
        sub.id,
        {
            "payment_id": str(payment.id),
            "amount_cents": payment.amount_cents,
            "requested_amount_cents": payload.amount_cents,
            "reason": payload.reason,
            "payment_status": payment.status,
            "subscription_status": sub.status,
            "service": "billing" if service_used else "fallback",
        },
        request=request,
    )
    await _commit_or_rollback(db)

    return {
        "payment": payment_admin_dict(payment, user),
        "subscription": subscription_admin_dict(sub, user),
        "refunded": True,
        "message": "Платёж возвращён, подписка отменена.",
    }


async def admin_reconcile_billing(
    db: AsyncSession, admin: AdminUser, *, request: Any | None = None
) -> dict[str, Any]:
    """Запустить сверку подписок (продления/истечения)."""
    service_used = False
    result: dict[str, Any] = {}
    try:
        from app.services.billing.service import reconcile_due_subscriptions

        result = await reconcile_due_subscriptions(db)
        service_used = True
    except (ImportError, AttributeError):  # pragma: no cover - fallback
        now = utcnow()
        due = list(
            (
                await db.scalars(
                    select(Subscription).where(
                        Subscription.status.in_(("active", "trialing")),
                        Subscription.current_period_end < now,
                    )
                )
            ).all()
        )
        for sub in due:
            sub.status = "expired"
            sub.ended_at = now
            sub.auto_renew = False
            sub.updated_at = now
        await db.flush()
        result = {"checked": len(due), "expired": len(due), "renewed": 0, "fallback": True}

    await audit(
        db,
        admin,
        "billing.reconcile",
        "billing",
        None,
        {"summary": result, "service": "billing" if service_used else "fallback"},
        request=request,
    )
    await _commit_or_rollback(db)
    return result if isinstance(result, dict) else {"result": result}


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------
async def _overview_fallback(db: AsyncSession) -> dict[str, Any]:
    now = utcnow()
    cutoff = now - timedelta(days=7)
    total_users = int(await db.scalar(select(func.count()).select_from(User)) or 0)
    students = int(
        await db.scalar(select(func.count()).select_from(User).where(User.role == "student")) or 0
    )
    parents = int(
        await db.scalar(select(func.count()).select_from(User).where(User.role == "parent")) or 0
    )

    active_ids: set[uuid.UUID] = set()
    rows = await db.scalars(
        select(TaskAttempt.user_id).where(TaskAttempt.created_at >= cutoff).distinct()
    )
    active_ids.update(rows.all())
    rows = await db.scalars(
        select(TutorSession.user_id)
        .join(TutorMessage, TutorMessage.session_id == TutorSession.id)
        .where(TutorMessage.created_at >= cutoff)
        .distinct()
    )
    active_ids.update(rows.all())
    rows = await db.scalars(
        select(DiagnosticSession.user_id)
        .where(DiagnosticSession.created_at >= cutoff)
        .distinct()
    )
    active_ids.update(rows.all())

    paid_rows = (
        await db.execute(
            select(Subscription.user_id, SubscriptionPlan.code)
            .join(SubscriptionPlan, SubscriptionPlan.id == Subscription.plan_id)
            .where(
                Subscription.status.in_(("active", "trialing")),
                SubscriptionPlan.code != "free",
            )
        )
    ).all()
    paid_users = {row[0] for row in paid_rows}
    subscriptions_by_plan: dict[str, int] = {}
    for _uid, code in paid_rows:
        subscriptions_by_plan[str(code)] = subscriptions_by_plan.get(str(code), 0) + 1

    open_tickets = int(
        await db.scalar(
            select(func.count())
            .select_from(SupportTicket)
            .where(SupportTicket.status.in_(("new", "in_progress", "waiting_user")))
        )
        or 0
    )
    avg_rating_raw = await db.scalar(
        select(func.avg(AppReview.rating)).where(AppReview.status == "published")
    )
    avg_rating = round(float(avg_rating_raw), 2) if avg_rating_raw is not None else None
    ai_reports_open = int(
        await db.scalar(
            select(func.count()).select_from(AiErrorReport).where(AiErrorReport.status == "new")
        )
        or 0
    )
    quality_events_open = int(
        await db.scalar(
            select(func.count()).select_from(AiQualityEvent).where(AiQualityEvent.status == "open")
        )
        or 0
    )
    return {
        "users": total_users,
        "students": students,
        "parents": parents,
        "active_7d": len(active_ids),
        "paid_subscribers": len(paid_users),
        "paying_share": round(len(paid_users) / total_users, 4) if total_users else 0.0,
        "open_tickets": open_tickets,
        "avg_rating": avg_rating,
        "ai_reports_open": ai_reports_open,
        "quality_events_open": quality_events_open,
        "subscriptions_by_plan": subscriptions_by_plan,
        "source": "fallback",
    }


async def admin_analytics_overview(db: AsyncSession) -> dict[str, Any]:
    try:
        from app.services.billing import analytics as billing_analytics

        fn = getattr(billing_analytics, "overview", None)
        if fn is None:
            raise AttributeError("overview")
        return await fn(db)
    except (ImportError, AttributeError):
        return await _overview_fallback(db)


async def _economics_fallback(db: AsyncSession, days: int) -> dict[str, Any]:
    now = utcnow()
    since = now - timedelta(days=days)
    usage = (
        await db.execute(
            select(
                func.count(AiUsageLog.id),
                func.coalesce(func.sum(AiUsageLog.prompt_tokens), 0),
                func.coalesce(func.sum(AiUsageLog.completion_tokens), 0),
                func.coalesce(func.sum(AiUsageLog.total_tokens), 0),
                func.coalesce(func.sum(AiUsageLog.estimated_cost_usd), 0),
                func.count(func.distinct(AiUsageLog.tutor_session_id)),
            ).where(AiUsageLog.created_at >= since)
        )
    ).one()
    ai_requests = int(usage[0] or 0)
    ai_cost = float(usage[4] or 0)
    revenue_rows = (
        await db.execute(
            select(
                func.coalesce(func.sum(Payment.amount_cents), 0),
                func.count(Payment.id),
            ).where(Payment.status == "succeeded", Payment.created_at >= since)
        )
    ).one()
    revenue_cents = int(revenue_rows[0] or 0)
    payments_count = int(revenue_rows[1] or 0)
    total_users = int(await db.scalar(select(func.count()).select_from(User)) or 0)
    paying_users = int(
        await db.scalar(
            select(func.count(func.distinct(Subscription.user_id)))
            .select_from(Subscription)
            .join(SubscriptionPlan, SubscriptionPlan.id == Subscription.plan_id)
            .where(
                Subscription.status.in_(("active", "trialing")), SubscriptionPlan.code != "free"
            )
        )
        or 0
    )
    mrr_cents = 0
    active_subs = (
        await db.execute(
            select(Subscription, SubscriptionPlan)
            .join(SubscriptionPlan, SubscriptionPlan.id == Subscription.plan_id)
            .where(
                Subscription.status.in_(("active", "trialing")), SubscriptionPlan.code != "free"
            )
        )
    ).all()
    for sub, plan in active_subs:
        if sub.billing_period == "yearly" and plan.price_yearly_cents:
            mrr_cents += int(round(plan.price_yearly_cents / 12))
        elif plan.price_monthly_cents:
            mrr_cents += int(plan.price_monthly_cents)
    return {
        "days": days,
        "period": {"from": since.isoformat(), "to": now.isoformat()},
        "ai": {
            "requests": ai_requests,
            "prompt_tokens": int(usage[1] or 0),
            "completion_tokens": int(usage[2] or 0),
            "total_tokens": int(usage[3] or 0),
            "cost_usd": round(ai_cost, 6),
        },
        "revenue": {
            "succeeded_cents": revenue_cents,
            "payments_count": payments_count,
            "currency": "RUB",
        },
        "users": {
            "total": total_users,
            "paying": paying_users,
            "paying_share": round(paying_users / total_users, 4) if total_users else 0.0,
        },
        "avg_cost_per_tutor_session_usd": round(ai_cost / int(usage[5] or 1), 6)
        if usage[5]
        else 0.0,
        "avg_cost_per_user_month_usd": round(
            ai_cost / total_users * (30 / max(1, days)), 6
        )
        if total_users
        else 0.0,
        "arpu_cents": int(round(revenue_cents / total_users)) if total_users else 0,
        "arppu_cents": int(round(revenue_cents / paying_users)) if paying_users else 0,
        "mrr_cents": mrr_cents,
        "insufficient_data": ai_requests == 0 and revenue_cents == 0,
        "source": "fallback",
    }


async def admin_analytics_economics(db: AsyncSession, days: int = 30) -> dict[str, Any]:
    try:
        from app.services.billing import analytics as billing_analytics

        fn = getattr(billing_analytics, "economics", None)
        if fn is None:
            raise AttributeError("economics")
        return await fn(db, days=days)
    except (ImportError, AttributeError):
        return await _economics_fallback(db, days)


def _flatten_csv(value: Any, prefix: str = "") -> list[list[Any]]:
    """Плоский CSV из вложенного economics-словаря (fallback)."""
    rows: list[list[Any]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            rows.extend(_flatten_csv(item, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(value, (list, tuple)):
        import json

        rows.append([prefix or "value", json.dumps(value, ensure_ascii=False)])
    else:
        rows.append([prefix or "value", value])
    return rows


USERS_CSV_HEADERS: tuple[str, ...] = (
    "user_id",
    "email",
    "display_name",
    "role",
    "is_active",
    "created_at",
    "task_attempts",
    "tutor_sessions",
    "diagnostic_sessions",
    "subscription_plan",
    "subscription_status",
    "subscription_provider",
    "subscription_period_end",
)

PAYMENTS_CSV_HEADERS: tuple[str, ...] = (
    "payment_id",
    "created_at",
    "updated_at",
    "user_id",
    "user_email",
    "user_display_name",
    "subscription_id",
    "provider",
    "provider_payment_id",
    "amount_cents",
    "currency",
    "status",
    "period_start",
    "period_end",
    "failure_reason",
)


async def admin_users_csv_rows(db: AsyncSession) -> list[list[Any]]:
    users = (await db.scalars(select(User).order_by(User.created_at.asc()))).all()
    attempts = dict(
        (
            await db.execute(
                select(TaskAttempt.user_id, func.count()).group_by(TaskAttempt.user_id)
            )
        ).all()
    )
    sessions = dict(
        (
            await db.execute(
                select(TutorSession.user_id, func.count()).group_by(TutorSession.user_id)
            )
        ).all()
    )
    diagnostics = dict(
        (
            await db.execute(
                select(DiagnosticSession.user_id, func.count()).group_by(
                    DiagnosticSession.user_id
                )
            )
        ).all()
    )
    subs = (
        await db.scalars(
            select(Subscription)
            .where(Subscription.status.in_(("active", "trialing")))
            .order_by(Subscription.created_at.asc())
        )
    ).all()
    plan_ids = {sub.plan_id for sub in subs}
    plans = (
        (await db.scalars(select(SubscriptionPlan).where(SubscriptionPlan.id.in_(plan_ids)))).all()
        if plan_ids
        else []
    )
    plans_map = _lookup_plan_map(list(plans))
    sub_by_user: dict[uuid.UUID, Subscription] = {}
    for sub in subs:
        sub_by_user.setdefault(sub.user_id, sub)
    rows: list[list[Any]] = []
    for user in users:
        sub = sub_by_user.get(user.id)
        plan = plans_map.get(sub.plan_id) if sub is not None else None
        rows.append(
            [
                user.id,
                user.email,
                user.display_name,
                user.role,
                bool(user.is_active),
                user.created_at,
                int(attempts.get(user.id, 0)),
                int(sessions.get(user.id, 0)),
                int(diagnostics.get(user.id, 0)),
                plan.code if plan is not None else "",
                sub.status if sub is not None else "",
                sub.provider if sub is not None else "",
                sub.current_period_end if sub is not None else "",
            ]
        )
    return rows


async def admin_payments_csv_rows(db: AsyncSession) -> list[list[Any]]:
    rows = (
        await db.execute(
            select(Payment, User)
            .join(User, User.id == Payment.user_id)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
        )
    ).all()
    return [
        [
            payment.id,
            payment.created_at,
            payment.updated_at,
            payment.user_id,
            user.email,
            user.display_name,
            payment.subscription_id,
            payment.provider,
            payment.provider_payment_id,
            payment.amount_cents,
            payment.currency,
            payment.status,
            payment.period_start,
            payment.period_end,
            payment.failure_reason,
        ]
        for payment, user in rows
    ]


ECONOMICS_FALLBACK_HEADERS: tuple[str, ...] = ("metric", "value")


async def admin_analytics_export(
    db: AsyncSession,
    *,
    dataset: str,
    days: int = 30,
    status: str | None = None,
    category: str | None = None,
    q: str | None = None,
) -> Any:
    """Вернуть StreamingResponse CSV для analytics/export (economics|users|tickets|payments)."""
    stamp = utcnow().strftime("%Y%m%d")
    if dataset == "users":
        rows = await admin_users_csv_rows(db)
        return csv_response(f"users_{stamp}.csv", USERS_CSV_HEADERS, rows)
    if dataset == "payments":
        rows = await admin_payments_csv_rows(db)
        return csv_response(f"payments_{stamp}.csv", PAYMENTS_CSV_HEADERS, rows)
    if dataset == "tickets":
        rows = await admin_tickets_csv_rows(db, status=status, category=category, q=q)
        return csv_response(f"tickets_{stamp}.csv", TICKET_CSV_HEADERS, rows)
    if dataset == "economics":
        try:
            from app.services.billing import analytics as billing_analytics

            fn = getattr(billing_analytics, "economics_csv", None)
            if fn is not None:
                csv_text = await fn(db, days=days)
                if isinstance(csv_text, bytes):
                    csv_text = csv_text.decode("utf-8")
                text = str(csv_text)
                if not text.startswith("\ufeff"):
                    text = "\ufeff" + text
                from starlette.responses import StreamingResponse

                return StreamingResponse(
                    iter([text.encode("utf-8")]),
                    media_type="text/csv; charset=utf-8",
                    headers={
                        "Content-Disposition": f'attachment; filename="economics_{stamp}.csv"',
                        "X-Content-Type-Options": "nosniff",
                        "Cache-Control": "no-store",
                    },
                )
        except (ImportError, AttributeError):
            pass
        payload = await admin_analytics_economics(db, days)
        rows = _flatten_csv(payload)
        return csv_response(
            f"economics_{stamp}.csv", ECONOMICS_FALLBACK_HEADERS, rows
        )
    raise AppError(
        "validation_error",
        "Неизвестный набор данных для экспорта.",
        422,
        details=[
            {"field": "dataset", "message": "Допустимо: economics, users, tickets, payments."}
        ],
    )


__all__ = [
    "admin_analytics_economics",
    "admin_analytics_export",
    "admin_analytics_overview",
    "admin_cancel_subscription",
    "admin_list_plans",
    "admin_list_subscriptions",
    "admin_payments_csv_rows",
    "admin_reconcile_billing",
    "admin_refund_subscription",
    "admin_update_plan",
    "admin_users_csv_rows",
    "payment_admin_dict",
    "subscription_admin_dict",
]
