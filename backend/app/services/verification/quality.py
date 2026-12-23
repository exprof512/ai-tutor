"""Контроль качества проверки и ручное ревью (Verification Level 5).

* ``record_quality_event`` — best-effort запись в ``ai_quality_events``:
  ошибка записи никогда не ломает основной сценарий (savepoint + перехват).
* ``apply_manual_review`` — применение ручного вердикта эксперта к
  ``verification_results`` (method=manual_review, level=5, confidence=1.0,
  status=overridden) + событие ``manual_review``.

Модуль не импортирует тяжёлые сервисы на уровне модуля и не делает commit,
если явно не попросили.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.schemas.verification import STATUS_LABELS

logger = logging.getLogger(__name__)

EVENT_TYPES: frozenset[str] = frozenset(
    {
        "answer_leak_guard",
        "evaluator_conflict",
        "verification_conflict",
        "invalid_ai_response",
        "hallucinated_source",
        "manual_review",
        "user_report",
        "other",
    }
)
SEVERITIES: frozenset[str] = frozenset({"low", "medium", "high"})
EVENT_STATUSES: frozenset[str] = frozenset({"open", "reviewed", "resolved"})


def _json_safe(value: Any) -> Any:
    """Привести details к JSON-сериализуемому виду (UUID/datetime → str)."""
    if value is None:
        return None
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {"unserializable": str(value)[:500]}


def _quality_event_model() -> Any:
    """Ленивый импорт модели: quality-helper можно импортировать без ORM."""
    from app.models.extension import AiQualityEvent

    return AiQualityEvent


async def record_quality_event(
    db: AsyncSession | None,
    event_type: str,
    severity: str = "medium",
    *,
    user_id: Any = None,
    tutor_session_id: Any = None,
    tutor_message_id: Any = None,
    task_id: Any = None,
    provider: str | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
    details: dict[str, Any] | None = None,
    status: str = "open",
    commit: bool = False,
) -> Any | None:
    """Best-effort вставка ``ai_quality_events``. Возвращает событие или None.

    Никогда не бросает исключений: при сбое записи (нет таблицы, ошибка FK,
    закрытая сессия и т.п.) пишет warning в лог и возвращает ``None``. Для
    изоляции сбоя используется savepoint, чтобы не отравлять внешнюю
    транзакцию. ``commit=False`` по умолчанию — коммитит вызывающий.
    """
    if db is None:
        return None
    resolved_type = event_type if event_type in EVENT_TYPES else "other"
    resolved_severity = severity if severity in SEVERITIES else "medium"
    resolved_status = status if status in EVENT_STATUSES else "open"
    safe_details = _json_safe(details) if details is not None else None
    if resolved_type != event_type and isinstance(safe_details, dict):
        safe_details.setdefault("original_event_type", str(event_type))

    try:
        event_model = _quality_event_model()
        event = event_model(
            event_type=resolved_type,
            severity=resolved_severity,
            user_id=user_id,
            tutor_session_id=tutor_session_id,
            tutor_message_id=tutor_message_id,
            task_id=task_id,
            provider=provider,
            model=model,
            prompt_version=prompt_version,
            details=safe_details,
            status=resolved_status,
        )
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                db.add(event)
                await db.flush()
        else:  # pragma: no cover - только для простых fake-сессий в тестах
            db.add(event)
            await db.flush()
        if commit:
            await db.commit()
        return event
    except Exception as exc:  # noqa: BLE001 - контроль качества не должен ронять запрос
        logger.warning(
            "record_quality_event failed (event_type=%s): %s: %s",
            resolved_type,
            type(exc).__name__,
            str(exc)[:200],
        )
        return None


async def apply_manual_review(
    db: AsyncSession,
    result: Any,
    *,
    is_correct: bool,
    note: str | None = None,
    admin_id: Any = None,
    commit: bool = False,
) -> Any:
    """Применить ручной вердикт эксперта к строке ``verification_results``.

    Меняет только ``verification_results`` (и пишет событие ``manual_review``):
    ``is_correct``, ``verification_method='manual_review'``,
    ``verification_level=5``, ``confidence=1.0``, ``status='overridden'``,
    ``reviewed_by_admin_id``, ``reviewed_at``, ``review_note``,
    ``dimensions.answer_correctness``. Оси explanation_quality и
    criteria_compliance сохраняются как были (их не подменяем вердиктом по
    ответу). Связанная попытка ``task_attempts`` этим helper'ом не меняется —
    синхронизацию is_correct/score, если она нужна, выполняет админ-слой.

    ``db.flush()`` выполняется; ``commit`` — только если ``commit=True``.
    Ошибки записи события не влияют на результат (best-effort).
    """
    previous = {
        "is_correct": getattr(result, "is_correct", None),
        "verification_method": getattr(result, "verification_method", None),
        "confidence": getattr(result, "confidence", None),
        "status": getattr(result, "status", None),
        "requires_manual_review": getattr(result, "requires_manual_review", None),
    }
    now = utcnow()

    result.is_correct = bool(is_correct)
    result.verification_method = "manual_review"
    result.verification_level = 5
    result.confidence = 1.0
    result.status = "overridden"
    result.requires_manual_review = False
    result.reviewed_by_admin_id = admin_id
    result.reviewed_at = now
    result.review_note = note
    result.updated_at = now

    dimensions = dict(result.dimensions or {}) if isinstance(result.dimensions, dict) else {}
    answer_dim = dict(dimensions.get("answer_correctness") or {})
    answer_dim.update(
        {
            "is_correct": bool(is_correct),
            "confidence": 1.0,
            "method": "manual_review",
            "label": STATUS_LABELS["manual_review"],
        }
    )
    dimensions["answer_correctness"] = answer_dim
    dimensions.setdefault(
        "explanation_quality",
        {"status": "not_assessed", "confidence": None, "method": None, "note": "Объяснение не оценивалось."},
    )
    dimensions.setdefault(
        "criteria_compliance",
        {"status": "not_applicable", "criteria": None, "note": "Критерии не заданы."},
    )
    result.dimensions = dimensions

    existing_sources = list(result.sources or []) if isinstance(result.sources, list) else []
    if not any(isinstance(item, dict) and item.get("kind") == "manual_review" for item in existing_sources):
        existing_sources.append(
            {"kind": "manual_review", "label": "Ручная проверка экспертом", "url": None}
        )
    result.sources = existing_sources

    await db.flush()

    if hasattr(result, "id"):
        await record_quality_event(
            db,
            "manual_review",
            "low",
            user_id=getattr(result, "user_id", None),
            tutor_session_id=getattr(result, "tutor_session_id", None),
            tutor_message_id=getattr(result, "tutor_message_id", None),
            task_id=getattr(result, "task_id", None),
            details={
                "result_id": str(getattr(result, "id", "")) or None,
                "admin_id": str(admin_id) if admin_id is not None else None,
                "note": note,
                "previous": previous,
                "new": {
                    "is_correct": bool(is_correct),
                    "verification_method": "manual_review",
                    "confidence": 1.0,
                    "status": "overridden",
                },
            },
        )

    if commit:
        await db.commit()
    return result


__all__ = [
    "EVENT_STATUSES",
    "EVENT_TYPES",
    "SEVERITIES",
    "apply_manual_review",
    "record_quality_event",
]
