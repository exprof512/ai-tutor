"""Права доступа (entitlements) и квоты: effective plan, usage, atomic consume.

Ключевые правила (EXTENSION_SPEC §2.4):

* **Effective plan** — максимальный по рангу (free < pro < family) среди
  собственной активной/пробной подписки пользователя и активных/пробных
  подписок родителей, с которыми пользователь связан ``parent_student_links.status='active'``.
  Источник истины — подписка + актуальная строка тарифа; ``user_entitlements`` —
  только снимок/история (и необязательные override-ы).
* Для лимита ``max_children`` учитывается **только собственный план** родителя
  (ребёнок не «наследует» право заводить детей).
* Квоты: ``ai_messages`` (день+месяц), ``diagnostics`` (месяц),
  ``catalog_attempts`` (день). Счётчики — ``usage_counters`` по UTC-периодам;
  списание атомарное (conditional UPDATE / INSERT). При превышении — 402
  ``quota_exceeded`` с ``details``-объектом.
* Бюджет на AI: сумма ``ai_usage_logs.cost_usd`` за сегодняшний UTC-день против
  ``limits['ai_cost_per_day_usd']``; при превышении — 402 ``cost_limit_reached``.
* ``history_days``: более старые записи недоступны — 402 ``history_expired``
  (список обрезается вызывающим кодом, см. ``history_cutoff``).

Два способа вызова: ``EntitlementService(db).method(user_id, ...)`` и
модульные функции ``await consume(db, user_id, "diagnostics")`` и т.п.
``consume``/``refund_usage`` делают ``flush``, но **не** ``commit`` — транзакцией
управляет вызывающий код (важно для «не списывать квоту за неуспешный AI-вызов»).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import AiUsageLog, Subscription, SubscriptionPlan, UsageCounter, UserEntitlement

try:  # family-модели могут отсутствовать в ранней сборке — не падаем
    from app.models import ParentStudentLink
except ImportError:  # pragma: no cover - defensive
    ParentStudentLink = None  # type: ignore[assignment,misc]

from app.services.billing.errors import BillingError
from app.services.billing.plans import (
    PLAN_LIMIT_KEYS,
    get_plan_map,
    load_plans_content,
    plan_rank,
    plan_uuid,
)
from app.services.billing.timeutils import (
    day_start,
    ensure_utc,
    iso_utc,
    period_resets_at,
    period_start_date,
)

UTC = timezone.utc

# Статусы подписки, дающие права (при condition current_period_end > now).
ACTIVE_SUBSCRIPTION_STATUSES: tuple[str, ...] = ("active", "trialing")

# metric → ((period, limit_key), ...). Для ai_messages проверяются оба лимита.
METRIC_SPECS: dict[str, tuple[tuple[str, str], ...]] = {
    "ai_messages": (("day", "ai_messages_per_day"), ("month", "ai_messages_per_month")),
    "diagnostics": (("month", "diagnostics_per_month"),),
    "catalog_attempts": (("day", "catalog_attempts_per_day"),),
}
USAGE_METRICS: tuple[str, ...] = tuple(METRIC_SPECS)
METRIC_LABELS: dict[str, str] = {
    # Родительный падеж: «лимит AI-сообщений», «лимит диагностик», «лимит попыток».
    "ai_messages": "AI-сообщений",
    "diagnostics": "диагностик",
    "catalog_attempts": "попыток в каталоге",
}
_PERIOD_LABELS: dict[str, str] = {"day": "дневной", "month": "месячный", "history": "история"}


# ---------------------------------------------------------------------------
# Effective plan
# ---------------------------------------------------------------------------
@dataclass
class EffectivePlan:
    """Итоговый тариф пользователя и его права."""

    code: str
    name: str
    description: str
    rank: int
    source: str  # "free" | "own" | "family"
    plan: SubscriptionPlan | None
    subscription: Subscription | None  # собственный sub ИЛИ sub родителя (source="family")
    features: dict[str, Any]
    limits: dict[str, Any]
    own_plan_code: str = "free"
    own_plan: SubscriptionPlan | None = None
    own_subscription: Subscription | None = None
    own_limits: dict[str, Any] = field(default_factory=dict)
    own_features: dict[str, Any] = field(default_factory=dict)
    subscription_owner_user_id: uuid.UUID | None = None

    def summary(self) -> dict[str, Any]:
        """Краткое представление для API (``effective_plan``)."""
        return {
            "code": self.code,
            "name": self.name,
            "description": self.description,
            "source": self.source,
            "rank": self.rank,
        }


# ---------------------------------------------------------------------------
# Ошибки квот / истории
# ---------------------------------------------------------------------------
def _billing_enabled() -> bool:
    """Включена ли монетизация (Release 1.0 — выключена)."""
    try:
        return bool(get_settings().billing_enabled)
    except Exception:  # pragma: no cover - защита от неинициализированных настроек в unit-тестах
        return True


def _quota_message(metric: str, period: str, used: int, limit: int, resets_at: datetime) -> str:
    label = METRIC_LABELS.get(metric, metric)
    period_label = _PERIOD_LABELS.get(period, period)
    reset_text = ensure_utc(resets_at).strftime("%d.%m.%Y %H:%M UTC")
    tail = "Оформите Pro или «Семейный», чтобы продолжить." if _billing_enabled() else "Повтори попытку после обновления лимита."
    return (
        f"{period_label.capitalize()} лимит «{label}» исчерпан ({used} из {limit}). "
        f"Лимит обновится {reset_text}. {tail}"
    )


def quota_exceeded(
    metric: str,
    limit: int,
    period: str,
    used: int,
    resets_at: datetime,
    *,
    plan_code: str | None = None,
) -> BillingError:
    """402 ``quota_exceeded`` с details-объектом по EXTENSION_SPEC §2.4."""
    message = _quota_message(metric, period, used, limit, resets_at)
    details: dict[str, Any] = {
        "metric": metric,
        "limit": int(limit),
        "period": period,
        "used": int(used),
        "resets_at": iso_utc(resets_at),
        "upgrade_required": _billing_enabled(),
        "message": message,
    }
    if plan_code:
        details["plan_code"] = plan_code
    return BillingError("quota_exceeded", message, 402, details=details)


def cost_limit_reached(
    limit: Decimal,
    used: Decimal,
    resets_at: datetime,
    *,
    plan_code: str | None = None,
) -> BillingError:
    """402 ``cost_limit_reached``: дневной бюджет на AI исчерпан."""
    reset_text = ensure_utc(resets_at).strftime("%d.%m.%Y %H:%M UTC")
    used_text = f"{float(used):.2f}"
    limit_text = f"{float(limit):.2f}"
    tail = "Оформите Pro или «Семейный», чтобы продолжить." if _billing_enabled() else "Повтори попытку после обновления лимита."
    message = (
        f"Дневной лимит расходов на ИИ исчерпан ({used_text} из {limit_text} USD). "
        f"Он обновится {reset_text}. {tail}"
    )
    details: dict[str, Any] = {
        "metric": "ai_cost_per_day_usd",
        "limit": float(limit),
        "period": "day",
        "used": float(round(used, 6)),
        "resets_at": iso_utc(resets_at),
        "upgrade_required": _billing_enabled(),
        "message": message,
    }
    if plan_code:
        details["plan_code"] = plan_code
    return BillingError("cost_limit_reached", message, 402, details=details)


def history_expired(
    history_days: int | None, cutoff: datetime, record_at: datetime
) -> BillingError:
    """402 ``history_expired``: запись старше доступного периода истории."""
    days = int(history_days) if history_days is not None else 0
    message = (
        f"Запись старше доступного периода истории ({days} дн.). "
        + ("Оформите Pro или «Семейный», чтобы увеличить период истории." if _billing_enabled() else "Период истории ограничен настройками сервиса.")
    )
    details: dict[str, Any] = {
        "metric": "history_days",
        "limit": days,
        "period": "history",
        "resets_at": None,
        "upgrade_required": _billing_enabled(),
        "message": message,
        "history_days": days,
        "cutoff": iso_utc(cutoff),
        "record_date": iso_utc(record_at),
    }
    return BillingError("history_expired", message, 402, details=details)


# ---------------------------------------------------------------------------
# Вспомогательное: fallback FREE, выбор подписки, overrides
# ---------------------------------------------------------------------------
_FALLBACK_FREE_LIMITS = {
    "ai_messages_per_day": 15,
    "ai_messages_per_month": 150,
    "diagnostics_per_month": 1,
    "catalog_attempts_per_day": 10,
    "max_children": 1,
    "history_days": 7,
    "max_subjects": 1,
    "ai_cost_per_day_usd": 0.05,
}
_FALLBACK_FREE_FEATURES = {
    "advanced_analytics": False,
    "priority_support": False,
    "family_reports": False,
    "all_subjects": False,
    "full_ai_tutor": False,
}


@lru_cache(maxsize=1)
def _fallback_free_plan() -> SubscriptionPlan:
    """Синтетический FREE-тариф из content/plans.json (если БД ещё не засеяна).

    Нужен только для безопасного fallback: квоты FREE продолжают работать даже
    без строк в ``subscription_plans``. Не добавляется в сессию.
    """
    try:
        data = load_plans_content()
        raw = next(p for p in data["plans"] if p.get("code") == "free")
        return SubscriptionPlan(
            id=plan_uuid("free"),
            code="free",
            name=str(raw.get("name") or "Бесплатный")[:80],
            description=str(raw.get("description") or ""),
            sort_order=int(raw.get("sort_order", 0) or 0),
            is_active=True,
            currency=str(raw.get("currency") or "RUB")[:8],
            price_monthly_cents=raw.get("price_monthly_cents"),
            price_yearly_cents=raw.get("price_yearly_cents"),
            trial_days=int(raw.get("trial_days", 0) or 0),
            features=dict(raw.get("features") or _FALLBACK_FREE_FEATURES),
            limits=dict(raw.get("limits") or _FALLBACK_FREE_LIMITS),
            region_prices=raw.get("region_prices"),
            google_play_product_monthly=None,
            google_play_product_yearly=None,
            is_placeholder_pricing=True,
        )
    except Exception:  # noqa: BLE001 - fallback не должен ломать запрос
        return SubscriptionPlan(
            id=plan_uuid("free"),
            code="free",
            name="Бесплатный",
            description="",
            sort_order=0,
            is_active=True,
            currency="RUB",
            price_monthly_cents=None,
            price_yearly_cents=None,
            trial_days=0,
            features=dict(_FALLBACK_FREE_FEATURES),
            limits=dict(_FALLBACK_FREE_LIMITS),
            region_prices=None,
            google_play_product_monthly=None,
            google_play_product_yearly=None,
            is_placeholder_pricing=True,
        )


def _to_decimal(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _cost_column() -> Any:
    """Колонка стоимости AI: ``cost_usd`` (synonym) → ``estimated_cost_usd``."""
    column = getattr(AiUsageLog, "cost_usd", None)
    return column if column is not None else AiUsageLog.estimated_cost_usd


async def _load_plan_map(session: AsyncSession) -> dict[str, SubscriptionPlan]:
    plan_map = await get_plan_map(session)
    if "free" not in plan_map:
        plan_map["free"] = _fallback_free_plan()
    return plan_map


def _pick_best_subscription(
    subs: list[Subscription], plan_map: dict[str, SubscriptionPlan], by_id: dict[str, SubscriptionPlan]
) -> Subscription | None:
    """Выбрать подписку с максимальным рангом плана (при равенстве — более позднюю)."""
    best: Subscription | None = None
    best_key: tuple[int, datetime] | None = None
    for sub in subs:
        plan = by_id.get(str(sub.plan_id)) or plan_map.get(getattr(getattr(sub, "plan", None), "code", ""), None)
        rank = plan_rank(plan) if plan is not None else 0
        end = ensure_utc(sub.current_period_end)
        key = (rank, end)
        if best_key is None or key > best_key:
            best, best_key = sub, key
    return best


# ---------------------------------------------------------------------------
# Сервис
# ---------------------------------------------------------------------------
class EntitlementService:
    """Расчёт effective plan, квот, истории и AI-бюджета."""

    def __init__(self, db: AsyncSession | None = None) -> None:
        self._db = db

    def _session(self, db: AsyncSession | None) -> AsyncSession:
        session = db if db is not None else self._db
        if session is None:
            raise RuntimeError("EntitlementService требует AsyncSession (db=... или EntitlementService(db)).")
        return session

    # --- effective plan ---------------------------------------------------
    async def _active_subs(
        self, session: AsyncSession, user_ids: list[uuid.UUID], moment: datetime
    ) -> list[Subscription]:
        if not user_ids:
            return []
        stmt = select(Subscription).where(
            Subscription.user_id.in_(user_ids),
            Subscription.status.in_(ACTIVE_SUBSCRIPTION_STATUSES),
            Subscription.current_period_end > moment,
        )
        return list((await session.scalars(stmt)).all())

    async def _parent_ids(self, session: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
        """Активные родители ученика (только status='active'). Нет таблицы — пусто."""
        if ParentStudentLink is None:
            return []
        try:
            async with session.begin_nested():
                rows = (
                    await session.scalars(
                        select(ParentStudentLink.parent_user_id).where(
                            ParentStudentLink.student_user_id == user_id,
                            ParentStudentLink.status == "active",
                        )
                    )
                ).all()
            return [pid for pid in rows if pid is not None and pid != user_id]
        except SQLAlchemyError:
            return []

    async def _apply_overrides(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        eff: EffectivePlan,
        moment: datetime,
    ) -> EffectivePlan:
        """Применить features_override/limits_override активного снимка (если есть)."""
        try:
            row = await session.scalar(
                select(UserEntitlement)
                .where(
                    UserEntitlement.user_id == user_id,
                    UserEntitlement.is_active.is_(True),
                    UserEntitlement.plan_code == eff.code,
                    UserEntitlement.valid_from <= moment,
                    or_(UserEntitlement.valid_until.is_(None), UserEntitlement.valid_until > moment),
                )
                .order_by(UserEntitlement.valid_from.desc(), UserEntitlement.created_at.desc())
                .limit(1)
            )
        except SQLAlchemyError:
            return eff
        if row is None:
            return eff
        if isinstance(row.features_override, dict):
            eff.features.update(row.features_override)
        if isinstance(row.limits_override, dict):
            eff.limits.update(row.limits_override)
        return eff

    async def _resolve(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        moment: datetime,
        *,
        include_parents: bool,
    ) -> EffectivePlan:
        plan_map = await _load_plan_map(session)
        by_id: dict[str, SubscriptionPlan] = {str(plan.id): plan for plan in plan_map.values()}
        free_plan = plan_map["free"]
        settings = get_settings()
        if not settings.billing_enabled:
            # Release 1.0: все пользователи получают бесплатный доступ с
            # управляемыми backend-лимитами; активные подписки/overrides не влияют.
            features = dict(free_plan.features or {})
            features.update(
                {
                    "full_ai_tutor": True,
                    "advanced_analytics": True,
                    "priority_support": True,
                    "family_reports": True,
                    "all_subjects": False,
                }
            )
            limits = dict(free_plan.limits or {})
            limits.update(
                {
                    "ai_messages_per_day": settings.free_ai_messages_per_day,
                    "ai_messages_per_month": settings.free_ai_messages_per_month,
                    "diagnostics_per_month": settings.free_diagnostics_per_month,
                    "catalog_attempts_per_day": settings.free_catalog_attempts_per_day,
                    "max_children": settings.free_max_children,
                    "history_days": settings.free_history_days,
                    "max_subjects": 1,
                    "ai_cost_per_day_usd": settings.free_ai_cost_per_day_usd,
                }
            )
            return EffectivePlan(
                code="free",
                name="Бесплатный",
                description="Бесплатный доступ «ЭкзамТьютор»: все учебные функции и прозрачные лимиты ИИ.",
                rank=0,
                source="free",
                plan=free_plan,
                subscription=None,
                features=features,
                limits=limits,
                own_plan_code="free",
                own_plan=free_plan,
                own_subscription=None,
                own_limits=dict(limits),
                own_features=dict(features),
            )

        own_subs = await self._active_subs(session, [user_id], moment)
        own_sub = _pick_best_subscription(own_subs, plan_map, by_id)
        own_plan = free_plan
        if own_sub is not None:
            own_plan = by_id.get(str(own_sub.plan_id)) or free_plan
        own_limits_raw = dict(own_plan.limits or {})
        own_features_raw = dict(own_plan.features or {})
        free_limits_raw = dict(free_plan.limits or {})

        # Базовая эффективная подписка — собственная (или free).
        best_plan = own_plan
        best_sub: Subscription | None = own_sub
        best_source = "own" if own_sub is not None else "free"
        best_rank = plan_rank(own_plan) if own_sub is not None else 0
        best_owner: uuid.UUID | None = user_id if own_sub is not None else None

        if include_parents:
            parent_ids = await self._parent_ids(session, user_id)
            parent_subs = await self._active_subs(session, parent_ids, moment)
            # Сортируем по рангу/дате; при равном ранге с own остаётся own.
            for parent_sub in sorted(
                parent_subs, key=lambda s: (plan_rank(by_id.get(str(s.plan_id), free_plan)), ensure_utc(s.current_period_end))
            ):
                parent_plan = by_id.get(str(parent_sub.plan_id)) or free_plan
                parent_rank = plan_rank(parent_plan)
                if parent_rank > best_rank:
                    best_rank = parent_rank
                    best_plan = parent_plan
                    best_sub = parent_sub
                    best_source = "family"
                    best_owner = parent_sub.user_id

        features = dict(best_plan.features or {})
        limits = dict(best_plan.limits or {})
        # max_children: только собственный план (для free — free-лимит).
        own_max_children = own_limits_raw.get("max_children", free_limits_raw.get("max_children", 1))
        if own_max_children is not None:
            limits["max_children"] = own_max_children

        eff = EffectivePlan(
            code=best_plan.code,
            name=best_plan.name,
            description=best_plan.description or "",
            rank=best_rank if best_sub is not None else 0,
            source=best_source,
            plan=best_plan,
            subscription=best_sub,
            features=features,
            limits=limits,
            own_plan_code=own_plan.code,
            own_plan=own_plan,
            own_subscription=own_sub,
            own_limits=own_limits_raw,
            own_features=own_features_raw,
            subscription_owner_user_id=best_owner,
        )
        return await self._apply_overrides(session, user_id, eff, moment)

    async def get_effective_plan(
        self,
        user_id: uuid.UUID,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> EffectivePlan:
        """Эффективный тариф: max(own, активные родители) по рангу free<pro<family."""
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        return await self._resolve(session, user_id, moment, include_parents=True)

    async def get_own_entitlements(
        self,
        user_id: uuid.UUID,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> EffectivePlan:
        """Только собственный тариф пользователя (без преимуществ родителей).

        Полезно для ``max_children`` (учитывается только план самого родителя).
        """
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        return await self._resolve(session, user_id, moment, include_parents=False)

    async def get_entitlements(
        self,
        user_id: uuid.UUID,
        *,
        db: AsyncSession | None = None,
        include_usage: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Сводка прав: effective plan, source, features, limits, subscription, usage."""
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        eff = await self.get_effective_plan(user_id, db=session, now=moment)
        usage = await self.get_usage(user_id, db=session, now=moment) if include_usage else None
        return {
            "effective_plan": eff.summary(),
            "source": eff.source,
            "features": eff.features,
            "limits": eff.limits,
            "subscription": eff.subscription,
            "own_subscription": eff.own_subscription,
            "usage": usage,
            "plan_code": eff.code,
            "plan_name": eff.name,
        }

    async def get_active_subscription(
        self,
        user_id: uuid.UUID,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> Subscription | None:
        """Собственная активная/пробная подписка (не истёкшая), иначе None."""
        if not get_settings().billing_enabled:
            return None
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        plan_map = await _load_plan_map(session)
        by_id = {str(plan.id): plan for plan in plan_map.values()}
        subs = await self._active_subs(session, [user_id], moment)
        return _pick_best_subscription(subs, plan_map, by_id)

    async def check_feature(
        self,
        user_id: uuid.UUID,
        feature: str,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Включён ли признак тарифа (``features[feature]``); неизвестный → False."""
        eff = await self.get_effective_plan(user_id, db=db, now=now)
        return bool(eff.features.get(feature, False))

    # --- usage -------------------------------------------------------------
    async def get_usage(
        self,
        user_id: uuid.UUID,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Текущее использование и лимиты по метрикам (UTC-день/месяц).

        ``ai_messages`` — основная запись = дневной лимит; месячная пара — в ``month``.
        Дополнительно ``ai_cost_usd`` — сегодняшние расходы на AI.
        """
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        eff = await self.get_effective_plan(user_id, db=session, now=moment)

        day_date = period_start_date("day", moment)
        month_date = period_start_date("month", moment)
        day_resets = period_resets_at("day", moment)
        month_resets = period_resets_at("month", moment)
        day_iso = iso_utc(day_resets)
        month_iso = iso_utc(month_resets)

        rows = (
            await session.scalars(
                select(UsageCounter).where(
                    UsageCounter.user_id == user_id,
                    UsageCounter.period_start.in_([day_date, month_date]),
                )
            )
        ).all()
        counters: dict[tuple[str, str, date], int] = {
            (row.metric, row.period, row.period_start): int(row.used or 0) for row in rows
        }

        def used(metric: str, period: str) -> int:
            start = day_date if period == "day" else month_date
            return counters.get((metric, period, start), 0)

        def _pair(metric: str, period: str, limit_key: str) -> dict[str, Any]:
            limit = _as_int(eff.limits.get(limit_key))
            current = used(metric, period)
            resets = day_iso if period == "day" else month_iso
            return {
                "used": current,
                "limit": limit,
                "period": period,
                "resets_at": resets,
                "remaining": (max(0, limit - current) if limit is not None else None),
            }

        ai_day = _pair("ai_messages", "day", "ai_messages_per_day")
        ai_month = _pair("ai_messages", "month", "ai_messages_per_month")
        ai_day["month"] = ai_month

        cost_used = await get_today_ai_cost_usd(session, user_id, now=moment)
        raw_cost_limit = eff.limits.get("ai_cost_per_day_usd")
        cost_limit = _as_float(raw_cost_limit)
        usage: dict[str, Any] = {
            "ai_messages": ai_day,
            "diagnostics": _pair("diagnostics", "month", "diagnostics_per_month"),
            "catalog_attempts": _pair("catalog_attempts", "day", "catalog_attempts_per_day"),
            "ai_cost_usd": {
                "used": float(round(cost_used, 6)),
                "limit": cost_limit,
                "period": "day",
                "resets_at": day_iso,
                "remaining": (
                    max(0.0, round(cost_limit - float(cost_used), 6)) if cost_limit is not None else None
                ),
                "metric": "ai_cost_per_day_usd",
            },
        }
        return usage

    # --- atomic consume / refund ------------------------------------------
    async def consume(
        self,
        user_id: uuid.UUID,
        metric: str,
        amount: int = 1,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Атомарно списать ``amount`` единиц метрики; 402 при превышении.

        Только ``flush`` (без commit): транзакция остаётся за вызывающим кодом.
        При ошибке после списания квота компенсируется до raise.
        """
        session = self._session(db)
        if metric not in METRIC_SPECS:
            raise BillingError(
                "unknown_metric",
                f"Неизвестная метрика квоты: {metric}. Допустимо: {', '.join(USAGE_METRICS)}.",
                400,
            )
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise BillingError("bad_request", "amount должен быть целым неотрицательным числом.", 400)
        if amount < 0:
            raise BillingError("bad_request", "amount не может быть отрицательным.", 400)
        moment = ensure_utc(now) if now is not None else utcnow()
        if amount == 0:
            return await self.get_usage(user_id, db=session, now=moment)

        eff = await self.get_effective_plan(user_id, db=session, now=moment)
        targets: list[dict[str, Any]] = []
        for period, limit_key in METRIC_SPECS[metric]:
            targets.append(
                {
                    "period": period,
                    "limit": _as_int(eff.limits.get(limit_key)),
                    "start": period_start_date(period, moment),
                    "resets_at": period_resets_at(period, moment),
                }
            )

        rows = (
            await session.scalars(
                select(UsageCounter).where(
                    UsageCounter.user_id == user_id,
                    UsageCounter.metric == metric,
                    UsageCounter.period_start.in_([t["start"] for t in targets]),
                )
            )
        ).all()
        current = {(row.period, row.period_start): int(row.used or 0) for row in rows}

        # Предпроверка (для точного сообщения); гонка закрывается conditional UPDATE.
        for target in targets:
            used_before = current.get((target["period"], target["start"]), 0)
            limit = target["limit"]
            if limit is not None and used_before + amount > limit:
                raise quota_exceeded(
                    metric,
                    limit,
                    target["period"],
                    used_before,
                    target["resets_at"],
                    plan_code=eff.code,
                )

        applied: list[dict[str, Any]] = []
        for target in targets:
            ok, used_now = await _increment_counter(
                session,
                user_id=user_id,
                metric=metric,
                period=target["period"],
                start_date=target["start"],
                amount=amount,
                limit=target["limit"],
                now=moment,
            )
            if not ok:
                # Компенсируем уже применённые периоды (например, день списали, месяц — нет).
                for done in applied:
                    await _decrement_counter(
                        session,
                        user_id=user_id,
                        metric=metric,
                        period=done["period"],
                        start_date=done["start"],
                        amount=amount,
                        now=moment,
                    )
                await session.flush()
                limit = target["limit"]
                raise quota_exceeded(
                    metric,
                    limit if limit is not None else (used_now + amount),
                    target["period"],
                    used_now,
                    target["resets_at"],
                    plan_code=eff.code,
                )
            applied.append(target)

        await session.flush()
        return await self.get_usage(user_id, db=session, now=moment)

    async def refund_usage(
        self,
        user_id: uuid.UUID,
        metric: str,
        amount: int = 1,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Вернуть ``amount`` единиц метрики (например, AI-вызов не удался).

        Уменьшает текущие дневной и месячный счётчики (не ниже нуля), ``flush``
        без commit. Безопасно вызывать, даже если счётчик не найден.
        """
        session = self._session(db)
        if metric not in METRIC_SPECS:
            raise BillingError(
                "unknown_metric",
                f"Неизвестная метрика квоты: {metric}. Допустимо: {', '.join(USAGE_METRICS)}.",
                400,
            )
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise BillingError("bad_request", "amount должен быть целым неотрицательным числом.", 400)
        moment = ensure_utc(now) if now is not None else utcnow()
        if amount == 0:
            return await self.get_usage(user_id, db=session, now=moment)
        for period, _limit_key in METRIC_SPECS[metric]:
            await _decrement_counter(
                session,
                user_id=user_id,
                metric=metric,
                period=period,
                start_date=period_start_date(period, moment),
                amount=amount,
                now=moment,
            )
        await session.flush()
        return await self.get_usage(user_id, db=session, now=moment)

    # Псевдонимы для удобства интеграции.
    release_usage = refund_usage
    release = refund_usage

    # --- history -----------------------------------------------------------
    async def history_cutoff(
        self,
        user_id: uuid.UUID,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> datetime | None:
        """Минимальная доступная дата записи (now - history_days) или None."""
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        eff = await self.get_effective_plan(user_id, db=session, now=moment)
        days = _as_int(eff.limits.get("history_days"))
        if days is None:
            return None
        return moment - timedelta(days=days)

    async def is_history_allowed(
        self,
        user_id: uuid.UUID,
        created_at: datetime | date,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Не-raising проверка: доступна ли запись по лимиту history_days."""
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        eff = await self.get_effective_plan(user_id, db=session, now=moment)
        cutoff = _cutoff_for(eff, moment)
        if cutoff is None:
            return True
        return _record_moment(created_at) >= cutoff

    async def check_history_access(
        self,
        user_id: uuid.UUID,
        created_at: datetime | date,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Проверить доступ к записи; 402 ``history_expired``, если она старше лимита."""
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        eff = await self.get_effective_plan(user_id, db=session, now=moment)
        cutoff = _cutoff_for(eff, moment)
        if cutoff is None:
            return True
        when = _record_moment(created_at)
        if when < cutoff:
            raise history_expired(_as_int(eff.limits.get("history_days")), cutoff, when)
        return True

    # --- AI cost budget ----------------------------------------------------
    async def check_cost_budget(
        self,
        user_id: uuid.UUID,
        *,
        db: AsyncSession | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Проверить дневной бюджет AI; 402 ``cost_limit_reached`` при исчерпании.

        Возвращает ``{allowed, used, limit, remaining, period, resets_at}`` при OK.
        Лимит ``None`` = без ограничения (бюджет не проверяется).
        """
        session = self._session(db)
        moment = ensure_utc(now) if now is not None else utcnow()
        eff = await self.get_effective_plan(user_id, db=session, now=moment)
        resets = period_resets_at("day", moment)
        used = await get_today_ai_cost_usd(session, user_id, now=moment)
        raw_limit = eff.limits.get("ai_cost_per_day_usd")
        if raw_limit is None:
            return {
                "allowed": True,
                "metric": "ai_cost_per_day_usd",
                "used": float(round(used, 6)),
                "limit": None,
                "remaining": None,
                "period": "day",
                "resets_at": iso_utc(resets),
                "plan_code": eff.code,
            }
        limit = _to_decimal(raw_limit)
        if used >= limit:
            raise cost_limit_reached(limit, used, resets, plan_code=eff.code)
        return {
            "allowed": True,
            "metric": "ai_cost_per_day_usd",
            "used": float(round(used, 6)),
            "limit": float(limit),
            "remaining": float(round(limit - used, 6)),
            "period": "day",
            "resets_at": iso_utc(resets),
            "plan_code": eff.code,
        }


# ---------------------------------------------------------------------------
# Низкоуровневые атомарные операции со счётчиками
# ---------------------------------------------------------------------------
def _counter_conditions(
    user_id: uuid.UUID, metric: str, period: str, start_date: date
) -> list[Any]:
    return [
        UsageCounter.user_id == user_id,
        UsageCounter.metric == metric,
        UsageCounter.period == period,
        UsageCounter.period_start == start_date,
    ]


async def _increment_counter(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    metric: str,
    period: str,
    start_date: date,
    amount: int,
    limit: int | None,
    now: datetime,
) -> tuple[bool, int]:
    """Атомарно увеличить счётчик, не превышая limit.

    Возвращает ``(True, used_after)`` при успехе (used_after = -1), либо
    ``(False, used_before)`` при исчерпании лимита. Стратегия:
    1) conditional UPDATE ``used + amount <= limit`` (атомарно в БД);
    2) если строки нет — INSERT (в savepoint; при гонке — повторный UPDATE);
    3) если не вышло — читаем фактическое used для сообщения.
    """
    conditions = _counter_conditions(user_id, metric, period, start_date)
    stmt = update(UsageCounter).where(*conditions)
    if limit is not None:
        stmt = stmt.where(UsageCounter.used + amount <= limit)
    stmt = stmt.values(used=UsageCounter.used + amount, updated_at=now)
    result = await db.execute(stmt)
    if result.rowcount and result.rowcount > 0:
        return True, -1

    # Строки ещё нет (или конкурентный апдейт не прошёл) — пробуем вставить.
    if limit is None or amount <= limit:
        inserted = False
        try:
            async with db.begin_nested():
                db.add(
                    UsageCounter(
                        user_id=user_id,
                        metric=metric,
                        period=period,
                        period_start=start_date,
                        used=amount,
                        updated_at=now,
                    )
                )
                await db.flush()
            inserted = True
        except IntegrityError:
            inserted = False  # строку вставил конкурент — повторим UPDATE
        if inserted:
            return True, -1
        result = await db.execute(stmt)
        if result.rowcount and result.rowcount > 0:
            return True, -1

    used_before = await db.scalar(select(UsageCounter.used).where(*conditions))
    return False, int(used_before or 0)


async def _decrement_counter(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    metric: str,
    period: str,
    start_date: date,
    amount: int,
    now: datetime,
) -> None:
    """Уменьшить счётчик (с прижатием к нулю); отсутствие строки — no-op."""
    conditions = _counter_conditions(user_id, metric, period, start_date)
    stmt = (
        update(UsageCounter)
        .where(*conditions, UsageCounter.used > 0)
        .values(
            used=case(
                (UsageCounter.used > amount, UsageCounter.used - amount),
                else_=0,
            ),
            updated_at=now,
        )
    )
    await db.execute(stmt)


async def _fetch_counters(
    db: AsyncSession, user_id: uuid.UUID, dates: list[date]
) -> dict[tuple[str, str, date], int]:
    rows = (
        await db.scalars(
            select(UsageCounter).where(
                UsageCounter.user_id == user_id,
                UsageCounter.period_start.in_(list(set(dates))),
            )
        )
    ).all()
    return {(row.metric, row.period, row.period_start): int(row.used or 0) for row in rows}


# ---------------------------------------------------------------------------
# AI cost (today, USD)
# ---------------------------------------------------------------------------
async def get_today_ai_cost_usd(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> Decimal:
    """Сумма ``cost_usd`` сегодняшних (UTC) записей ``ai_usage_logs`` пользователя."""
    moment = ensure_utc(now) if now is not None else utcnow()
    start = day_start(moment)
    end = start + timedelta(days=1)
    cost_col = _cost_column()
    total = await db.scalar(
        select(func.coalesce(func.sum(cost_col), 0)).where(
            AiUsageLog.user_id == user_id,
            AiUsageLog.created_at >= start,
            AiUsageLog.created_at < end,
        )
    )
    return _to_decimal(total)


def _record_moment(value: datetime | date) -> datetime:
    if isinstance(value, datetime):
        return ensure_utc(value)
    return datetime.combine(value, time.min, tzinfo=UTC)


def _cutoff_for(eff: EffectivePlan, moment: datetime) -> datetime | None:
    days = _as_int(eff.limits.get("history_days"))
    if days is None:
        return None
    return moment - timedelta(days=days)


# ---------------------------------------------------------------------------
# Снимки user_entitlements (история; пишет BillingService при lifecycle-событиях)
# ---------------------------------------------------------------------------
_SOURCE_MAP = {"own": "subscription", "family": "subscription", "free": "free"}


async def sync_entitlement_snapshot(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    now: datetime | None = None,
    eff: EffectivePlan | None = None,
) -> UserEntitlement:
    """Пересчитать и записать активный снимок прав пользователя (``flush``)."""
    moment = ensure_utc(now) if now is not None else utcnow()
    if eff is None:
        eff = await EntitlementService(db).get_effective_plan(user_id, now=moment)
    # Деактивируем прошлые снимки (admin_grant-строки не трогаем).
    await db.execute(
        update(UserEntitlement)
        .where(
            UserEntitlement.user_id == user_id,
            UserEntitlement.is_active.is_(True),
            UserEntitlement.source != "admin_grant",
        )
        .values(is_active=False, updated_at=moment)
    )
    row = UserEntitlement(
        user_id=user_id,
        plan_code=eff.code,
        source=_SOURCE_MAP.get(eff.source, "free"),
        subscription_id=(eff.subscription.id if eff.subscription is not None else None),
        valid_from=moment,
        valid_until=(
            eff.subscription.current_period_end if eff.subscription is not None else None
        ),
        features_override=None,
        limits_override=None,
        is_active=True,
    )
    db.add(row)
    await db.flush()
    return row


async def sync_entitlement_snapshots(
    db: AsyncSession,
    owner_user_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> list[UserEntitlement]:
    """Обновить снимки владельца подписки и его активных детей (family).

    Вызывается BillingService после активации/отмены/продления/возврата.
    """
    moment = ensure_utc(now) if now is not None else utcnow()
    targets: list[uuid.UUID] = [owner_user_id]
    if ParentStudentLink is not None:
        try:
            async with db.begin_nested():
                rows = (
                    await db.scalars(
                        select(ParentStudentLink.student_user_id).where(
                            ParentStudentLink.parent_user_id == owner_user_id,
                            ParentStudentLink.status == "active",
                        )
                    )
                ).all()
            for child_id in rows:
                if child_id is not None and child_id not in targets:
                    targets.append(child_id)
        except SQLAlchemyError:
            pass
    written: list[UserEntitlement] = []
    for target in targets:
        # effective plan считается ДО деактивации старого снимка (чтобы учесть override).
        eff = await EntitlementService(db).get_effective_plan(target, now=moment)
        written.append(await sync_entitlement_snapshot(db, target, now=moment, eff=eff))
    return written


# ---------------------------------------------------------------------------
# Модульные обёртки (db — первым аргументом)
# ---------------------------------------------------------------------------
async def get_effective_plan(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> EffectivePlan:
    return await EntitlementService(db).get_effective_plan(user_id, now=now)


async def get_own_entitlements(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> EffectivePlan:
    return await EntitlementService(db).get_own_entitlements(user_id, now=now)


async def get_entitlements(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    include_usage: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    return await EntitlementService(db).get_entitlements(
        user_id, include_usage=include_usage, now=now
    )


async def get_active_subscription(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> Subscription | None:
    return await EntitlementService(db).get_active_subscription(user_id, now=now)


async def check_feature(
    db: AsyncSession, user_id: uuid.UUID, feature: str, *, now: datetime | None = None
) -> bool:
    return await EntitlementService(db).check_feature(user_id, feature, now=now)


async def get_usage(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> dict[str, Any]:
    return await EntitlementService(db).get_usage(user_id, now=now)


async def consume(
    db: AsyncSession,
    user_id: uuid.UUID,
    metric: str,
    amount: int = 1,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Списать квоту (flush, без commit). 402 ``quota_exceeded`` при превышении."""
    return await EntitlementService(db).consume(user_id, metric, amount, now=now)


async def refund_usage(
    db: AsyncSession,
    user_id: uuid.UUID,
    metric: str,
    amount: int = 1,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Вернуть списанную квоту (flush, без commit)."""
    return await EntitlementService(db).refund_usage(user_id, metric, amount, now=now)


async def release_usage(
    db: AsyncSession,
    user_id: uuid.UUID,
    metric: str,
    amount: int = 1,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Псевдоним :func:`refund_usage`."""
    return await refund_usage(db, user_id, metric, amount, now=now)


release = release_usage


async def history_cutoff(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> datetime | None:
    return await EntitlementService(db).history_cutoff(user_id, now=now)


async def is_history_allowed(
    db: AsyncSession,
    user_id: uuid.UUID,
    created_at: datetime | date,
    *,
    now: datetime | None = None,
) -> bool:
    return await EntitlementService(db).is_history_allowed(user_id, created_at, now=now)


async def check_history_access(
    db: AsyncSession,
    user_id: uuid.UUID,
    created_at: datetime | date,
    *,
    now: datetime | None = None,
) -> bool:
    return await EntitlementService(db).check_history_access(user_id, created_at, now=now)


async def check_cost_budget(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime | None = None
) -> dict[str, Any]:
    """Проверить дневной AI-бюджет; 402 ``cost_limit_reached`` при исчерпании."""
    return await EntitlementService(db).check_cost_budget(user_id, now=now)


__all__ = [
    "ACTIVE_SUBSCRIPTION_STATUSES",
    "EffectivePlan",
    "EntitlementService",
    "METRIC_LABELS",
    "METRIC_SPECS",
    "USAGE_METRICS",
    "check_cost_budget",
    "check_feature",
    "check_history_access",
    "consume",
    "cost_limit_reached",
    "get_active_subscription",
    "get_effective_plan",
    "get_entitlements",
    "get_own_entitlements",
    "get_today_ai_cost_usd",
    "get_usage",
    "history_cutoff",
    "history_expired",
    "is_history_allowed",
    "quota_exceeded",
    "refund_usage",
    "release",
    "release_usage",
    "sync_entitlement_snapshot",
    "sync_entitlement_snapshots",
]
