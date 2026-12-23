"""UTC-время и календарные периоды для биллинга/квот.

Все периоды считаются в UTC: день — календарный UTC-день, месяц — календарный
UTC-месяц. Сброс квоты — в 00:00 UTC следующего периода.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta, timezone

UTC = timezone.utc


def ensure_utc(value: datetime) -> datetime:
    """Привести datetime к aware UTC (naive трактуется как UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def iso_utc(value: datetime | None) -> str | None:
    """ISO 8601 UTC с суффиксом ``Z`` (``2026-12-24T00:00:00Z``)."""
    if value is None:
        return None
    return ensure_utc(value).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def day_start(value: datetime | None = None) -> datetime:
    moment = ensure_utc(value) if value is not None else datetime.now(UTC)
    return datetime.combine(moment.date(), time.min, tzinfo=UTC)


def month_start(value: datetime | None = None) -> datetime:
    moment = ensure_utc(value) if value is not None else datetime.now(UTC)
    return datetime(moment.year, moment.month, 1, tzinfo=UTC)


def period_start_date(period: str, value: datetime | None = None) -> date:
    """Дата начала периода для usage_counters.period_start."""
    moment = ensure_utc(value) if value is not None else datetime.now(UTC)
    if period == "day":
        return moment.date()
    if period == "month":
        return date(moment.year, moment.month, 1)
    raise ValueError(f"Неизвестный период квоты: {period}")


def period_resets_at(period: str, value: datetime | None = None) -> datetime:
    """Момент сброса квоты (00:00 UTC следующего периода)."""
    moment = ensure_utc(value) if value is not None else datetime.now(UTC)
    if period == "day":
        return datetime.combine(moment.date() + timedelta(days=1), time.min, tzinfo=UTC)
    if period == "month":
        if moment.month == 12:
            return datetime(moment.year + 1, 1, 1, tzinfo=UTC)
        return datetime(moment.year, moment.month + 1, 1, tzinfo=UTC)
    raise ValueError(f"Неизвестный период квоты: {period}")


def add_months(value: datetime, months: int) -> datetime:
    """Добавить календарные месяцы с прижатием дня к концу месяца."""
    moment = ensure_utc(value)
    total = (moment.year * 12 + (moment.month - 1)) + months
    year, month = divmod(total, 12)
    month += 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def add_period(value: datetime, period: str, count: int = 1) -> datetime:
    """Прибавить период подписки: ``monthly`` — календарный месяц, ``yearly`` — год."""
    moment = ensure_utc(value)
    if period == "monthly":
        return add_months(moment, count)
    if period == "yearly":
        return add_months(moment, 12 * count)
    raise ValueError(f"Неизвестный период подписки: {period}")


__all__ = [
    "UTC",
    "add_months",
    "add_period",
    "day_start",
    "ensure_utc",
    "iso_utc",
    "month_start",
    "period_resets_at",
    "period_start_date",
]
