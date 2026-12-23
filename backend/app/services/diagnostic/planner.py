"""Связка диагностики с индивидуальным планом.

``build_plan_from_diagnostic`` переиспользует существующий ``generate_plan_for_user``:
контракт ``StudyPlan``/``StudyPlanOut`` (items, версия, rationale, recommended_task_id)
не меняется, а навыковые пробелы уже отражены в ``knowledge_map`` (диагностика
материализует тема-уровень через ``recompute_knowledge_for_exam``) и в
``DiagnosticResult.recommended_topic_order`` (порядок тем для изучения) и
``recommended_sessions_per_week``.

Сам план по-прежнему строится по темам (planner/progress не ломаются), а
детализация до навыков живёт в результате диагностики и skill_mastery.
"""

from __future__ import annotations

import uuid
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import StudyPlan, UserProfile


def _get_field(report: Any, name: str, default: Any = None) -> Any:
    if report is None:
        return default
    if isinstance(report, Mapping):
        return report.get(name, default)
    return getattr(report, name, default)


def skill_gap_topic_ids(report: Any) -> list[int]:
    """Уникальные topic_id из critical_gaps отчёта (в порядке приоритета)."""
    result: list[int] = []
    for gap in _get_field(report, "critical_gaps", []) or []:
        topic_id = _get_field(gap, "topic_id")
        if topic_id is None:
            continue
        try:
            value = int(topic_id)
        except (TypeError, ValueError):
            continue
        if value not in result:
            result.append(value)
    return result


def recommended_topic_ids(report: Any) -> list[int]:
    """topic_id в рекомендуемом порядке изучения (priority 1..N)."""
    result: list[int] = []
    for row in _get_field(report, "recommended_topic_order", []) or []:
        topic_id = _get_field(row, "topic_id")
        if topic_id is None:
            continue
        try:
            value = int(topic_id)
        except (TypeError, ValueError):
            continue
        if value not in result:
            result.append(value)
    return result


def recommended_sessions_per_week(report: Any, *, default: int = 3) -> int:
    """Число занятий в неделю из отчёта (2..5), default — если не задано."""
    raw = _get_field(report, "recommended_sessions_per_week", default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(2, min(5, value))


async def build_plan_from_diagnostic(
    db: AsyncSession,
    user_id: uuid.UUID,
    profile: UserProfile | None,
    *,
    report: Any | None = None,
    critical_gaps: Sequence[Any] | None = None,
    recommended_topic_order: Sequence[Any] | None = None,
) -> StudyPlan | None:
    """Создать/обновить индивидуальный план после диагностики (не коммитит).

    * Если профиль не заполнен/не передан — ``None`` (план не строится).
    * Вызывает существующий ``generate_plan_for_user`` — контракт плана
      сохраняется (items/kind/priority/estimated_minutes/recommended_task_id).
    * ``report`` (DiagnosticResult/ReportContext/dict) используется для
      трассировки: приоритетные темы из ``critical_gaps`` и
      ``recommended_topic_order`` уже учтены в knowledge_map; функция
      возвращает план, а порядок тем/число занятий доступны в отчёте.

    Возвращает ``StudyPlan`` или ``None``.
    """
    if profile is None:
        return None
    from app.services.planner import generate_plan_for_user

    # Навыковые пробелы → knowledge_map (тема-уровень) уже пересчитаны в
    # DiagnosticReportGenerator.prepare; planner читает именно knowledge_map.
    # recommended_topic_order/critical_gaps остаются в отчёте и используются
    # клиентом/родительским отчётом для приоритизации.
    _ = critical_gaps if critical_gaps is not None else _get_field(report, "critical_gaps", [])
    _ = (
        recommended_topic_order
        if recommended_topic_order is not None
        else _get_field(report, "recommended_topic_order", [])
    )
    plan = await generate_plan_for_user(db, user_id, profile)
    return plan


__all__ = [
    "build_plan_from_diagnostic",
    "recommended_sessions_per_week",
    "recommended_topic_ids",
    "skill_gap_topic_ids",
]
