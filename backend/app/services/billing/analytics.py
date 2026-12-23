"""Админ-аналитика: обзор продукта, экономика AI/подписок и CSV-экспорт.

Все цифры считаются из реальных таблиц; при отсутствии данных возвращаются
нули/``None`` и флаги ``insufficient_data`` — ничего не «додумываем».

Определения (также возвращаются в ``economics()["definitions"]``):

* **AI requests/tokens/cost** — строки ``ai_usage_logs`` за окно ``days`` (все
  роли/статусы; стоимость — ``cost_usd`` = ``estimated_cost_usd``).
* **Средняя стоимость tutor-сессии** — весь AI-cost окна / число TutorSession,
  созданных в окне (и отдельно / число сессий со статусом ``solved``).
* **Средняя стоимость активного пользователя/мес** — AI-cost окна / число
  уникальных пользователей с активностью (task_attempts ∪ tutor_messages ∪
  diagnostic_sessions) в окне, нормированное на 30 дней.
* **Cost by plan** — текущий effective plan пользователя (own/родительский
  active/trialing) на момент расчёта; исторические смены плана не
  восстанавливаются (приближение, как допускает спецификация).
* **Paying share** — пользователи с active/trialing неистёкшей подпиской / все
  пользователи (роль admin исключается).
* **Conversion** — считаем двумя способами: (a) users with any non-free
  subscription (включая trial) / all users; (b) users with >=1 succeeded payment
  (фактически платившие; placeholder-сумма 0 тоже считается succeeded) / all users.
* **Retention D1/D7/D30** — классическая когорта: пользователь, зарегистрированный
  не позднее N дней назад, удержан, если у него была активность ровно в
  календарный UTC-день ``reg_date + N`` (task_attempts ∪ tutor_messages ∪
  diagnostic_sessions). Знаменатель — все пользователи, зарегистрированные
  достаточно давно; rate = None, если когорта пуста.
* **Revenue** — succeeded-платежи, созданные в окне; refunds — платежи в окне со
  статусом refunded; net = revenue - refunds. ARPU = net / все пользователи;
  ARPPU = net / уникальные платившие в окне.
* **MRR (приближение)** — сумма monthly-эквивалента (monthly price; yearly/12)
  по active-подпискам (trialing не входит) с неистёкшим периодом; если цены не
  настроены — null + ``pricing_not_configured``; неполные цены → ``mrr_partial``.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import (
    AiErrorReport,
    AiQualityEvent,
    AiUsageLog,
    AppReview,
    DiagnosticSession,
    ParentStudentLink,
    Payment,
    Subscription,
    SubscriptionPlan,
    SupportTicket,
    TaskAttempt,
    TutorMessage,
    TutorSession,
    User,
)
from app.services.billing.errors import BillingError
from app.services.billing.plans import list_plans, plan_rank
from app.services.billing.timeutils import ensure_utc, iso_utc

DEFAULT_DAYS = 30
MAX_DAYS = 365
_UNATTRIBUTED = "unattributed"
_PAID_STATUSES = ("active", "trialing")


# ---------------------------------------------------------------------------
# Мелкие хелперы
# ---------------------------------------------------------------------------
def _now(now: datetime | None) -> datetime:
    return ensure_utc(now) if now is not None else utcnow()


def _cost_col() -> Any:
    column = getattr(AiUsageLog, "cost_usd", None)
    return column if column is not None else AiUsageLog.estimated_cost_usd


def _round_usd(value: Any, places: int = 6) -> float:
    try:
        return round(float(value or 0), places)
    except (TypeError, ValueError):
        return 0.0


def _ratio(numerator: int | float, denominator: int | float) -> float:
    if not denominator:
        return 0.0
    return round(float(numerator) / float(denominator), 4)


def _norm_days(days: Any) -> int:
    try:
        value = int(days)
    except (TypeError, ValueError):
        value = DEFAULT_DAYS
    return max(1, min(value, MAX_DAYS))


async def _safe_rows(db: AsyncSession, stmt: Any) -> list[Any]:
    """Выполнить SELECT, вернуть [] если таблицы нет (не роняя аналитику)."""
    try:
        async with db.begin_nested():
            result = await db.execute(stmt)
            return list(result.all())
    except SQLAlchemyError:
        return []


async def _safe_scalar(db: AsyncSession, stmt: Any, default: Any = 0) -> Any:
    try:
        async with db.begin_nested():
            value = await db.scalar(stmt)
        return default if value is None else value
    except SQLAlchemyError:
        return default


def _monthly_equivalent(plan: SubscriptionPlan | None) -> float | None:
    """Monthly-эквивалент цены тарифа: monthly или yearly/12; None если не задано."""
    if plan is None:
        return None
    if plan.price_monthly_cents is not None:
        return float(plan.price_monthly_cents)
    if plan.price_yearly_cents is not None:
        return float(plan.price_yearly_cents) / 12.0
    return None


# ---------------------------------------------------------------------------
# Активность и effective plan (приближение на текущий момент)
# ---------------------------------------------------------------------------
async def _app_users(db: AsyncSession) -> list[Any]:
    """Пользователи приложения (роль admin исключается): (id, role, created_at)."""
    rows = await _safe_rows(db, select(User.id, User.role, User.created_at))
    return [row for row in rows if (row.role or "") != "admin"]


async def _active_user_ids(
    db: AsyncSession, since: datetime, until: datetime | None = None
) -> set[uuid.UUID]:
    """Пользователи с активностью в окне: попытки ∪ сообщения тьютора ∪ диагностики."""
    end = until or _now(None) + timedelta(days=1)
    ids: set[uuid.UUID] = set()
    attempt_rows = await _safe_rows(
        db,
        select(TaskAttempt.user_id).where(
            TaskAttempt.created_at >= since, TaskAttempt.created_at <= end
        ),
    )
    ids.update(row[0] for row in attempt_rows if row[0] is not None)
    message_rows = await _safe_rows(
        db,
        select(TutorSession.user_id)
        .join(TutorMessage, TutorMessage.session_id == TutorSession.id)
        .where(TutorMessage.created_at >= since, TutorMessage.created_at <= end),
    )
    ids.update(row[0] for row in message_rows if row[0] is not None)
    diag_rows = await _safe_rows(
        db,
        select(DiagnosticSession.user_id).where(
            DiagnosticSession.created_at >= since, DiagnosticSession.created_at <= end
        ),
    )
    ids.update(row[0] for row in diag_rows if row[0] is not None)
    return ids


async def _effective_plan_codes(
    db: AsyncSession,
    plans: list[SubscriptionPlan],
    now: datetime,
    user_ids: set[uuid.UUID] | None = None,
) -> dict[uuid.UUID, str]:
    """Текущий effective plan пользователей (own + active-родители), code → rank."""
    plan_by_code = {plan.code: plan for plan in plans}
    plan_by_id = {str(plan.id): plan for plan in plans}
    free_code = "free"

    def rank(code: str | None) -> int:
        plan = plan_by_code.get(code or "")
        return plan_rank(plan) if plan is not None else 0

    own: dict[uuid.UUID, str] = {}
    sub_rows = await _safe_rows(
        db,
        select(Subscription.user_id, Subscription.plan_id).where(
            Subscription.status.in_(_PAID_STATUSES),
            Subscription.current_period_end > now,
        ),
    )
    for row in sub_rows:
        uid, plan_id = row[0], row[1]
        if uid is None:
            continue
        plan = plan_by_id.get(str(plan_id))
        code = plan.code if plan is not None else free_code
        if uid not in own or rank(code) > rank(own[uid]):
            own[uid] = code

    parent_map: dict[uuid.UUID, list[uuid.UUID]] = {}
    link_rows = await _safe_rows(
        db,
        select(ParentStudentLink.parent_user_id, ParentStudentLink.student_user_id).where(
            ParentStudentLink.status == "active"
        ),
    )
    for row in link_rows:
        parent_id, child_id = row[0], row[1]
        if parent_id is not None and child_id is not None and parent_id != child_id:
            parent_map.setdefault(child_id, []).append(parent_id)

    targets = user_ids if user_ids is not None else None
    result: dict[uuid.UUID, str] = {}
    for uid in targets if targets is not None else set(own.keys()) | set(parent_map.keys()):
        best = own.get(uid, free_code)
        for parent_id in parent_map.get(uid, []):
            parent_code = own.get(parent_id)
            if parent_code and rank(parent_code) > rank(best):
                best = parent_code
        result[uid] = best
    return result


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------
async def overview(db: AsyncSession, *, now: datetime | None = None) -> dict[str, Any]:
    """Сводка для админ-дашборда (``GET /admin/analytics/overview``)."""
    moment = _now(now)
    since_7d = moment - timedelta(days=7)
    users = await _app_users(db)
    app_user_ids = {row.id for row in users}
    total_users = len(users)
    students = sum(1 for row in users if row.role == "student")
    parents = sum(1 for row in users if row.role == "parent")

    active_ids = await _active_user_ids(db, since_7d, moment)
    active_7d = len(active_ids & app_user_ids)

    plans = await list_plans(db, include_inactive=True)
    plan_by_id = {str(plan.id): plan for plan in plans}
    sub_rows = await _safe_rows(
        db,
        select(Subscription.user_id, Subscription.plan_id).where(
            Subscription.status.in_(_PAID_STATUSES),
            Subscription.current_period_end > moment,
        ),
    )
    paid_ids = {row[0] for row in sub_rows if row[0] is not None} & app_user_ids
    paid_subscribers = len(paid_ids)
    subscriptions_by_plan: dict[str, int] = {plan.code: 0 for plan in plans}
    for row in sub_rows:
        plan = plan_by_id.get(str(row[1]))
        code = plan.code if plan is not None else "unknown"
        if code not in subscriptions_by_plan:
            subscriptions_by_plan[code] = 0
        subscriptions_by_plan[code] += 1

    open_tickets = int(
        await _safe_scalar(
            db,
            select(func.count())
            .select_from(SupportTicket)
            .where(SupportTicket.status.in_(("new", "in_progress", "waiting_user"))),
            0,
        )
    )
    avg_rating_raw = await _safe_scalar(
        db,
        select(func.avg(AppReview.rating)).where(AppReview.status == "published"),
        None,
    )
    avg_rating = round(float(avg_rating_raw), 2) if avg_rating_raw is not None else None
    ai_reports_open = int(
        await _safe_scalar(
            db,
            select(func.count())
            .select_from(AiErrorReport)
            .where(AiErrorReport.status.in_(("new", "reviewed"))),
            0,
        )
    )
    quality_events_open = int(
        await _safe_scalar(
            db,
            select(func.count())
            .select_from(AiQualityEvent)
            .where(AiQualityEvent.status == "open"),
            0,
        )
    )

    return {
        "generated_at": iso_utc(moment),
        "users": total_users,
        "students": students,
        "parents": parents,
        "active_7d": active_7d,
        "paid_subscribers": paid_subscribers,
        "paying_share": _ratio(paid_subscribers, total_users),
        "open_tickets": open_tickets,
        "avg_rating": avg_rating,
        "ai_reports_open": ai_reports_open,
        "quality_events_open": quality_events_open,
        "subscriptions_by_plan": subscriptions_by_plan,
    }


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------
def _retention_from_activity(
    users: list[Any],
    activity_dates: dict[uuid.UUID, set[date]],
    today: date,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for n, key in ((1, "d1"), (7, "d7"), (30, "d30")):
        eligible = 0
        retained = 0
        for row in users:
            uid = row.id
            created = ensure_utc(row.created_at)
            target = created.date() + timedelta(days=n)
            if target > today:
                continue
            eligible += 1
            if target in activity_dates.get(uid, set()):
                retained += 1
        out[key] = {
            "days": n,
            "eligible_users": eligible,
            "retained_users": retained,
            "rate": (round(retained / eligible, 4) if eligible else None),
        }
    return out


# ---------------------------------------------------------------------------
# Economics
# ---------------------------------------------------------------------------
async def economics(
    db: AsyncSession, days: int = DEFAULT_DAYS, *, now: datetime | None = None
) -> dict[str, Any]:
    """Экономика AI/подписок за окно ``days`` (``GET /admin/analytics/economics``)."""
    moment = _now(now)
    days_value = _norm_days(days)
    since = moment - timedelta(days=days_value)
    flags: list[str] = []

    users = await _app_users(db)
    app_user_ids = {row.id for row in users}
    total_users = len(users)
    plans = await list_plans(db, include_inactive=True)
    plan_by_code = {plan.code: plan for plan in plans}
    plan_by_id = {str(plan.id): plan for plan in plans}

    # --- AI usage ---------------------------------------------------------
    cost_col = _cost_col()
    agg = (
        await db.execute(
            select(
                func.count(AiUsageLog.id),
                func.coalesce(func.sum(AiUsageLog.prompt_tokens), 0),
                func.coalesce(func.sum(AiUsageLog.completion_tokens), 0),
                func.coalesce(func.sum(AiUsageLog.total_tokens), 0),
                func.coalesce(func.sum(cost_col), 0),
            ).where(AiUsageLog.created_at >= since, AiUsageLog.created_at <= moment)
        )
    ).one()
    ai_requests = int(agg[0] or 0)
    prompt_tokens = int(agg[1] or 0)
    completion_tokens = int(agg[2] or 0)
    total_tokens = int(agg[3] or 0)
    ai_cost_usd = _round_usd(agg[4], 6)

    provider_rows = await _safe_rows(
        db,
        select(
            AiUsageLog.provider,
            func.count(AiUsageLog.id),
            func.coalesce(func.sum(AiUsageLog.total_tokens), 0),
            func.coalesce(func.sum(cost_col), 0),
        )
        .where(AiUsageLog.created_at >= since, AiUsageLog.created_at <= moment)
        .group_by(AiUsageLog.provider)
        .order_by(func.coalesce(func.sum(cost_col), 0).desc()),
    )
    by_provider = [
        {
            "provider": row[0] or "unknown",
            "requests": int(row[1] or 0),
            "total_tokens": int(row[2] or 0),
            "cost_usd": _round_usd(row[3], 6),
            "share_of_cost": _ratio(float(row[3] or 0), ai_cost_usd) if ai_cost_usd else 0.0,
        }
        for row in provider_rows
    ]
    model_rows = await _safe_rows(
        db,
        select(
            AiUsageLog.provider,
            AiUsageLog.model,
            func.count(AiUsageLog.id),
            func.coalesce(func.sum(AiUsageLog.total_tokens), 0),
            func.coalesce(func.sum(cost_col), 0),
        )
        .where(AiUsageLog.created_at >= since, AiUsageLog.created_at <= moment)
        .group_by(AiUsageLog.provider, AiUsageLog.model)
        .order_by(func.coalesce(func.sum(cost_col), 0).desc()),
    )
    by_model = [
        {
            "provider": row[0] or "unknown",
            "model": row[1] or "unknown",
            "requests": int(row[2] or 0),
            "total_tokens": int(row[3] or 0),
            "cost_usd": _round_usd(row[4], 6),
        }
        for row in model_rows
    ]
    ai_ok = int(
        await _safe_scalar(
            db,
            select(func.count(AiUsageLog.id)).where(
                AiUsageLog.created_at >= since,
                AiUsageLog.created_at <= moment,
                AiUsageLog.status == "ok",
            ),
            0,
        )
    )

    # --- Tutor sessions / activity ---------------------------------------
    tutor_sessions = int(
        await _safe_scalar(
            db,
            select(func.count(TutorSession.id)).where(
                TutorSession.created_at >= since, TutorSession.created_at <= moment
            ),
            0,
        )
    )
    tutor_sessions_solved = int(
        await _safe_scalar(
            db,
            select(func.count(TutorSession.id)).where(
                TutorSession.created_at >= since,
                TutorSession.created_at <= moment,
                TutorSession.status == "solved",
            ),
            0,
        )
    )
    avg_cost_tutor_session = (
        round(ai_cost_usd / tutor_sessions, 6) if tutor_sessions > 0 else None
    )
    avg_cost_solved_session = (
        round(ai_cost_usd / tutor_sessions_solved, 6) if tutor_sessions_solved > 0 else None
    )

    active_ids = await _active_user_ids(db, since, moment)
    active_ids &= app_user_ids
    active_users = len(active_ids)
    avg_cost_active_user = round(ai_cost_usd / active_users, 6) if active_users > 0 else None
    avg_cost_active_user_month = (
        round(ai_cost_usd / active_users * (30.0 / days_value), 6) if active_users > 0 else None
    )

    # --- Cost by effective plan (approx: current plan) --------------------
    usage_rows = await _safe_rows(
        db,
        select(
            AiUsageLog.user_id,
            func.count(AiUsageLog.id),
            func.coalesce(func.sum(AiUsageLog.total_tokens), 0),
            func.coalesce(func.sum(cost_col), 0),
        )
        .where(AiUsageLog.created_at >= since, AiUsageLog.created_at <= moment)
        .group_by(AiUsageLog.user_id),
    )
    usage_user_ids = {row[0] for row in usage_rows if row[0] is not None and row[0] in app_user_ids}
    plan_codes = await _effective_plan_codes(db, plans, moment, usage_user_ids)
    cost_buckets: dict[str, dict[str, Any]] = {
        code: {
            "plan_code": code,
            "plan_name": getattr(plan_by_code.get(code), "name", code),
            "users": 0,
            "ai_requests": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
        }
        for code in [plan.code for plan in plans]
    }
    for row in usage_rows:
        uid = row[0]
        code = plan_codes.get(uid, _UNATTRIBUTED) if uid is not None else _UNATTRIBUTED
        if code not in cost_buckets:
            cost_buckets[code] = {
                "plan_code": code,
                "plan_name": "Вне тарифа" if code == _UNATTRIBUTED else code,
                "users": 0,
                "ai_requests": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
            }
        bucket = cost_buckets[code]
        if uid is not None:
            bucket["users"] += 1
        bucket["ai_requests"] += int(row[1] or 0)
        bucket["total_tokens"] += int(row[2] or 0)
        bucket["cost_usd"] += float(row[3] or 0)
    cost_by_plan: list[dict[str, Any]] = []
    for bucket in cost_buckets.values():
        bucket["cost_usd"] = _round_usd(bucket["cost_usd"], 6)
        bucket["share_of_cost"] = _ratio(bucket["cost_usd"], ai_cost_usd) if ai_cost_usd else 0.0
        cost_by_plan.append(bucket)
    cost_by_plan.sort(
        key=lambda b: (0 if b["plan_code"] != _UNATTRIBUTED else 1, -b["cost_usd"], b["plan_code"])
    )

    # --- Paying share & conversion ---------------------------------------
    active_sub_users = {
        row[0]
        for row in await _safe_rows(
            db,
            select(Subscription.user_id).where(
                Subscription.status.in_(_PAID_STATUSES),
                Subscription.current_period_end > moment,
            ),
        )
        if row[0] is not None
    } & app_user_ids
    paid_subscribers = len(active_sub_users)
    paying_share = _ratio(paid_subscribers, total_users)

    any_sub_rows = await _safe_rows(db, select(Subscription.user_id).distinct())
    users_with_any_sub = {row[0] for row in any_sub_rows if row[0] in app_user_ids}
    paid_payment_rows = await _safe_rows(
        db, select(Payment.user_id).where(Payment.status == "succeeded").distinct()
    )
    paid_users_set = {row[0] for row in paid_payment_rows if row[0] in app_user_ids}
    trial_rows = await _safe_rows(
        db,
        select(Subscription.user_id)
        .where(
            (Subscription.trial_end.is_not(None)) | (Subscription.status == "trialing")
        )
        .distinct(),
    )
    trial_users_set = {row[0] for row in trial_rows if row[0] in app_user_ids}
    trial_only_users = trial_users_set - paid_users_set
    conversion = {
        "users_total": total_users,
        "users_with_any_subscription": len(users_with_any_sub),
        "users_paid": len(paid_users_set),
        "users_trial_only": len(trial_only_users),
        "users_with_trial": len(trial_users_set),
        "free_users": max(0, total_users - len(users_with_any_sub)),
        "rate_any_subscription": _ratio(len(users_with_any_sub), total_users),
        "rate_paid": _ratio(len(paid_users_set), total_users),
        "definitions": {
            "any_subscription": "Пользователи с любой non-free подпиской (включая trial и истёкшие).",
            "paid": "Пользователи с хотя бы одним succeeded-платежом (placeholder-сумма 0 считается succeeded).",
            "trial_only": "Пользователи с trial-подпиской, но без succeeded-платежа.",
        },
    }

    # --- Retention D1/D7/D30 ---------------------------------------------
    activity_dates: dict[uuid.UUID, set[date]] = {}

    def _add_activity(rows: list[Any]) -> None:
        for row in rows:
            uid, created = row[0], row[1]
            if uid is None or created is None:
                continue
            activity_dates.setdefault(uid, set()).add(ensure_utc(created).date())

    _add_activity(
        await _safe_rows(db, select(TaskAttempt.user_id, TaskAttempt.created_at))
    )
    _add_activity(
        await _safe_rows(
            db,
            select(TutorSession.user_id, TutorMessage.created_at).join(
                TutorMessage, TutorMessage.session_id == TutorSession.id
            ),
        )
    )
    _add_activity(
        await _safe_rows(
            db, select(DiagnosticSession.user_id, DiagnosticSession.created_at)
        )
    )
    retention = _retention_from_activity(users, activity_dates, moment.date())
    if all(retention[k]["eligible_users"] == 0 for k in ("d1", "d7", "d30")):
        flags.append("no_retention_cohort")
    for key in ("d1", "d7", "d30"):
        if retention[key]["eligible_users"] == 0:
            flags.append(f"no_retention_cohort_{key}")

    # --- Revenue / ARPU / ARPPU ------------------------------------------
    pay_rows = await _safe_rows(
        db,
        select(
            Payment.currency,
            Payment.status,
            func.count(Payment.id),
            func.coalesce(func.sum(Payment.amount_cents), 0),
        )
        .where(Payment.created_at >= since, Payment.created_at <= moment)
        .group_by(Payment.currency, Payment.status),
    )
    revenue_by_currency: dict[str, dict[str, Any]] = {}
    for row in pay_rows:
        currency = (row[0] or "RUB").upper()
        status = row[1] or "unknown"
        count_value = int(row[2] or 0)
        amount_value = int(row[3] or 0)
        bucket = revenue_by_currency.setdefault(
            currency,
            {
                "currency": currency,
                "succeeded_cents": 0,
                "refunded_cents": 0,
                "net_cents": 0,
                "payments_succeeded": 0,
                "payments_refunded": 0,
                "payments_failed": 0,
                "payments_pending": 0,
            },
        )
        if status == "succeeded":
            bucket["succeeded_cents"] += amount_value
            bucket["payments_succeeded"] += count_value
        elif status == "refunded":
            bucket["refunded_cents"] += amount_value
            bucket["payments_refunded"] += count_value
        elif status == "failed":
            bucket["payments_failed"] += count_value
        elif status == "pending":
            bucket["payments_pending"] += count_value
    for bucket in revenue_by_currency.values():
        bucket["net_cents"] = bucket["succeeded_cents"] - bucket["refunded_cents"]

    primary_currency = "RUB"
    for plan in plans:
        if plan.currency:
            primary_currency = str(plan.currency).upper()[:8]
            break
    if primary_currency not in revenue_by_currency and revenue_by_currency:
        primary_currency = sorted(revenue_by_currency.keys())[0]
    primary_rev = revenue_by_currency.setdefault(
        primary_currency,
        {
            "currency": primary_currency,
            "succeeded_cents": 0,
            "refunded_cents": 0,
            "net_cents": 0,
            "payments_succeeded": 0,
            "payments_refunded": 0,
            "payments_failed": 0,
            "payments_pending": 0,
        },
    )
    revenue_cents = int(primary_rev["succeeded_cents"])
    refunds_cents = int(primary_rev["refunded_cents"])
    net_revenue_cents = int(primary_rev["net_cents"])
    total_payments_in_period = int(
        await _safe_scalar(
            db,
            select(func.count(Payment.id)).where(
                Payment.created_at >= since, Payment.created_at <= moment
            ),
            0,
        )
    )
    paying_users_in_period = int(
        await _safe_scalar(
            db,
            select(func.count(func.distinct(Payment.user_id))).where(
                Payment.created_at >= since,
                Payment.created_at <= moment,
                Payment.status == "succeeded",
            ),
            0,
        )
    )
    arpu_cents = (
        int(round(net_revenue_cents / total_users)) if total_users > 0 else None
    )
    arppu_cents = (
        int(round(net_revenue_cents / paying_users_in_period))
        if paying_users_in_period > 0
        else None
    )

    # --- MRR approximation -------------------------------------------------
    mrr_rows = await _safe_rows(
        db,
        select(Subscription.plan_id).where(
            Subscription.status == "active",
            Subscription.current_period_end > moment,
        ),
    )
    mrr_by_plan: dict[str, dict[str, Any]] = {
        plan.code: {
            "plan_code": plan.code,
            "plan_name": plan.name,
            "active_subscriptions": 0,
            "priced_subscriptions": 0,
            "unpriced_subscriptions": 0,
            "monthly_equivalent_cents": 0,
        }
        for plan in plans
    }
    active_paid_count = 0
    priced_count = 0
    unpriced_count = 0
    mrr_total = 0.0
    for row in mrr_rows:
        plan = plan_by_id.get(str(row[0]))
        if plan is None:
            continue
        active_paid_count += 1
        bucket = mrr_by_plan.setdefault(
            plan.code,
            {
                "plan_code": plan.code,
                "plan_name": plan.name,
                "active_subscriptions": 0,
                "priced_subscriptions": 0,
                "unpriced_subscriptions": 0,
                "monthly_equivalent_cents": 0,
            },
        )
        bucket["active_subscriptions"] += 1
        monthly = _monthly_equivalent(plan)
        if monthly is None:
            bucket["unpriced_subscriptions"] += 1
            unpriced_count += 1
        else:
            bucket["priced_subscriptions"] += 1
            bucket["monthly_equivalent_cents"] += int(round(monthly))
            mrr_total += monthly
            priced_count += 1
    pricing_any = any(
        _monthly_equivalent(plan) is not None for plan in plans if plan.code != "free"
    )
    mrr_partial = False
    if active_paid_count == 0:
        flags.append("no_active_subscriptions")
        mrr_cents: int | None = 0 if pricing_any else None
        if not pricing_any:
            flags.append("pricing_not_configured")
    elif priced_count == 0:
        mrr_cents = None
        flags.append("pricing_not_configured")
    else:
        mrr_cents = int(round(mrr_total))
        mrr_partial = unpriced_count > 0
        if mrr_partial:
            flags.append("mrr_partial")

    # --- insufficient data flags ------------------------------------------
    if ai_requests == 0:
        flags.append("no_ai_usage")
    if total_payments_in_period == 0:
        flags.append("no_payments_in_period")
    if tutor_sessions == 0:
        flags.append("no_tutor_sessions")
    if active_users == 0:
        flags.append("no_active_users")
    if total_users == 0:
        flags.append("no_users")
    # Уникализируем, сохраняя порядок.
    flags = list(dict.fromkeys(flags))

    defs = {
        "ai_cost": "Сумма ai_usage_logs.cost_usd (=estimated_cost_usd) за окно; все провайдеры/роли/статусы.",
        "avg_cost_per_tutor_session": "AI-cost окна / число TutorSession, созданных в окне.",
        "avg_cost_per_solved_session": "AI-cost окна / число TutorSession со статусом solved, созданных в окне.",
        "avg_cost_per_active_user_month": "AI-cost окна / число активных пользователей (task_attempts ∪ tutor_messages ∪ diagnostic_sessions) * 30/days.",
        "cost_by_plan": "Текущий effective plan пользователя (own + active-родители) на момент расчёта; исторические смены не восстанавливаются.",
        "paying_share": "Пользователи с active/trialing неистёкшей подпиской / все пользователи приложения (без admin).",
        "conversion": "См. conversion.definitions; rate_any_subscription и rate_paid считаются от всех пользователей.",
        "retention": "Когорта: активность ровно в UTC-день reg_date + N; знаменатель — зарегистрированные >= N дней назад; rate=null при пустой когорте.",
        "revenue": "succeeded-платежи, созданные в окне; refunds — платежи в окне со статусом refunded; net = succeeded - refunded.",
        "arpu": "net revenue окна / все пользователи приложения.",
        "arppu": "net revenue окна / уникальные пользователи с succeeded-платежом в окне.",
        "mrr": "Сумма monthly-эквивалента (monthly price; yearly/12) по active-подпискам (trialing не входит) с неистёкшим периодом; приближение.",
        "users": "Пользователи приложения (role != admin).",
    }

    return {
        "generated_at": iso_utc(moment),
        "period_days": days_value,
        "days": days_value,
        "since": iso_utc(since),
        "until": iso_utc(moment),
        "period": {"from": iso_utc(since), "to": iso_utc(moment)},
        "currency": primary_currency,
        # AI (плоские ключи + детализация)
        "ai_requests": ai_requests,
        "ai_requests_ok": ai_ok,
        "ai_prompt_tokens": prompt_tokens,
        "ai_completion_tokens": completion_tokens,
        "ai_total_tokens": total_tokens,
        "ai_cost_usd": ai_cost_usd,
        "ai_avg_cost_per_request_usd": (
            round(ai_cost_usd / ai_requests, 6) if ai_requests > 0 else None
        ),
        "ai": {
            "requests": ai_requests,
            "requests_ok": ai_ok,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cost_usd": ai_cost_usd,
            "avg_cost_per_request_usd": (
                round(ai_cost_usd / ai_requests, 6) if ai_requests > 0 else None
            ),
            "by_provider": by_provider,
            "by_model": by_model,
        },
        # Стоимость на сессии/пользователей
        "tutor_sessions": tutor_sessions,
        "tutor_sessions_solved": tutor_sessions_solved,
        "avg_cost_per_tutor_session_usd": avg_cost_tutor_session,
        "avg_cost_per_solved_session_usd": avg_cost_solved_session,
        "active_users": active_users,
        "avg_cost_per_active_user_usd": avg_cost_active_user,
        "avg_cost_per_active_user_month_usd": avg_cost_active_user_month,
        # Алиас для fallback-потребителей (см. admin_billing._economics_fallback).
        "avg_cost_per_user_month_usd": avg_cost_active_user_month,
        "cost_by_plan": cost_by_plan,
        # Подписки/конверсия/retention
        "users_total": total_users,
        "paid_subscribers": paid_subscribers,
        "paying_share": paying_share,
        "conversion": conversion,
        "retention": retention,
        "retention_d1": retention["d1"]["rate"],
        "retention_d7": retention["d7"]["rate"],
        "retention_d30": retention["d30"]["rate"],
        # Выручка
        "revenue_cents": revenue_cents,
        "refunds_cents": refunds_cents,
        "net_revenue_cents": net_revenue_cents,
        "revenue_by_currency": revenue_by_currency,
        "payments_succeeded": int(primary_rev["payments_succeeded"]),
        "payments_refunded": int(primary_rev["payments_refunded"]),
        "payments_failed": int(primary_rev["payments_failed"]),
        "payments_pending": int(primary_rev["payments_pending"]),
        "paying_users_in_period": paying_users_in_period,
        "arpu_cents": arpu_cents,
        "arppu_cents": arppu_cents,
        # Вложенные алиасы для удобства дашборда/fallback-потребителей.
        "revenue": {
            "succeeded_cents": revenue_cents,
            "refunded_cents": refunds_cents,
            "net_cents": net_revenue_cents,
            "currency": primary_currency,
            "payments_count": int(primary_rev["payments_succeeded"]),
            "payments_refunded": int(primary_rev["payments_refunded"]),
        },
        "users": {
            "total": total_users,
            "paying": paid_subscribers,
            "paying_share": paying_share,
            "active": active_users,
            "paying_in_period": paying_users_in_period,
        },
        # MRR
        "mrr_cents": mrr_cents,
        "mrr_currency": primary_currency,
        "mrr_by_plan": list(mrr_by_plan.values()),
        "mrr_partial": mrr_partial,
        "mrr_note": "Приближение: active-подписки × monthly price (yearly/12); trial не входит.",
        # Флаги/определения
        "insufficient_data": flags,
        "definitions": defs,
    }


# ---------------------------------------------------------------------------
# CSV-экспорт
# ---------------------------------------------------------------------------
def _csv_safe(value: Any) -> Any:
    """Защита от CSV-инъекций для строк, начинающихся с = + - @."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _rows_to_csv(headers: list[str], rows: list[list[Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_csv_safe(cell) for cell in row])
    return buffer.getvalue()


async def economics_csv(
    db: AsyncSession, days: int = DEFAULT_DAYS, *, now: datetime | None = None
) -> str:
    """CSV «metric,value» с ключевыми метриками экономики (+ cost_by_plan)."""
    data = await economics(db, days=days, now=now)
    metrics: list[tuple[str, Any]] = [
        ("period_days", data["period_days"]),
        ("since", data["since"]),
        ("until", data["until"]),
        ("currency", data["currency"]),
        ("users_total", data["users_total"]),
        ("active_users", data["active_users"]),
        ("paid_subscribers", data["paid_subscribers"]),
        ("paying_share", data["paying_share"]),
        ("conversion_rate_any_subscription", data["conversion"]["rate_any_subscription"]),
        ("conversion_rate_paid", data["conversion"]["rate_paid"]),
        ("ai_requests", data["ai_requests"]),
        ("ai_requests_ok", data["ai_requests_ok"]),
        ("ai_prompt_tokens", data["ai_prompt_tokens"]),
        ("ai_completion_tokens", data["ai_completion_tokens"]),
        ("ai_total_tokens", data["ai_total_tokens"]),
        ("ai_cost_usd", data["ai_cost_usd"]),
        ("ai_avg_cost_per_request_usd", data["ai_avg_cost_per_request_usd"]),
        ("tutor_sessions", data["tutor_sessions"]),
        ("tutor_sessions_solved", data["tutor_sessions_solved"]),
        ("avg_cost_per_tutor_session_usd", data["avg_cost_per_tutor_session_usd"]),
        ("avg_cost_per_solved_session_usd", data["avg_cost_per_solved_session_usd"]),
        ("avg_cost_per_active_user_usd", data["avg_cost_per_active_user_usd"]),
        ("avg_cost_per_active_user_month_usd", data["avg_cost_per_active_user_month_usd"]),
        ("retention_d1", data["retention_d1"]),
        ("retention_d7", data["retention_d7"]),
        ("retention_d30", data["retention_d30"]),
        ("revenue_cents", data["revenue_cents"]),
        ("refunds_cents", data["refunds_cents"]),
        ("net_revenue_cents", data["net_revenue_cents"]),
        ("payments_succeeded", data["payments_succeeded"]),
        ("payments_refunded", data["payments_refunded"]),
        ("payments_failed", data["payments_failed"]),
        ("payments_pending", data["payments_pending"]),
        ("paying_users_in_period", data["paying_users_in_period"]),
        ("arpu_cents", data["arpu_cents"]),
        ("arppu_cents", data["arppu_cents"]),
        ("mrr_cents", data["mrr_cents"]),
        ("mrr_partial", data["mrr_partial"]),
        ("insufficient_data", ";".join(data["insufficient_data"])),
    ]
    for item in data["ai"]["by_provider"]:
        metrics.append((f"provider.{item['provider']}.requests", item["requests"]))
        metrics.append((f"provider.{item['provider']}.total_tokens", item["total_tokens"]))
        metrics.append((f"provider.{item['provider']}.cost_usd", item["cost_usd"]))
    for item in data["cost_by_plan"]:
        metrics.append((f"plan.{item['plan_code']}.ai_requests", item["ai_requests"]))
        metrics.append((f"plan.{item['plan_code']}.total_tokens", item["total_tokens"]))
        metrics.append((f"plan.{item['plan_code']}.cost_usd", item["cost_usd"]))
    for bucket in data["revenue_by_currency"].values():
        code = bucket["currency"]
        metrics.append((f"revenue.{code}.succeeded_cents", bucket["succeeded_cents"]))
        metrics.append((f"revenue.{code}.refunded_cents", bucket["refunded_cents"]))
        metrics.append((f"revenue.{code}.net_cents", bucket["net_cents"]))
    return _rows_to_csv(["metric", "value"], [[key, value] for key, value in metrics])


async def payments_csv(db: AsyncSession, *, limit: int = 1000) -> str:
    """CSV платежей (админ-экспорт; без данных карт)."""
    from app.services.billing.service import payment_to_dict

    rows, _total = await _payment_rows(db, limit=limit)
    headers = [
        "id",
        "user_id",
        "subscription_id",
        "provider",
        "provider_payment_id",
        "amount_cents",
        "currency",
        "status",
        "period_start",
        "period_end",
        "created_at",
    ]
    data_rows: list[list[Any]] = []
    for payment in rows:
        item = payment_to_dict(payment)
        data_rows.append([item.get(key) for key in headers])
    return _rows_to_csv(headers, data_rows)


async def _payment_rows(db: AsyncSession, *, limit: int = 1000) -> tuple[list[Any], int]:
    from app.services.billing.service import list_payment_rows_admin

    return await list_payment_rows_admin(db, limit=limit)


async def users_csv(db: AsyncSession, *, now: datetime | None = None) -> str:
    """CSV пользователей с текущим effective plan (админ-экспорт; содержит PII)."""
    moment = _now(now)
    users = await _app_users(db)
    plans = await list_plans(db, include_inactive=True)
    codes = await _effective_plan_codes(db, plans, moment, {row.id for row in users})
    headers = ["id", "email", "display_name", "role", "is_active", "created_at", "effective_plan"]
    rows: list[list[Any]] = []
    user_rows = await _safe_rows(
        db, select(User.id, User.email, User.display_name, User.role, User.is_active, User.created_at)
    )
    for row in user_rows:
        if (row.role or "") == "admin":
            continue
        rows.append(
            [
                str(row.id),
                row.email,
                row.display_name,
                row.role,
                bool(row.is_active),
                iso_utc(row.created_at),
                codes.get(row.id, "free"),
            ]
        )
    return _rows_to_csv(headers, rows)


async def tickets_csv(db: AsyncSession, *, limit: int = 5000) -> str:
    """CSV обращений поддержки (админ-экспорт)."""
    headers = [
        "id",
        "ticket_number",
        "user_id",
        "category",
        "subject",
        "status",
        "priority",
        "created_at",
        "last_message_at",
        "closed_at",
    ]
    rows = await _safe_rows(
        db,
        select(
            SupportTicket.id,
            SupportTicket.ticket_number,
            SupportTicket.user_id,
            SupportTicket.category,
            SupportTicket.subject,
            SupportTicket.status,
            SupportTicket.priority,
            SupportTicket.created_at,
            SupportTicket.last_message_at,
            SupportTicket.closed_at,
        )
        .order_by(SupportTicket.created_at.desc())
        .limit(max(1, min(int(limit), 20000))),
    )
    data_rows: list[list[Any]] = []
    for row in rows:
        data_rows.append(
            [
                str(row[0]),
                row[1],
                str(row[2]) if row[2] is not None else "",
                row[3],
                row[4],
                row[5],
                row[6],
                iso_utc(row[7]),
                iso_utc(row[8]),
                iso_utc(row[9]),
            ]
        )
    return _rows_to_csv(headers, data_rows)


async def export_dataset(
    db: AsyncSession, dataset: str, days: int = DEFAULT_DAYS, *, now: datetime | None = None
) -> str:
    """CSV для ``GET /admin/analytics/export?dataset=...``."""
    name = str(dataset or "").strip().lower()
    if name == "economics":
        return await economics_csv(db, days=days, now=now)
    if name == "payments":
        return await payments_csv(db, limit=5000)
    if name == "users":
        return await users_csv(db, now=now)
    if name == "tickets":
        return await tickets_csv(db)
    raise BillingError(
        "validation_error",
        "Неизвестный набор данных для экспорта.",
        422,
        details=[{"field": "dataset", "message": "Допустимо: economics, users, tickets, payments."}],
    )


__all__ = [
    "DEFAULT_DAYS",
    "MAX_DAYS",
    "economics",
    "economics_csv",
    "export_dataset",
    "overview",
    "payments_csv",
    "tickets_csv",
    "users_csv",
]
