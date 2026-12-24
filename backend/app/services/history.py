"""История действий ученика и работа над ошибками (Extension v2).

Модуль обслуживает и ученика (``/history``, ``/mistakes``), и родителя
(через :mod:`app.services.family`, после проверки active-связи и разрешений).

Особенности:

* список объединяет ``TutorSession`` + standalone ``TaskAttempt`` (без reverted
  и без tutor-дублей) + ``DiagnosticSession``;
* фильтры: тип, предмет, даты (UTC, включительно), тема, результат, поиск ``q``
  по условию/теме/сообщениям/ответам;
* лимит тарифа ``history_days`` применяется к списку (``history_limited=true``)
  и к detail (402 ``history_expired``);
* деньги/квоты/планы берутся из billing-сервиса, если он доступен; иначе —
  безопасный fallback на FREE (``history_days=7``, ``max_children=1``).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, not_found, validation_error
from app.core.security import utcnow
from app.models import (
    DiagnosticAnswer,
    DiagnosticSession,
    Task,
    TaskAnswer,
    TaskAttempt,
    TaskSource,
    Topic,
    TutorSession,
    User,
    UserMistake,
    VerificationResult,
)
from app.schemas.history import (
    DiagnosticAnswerDetailOut,
    HistoryAttemptOut,
    HistoryDetailOut,
    HistoryItem,
    HistoryListOut,
    HistoryMessageOut,
    HistoryTaskOut,
    MistakeListOut,
    MistakeOut,
)
from app.services.domain.scoring import accuracy_percent, statement_preview

logger = logging.getLogger("exam_tutor.history")

# ---------------------------------------------------------------------------
# Тарифные лимиты (адаптер к billing; безопасный fallback на FREE)
# ---------------------------------------------------------------------------
FREE_LIMITS: dict[str, Any] = {
    "history_days": 7,
    "max_children": 1,
    "ai_messages_per_day": 15,
    "ai_messages_per_month": 150,
    "diagnostics_per_month": 1,
    "catalog_attempts_per_day": 10,
    "max_subjects": 1,
}
FREE_FEATURES: dict[str, Any] = {
    "advanced_analytics": False,
    "priority_support": False,
    "family_reports": False,
    "all_subjects": False,
    "full_ai_tutor": False,
}


@dataclass
class EffectiveLimits:
    """Минимально необходимая сервису часть effective-плана пользователя."""

    plan_code: str = "free"
    source: str = "free"
    limits: dict[str, Any] = field(default_factory=lambda: dict(FREE_LIMITS))
    features: dict[str, Any] = field(default_factory=lambda: dict(FREE_FEATURES))

    @property
    def history_days(self) -> int:
        raw = self.limits.get("history_days", FREE_LIMITS["history_days"])
        try:
            days = int(raw)
        except (TypeError, ValueError):
            days = int(FREE_LIMITS["history_days"])
        return max(0, days)

    @property
    def max_children(self) -> int:
        raw = self.limits.get("max_children", FREE_LIMITS["max_children"])
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = int(FREE_LIMITS["max_children"])
        return max(0, value)

    @property
    def family_reports(self) -> bool:
        return bool(self.features.get("family_reports", False))


def _billing_getter() -> Any | None:
    """Ленивый импорт billing-функции effective-плана.

    Поддерживаем и ``app.services.billing`` (re-export), и
    ``app.services.billing.entitlements`` — billing-пакет может быть ещё не
    до конца собран в изолированном окружении.
    """
    candidates: list[Any] = []
    try:
        from app.services import billing as billing_module  # type: ignore[attr-defined]

        candidates.append(billing_module)
    except Exception:  # noqa: BLE001 - billing мог ещё не существовать
        pass
    try:
        from app.services.billing import entitlements as entitlements_module

        candidates.append(entitlements_module)
    except Exception:  # noqa: BLE001
        pass
    for module in candidates:
        getter = getattr(module, "get_effective_plan", None)
        if callable(getter):
            return getter
    return None


async def get_effective_limits(db: AsyncSession, user: User | uuid.UUID) -> EffectiveLimits:
    """Effective-план пользователя (own + семейный) → limits/features.

    Если billing-сервис недоступен или не смог посчитать план (например,
    пустая таблица планов), возвращаем безопасный FREE-fallback — интерфейс
    истории/семьи при этом остаётся рабочим.
    """
    user_id = user.id if isinstance(user, User) else user
    getter = _billing_getter()
    if getter is not None:
        try:
            effective = await getter(db, user_id)
            limits = dict(getattr(effective, "limits", None) or {})
            features = dict(getattr(effective, "features", None) or {})
            return EffectiveLimits(
                plan_code=str(getattr(effective, "code", "free") or "free"),
                source=str(getattr(effective, "source", "free") or "free"),
                limits={**FREE_LIMITS, **limits},
                features={**FREE_FEATURES, **features},
            )
        except Exception as exc:  # noqa: BLE001 - не роняем историю из-за billing
            logger.warning(
                "effective_plan_fallback_free: %s: %s", type(exc).__name__, str(exc)[:200]
            )
    return EffectiveLimits()


async def resolve_history_days(
    db: AsyncSession, user: User | uuid.UUID, override: int | None = None
) -> int:
    if override is not None:
        return max(0, int(override))
    return (await get_effective_limits(db, user)).history_days


# ---------------------------------------------------------------------------
# Общие helper'ы
# ---------------------------------------------------------------------------
def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _fold(value: Any) -> str:
    return str(value or "").casefold()


def _date_window(
    date_from: date | None, date_to: date | None
) -> tuple[datetime | None, datetime | None]:
    start = (
        datetime.combine(date_from, time.min, tzinfo=timezone.utc) if date_from else None
    )
    end = (
        datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=timezone.utc)
        if date_to
        else None
    )
    return start, end


def _local_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _compute_duration_ms(
    *,
    explicit: int | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    response_times: Iterable[int | None] = (),
) -> int | None:
    """Длительность: явное поле → разница timestamps → сумма response_time_ms."""
    if explicit is not None and int(explicit) > 0:
        return int(explicit)
    if started_at is not None and ended_at is not None:
        if ended_at > started_at:
            return int((ended_at - started_at).total_seconds() * 1000)
    total = sum(int(v) for v in response_times if v is not None and int(v) > 0)
    if total > 0:
        return total
    if explicit is not None and int(explicit) >= 0:
        return int(explicit)
    return None


def _session_last_activity(session: TutorSession) -> datetime:
    candidates: list[datetime] = [session.created_at, session.updated_at]
    if session.last_activity_at is not None:
        candidates.append(session.last_activity_at)
    for message in session.messages or []:
        if message.created_at is not None:
            candidates.append(message.created_at)
    return max(candidates)


def _dedupe_sources(sources: Iterable[Any]) -> list[Any]:
    seen: set[Any] = set()
    result: list[Any] = []
    for source in sources:
        if isinstance(source, dict):
            key: Any = (
                source.get("url"),
                source.get("title"),
                source.get("document_title"),
                source.get("label"),
            )
        else:
            key = str(source)
        if key in seen:
            continue
        seen.add(key)
        result.append(source)
    return result


def _task_source_dict(source: TaskSource | None) -> dict[str, Any] | None:
    if source is None:
        return None
    return {
        "id": str(source.id),
        "kind": source.kind,
        "label": source.label,
        "url": source.url,
        "publisher": source.publisher,
        "publication_year": source.publication_year,
        "document_version": source.document_version,
    }


def _task_brief(task: Task, topic: Topic | None = None) -> HistoryTaskOut:
    topic_obj = topic if topic is not None else getattr(task, "topic", None)
    return HistoryTaskOut(
        id=task.id,
        slug=task.slug,
        exam_type=task.exam_type,
        subject_code=task.subject_code,
        topic_id=task.topic_id,
        topic_title=topic_obj.title if topic_obj is not None else None,
        exam_number=task.exam_number,
        difficulty=task.difficulty,
        task_type=task.task_type,
        answer_format=task.answer_format,
        statement=task.statement,
        choices=task.choices,
        unit=task.unit,
        has_formula=task.has_formula,
    )


def _verification_result_dict(row: VerificationResult) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "user_id": str(row.user_id),
        "task_id": str(row.task_id) if row.task_id else None,
        "attempt_id": str(row.attempt_id) if row.attempt_id else None,
        "tutor_session_id": str(row.tutor_session_id) if row.tutor_session_id else None,
        "tutor_message_id": str(row.tutor_message_id) if row.tutor_message_id else None,
        "answer_text": row.answer_text,
        "is_correct": bool(row.is_correct),
        "confidence": float(row.confidence),
        "verification_method": row.verification_method,
        # Удобный алиас, чтобы клиенты не зависели от длинного имени.
        "method": row.verification_method,
        "verification_level": row.verification_level,
        "reference_answer": row.reference_answer,
        "explanation": row.explanation,
        "sources": row.sources,
        "warnings": row.warnings,
        "dimensions": row.dimensions,
        "requires_manual_review": bool(row.requires_manual_review),
        "status": row.status,
        "reviewed_by_admin_id": str(row.reviewed_by_admin_id) if row.reviewed_by_admin_id else None,
        "reviewed_at": _iso(row.reviewed_at),
        "review_note": row.review_note,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


async def _load_verification_result(
    db: AsyncSession,
    *,
    attempt_id: uuid.UUID | None = None,
    tutor_session_id: uuid.UUID | None = None,
    tutor_message_id: uuid.UUID | None = None,
) -> VerificationResult | None:
    conditions = []
    if attempt_id is not None:
        conditions.append(VerificationResult.attempt_id == attempt_id)
    if tutor_session_id is not None:
        conditions.append(VerificationResult.tutor_session_id == tutor_session_id)
    if tutor_message_id is not None:
        conditions.append(VerificationResult.tutor_message_id == tutor_message_id)
    if not conditions:
        return None
    stmt = select(VerificationResult)
    for condition in conditions:
        stmt = stmt.where(condition)
    return await db.scalar(
        stmt.order_by(VerificationResult.created_at.desc(), VerificationResult.id.desc()).limit(1)
    )


def _attempt_verification(
    attempt: TaskAttempt, verification_row: VerificationResult | None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """→ (verification, verification_result)."""
    if verification_row is not None:
        data = _verification_result_dict(verification_row)
        return data, data
    method = getattr(attempt, "verification_method", None)
    confidence = getattr(attempt, "verification_confidence", None)
    if method is not None or confidence is not None:
        return (
            {
                "is_correct": bool(attempt.is_correct),
                "confidence": confidence,
                "method": method,
                "verification_method": method,
                "verification_level": None,
                "status": None,
            },
            None,
        )
    return None, None


# ---------------------------------------------------------------------------
# Нормализация фильтров
# ---------------------------------------------------------------------------
_ACTIVITY_ALIASES: dict[str, str] = {
    "all": "all",
    "tutor": "tutor_session",
    "tutor_session": "tutor_session",
    "tutor_sessions": "tutor_session",
    "task_attempt": "task_attempt",
    "attempt": "task_attempt",
    "attempts": "task_attempt",
    "diagnostic": "diagnostic",
    "diagnostics": "diagnostic",
}
_RESULT_FILTERS = {
    "correct",
    "incorrect",
    "partial",
    "solved",
    "solution_shown",
    "in_progress",
    "completed",
    "abandoned",
}


def _normalize_activity_type(value: str | None, *, allow_all: bool = True) -> str:
    key = str(value or "all").strip().lower()
    normalized = _ACTIVITY_ALIASES.get(key)
    if normalized is None or (not allow_all and normalized == "all"):
        allowed = "all, tutor, task_attempt, diagnostic" if allow_all else (
            "tutor_session, task_attempt, diagnostic"
        )
        raise validation_error(
            message="Недопустимый тип активности.",
            details=[
                {
                    "field": "activity_type",
                    "message": f"Допустимые значения: {allowed}.",
                }
            ],
        )
    return normalized


def _normalize_result(value: str | None) -> str | None:
    if value is None:
        return None
    key = str(value).strip().lower()
    if key in ("", "all"):
        return None
    if key not in _RESULT_FILTERS:
        raise validation_error(
            message="Недопустимое значение фильтра result.",
            details=[
                {
                    "field": "result",
                    "message": "Допустимые значения: all, correct, incorrect, partial, solved, "
                    "solution_shown, in_progress, completed, abandoned.",
                }
            ],
        )
    return key


def _result_matches(
    activity_type: str, result: str | None, is_correct: bool | None, result_filter: str | None
) -> bool:
    if result_filter is None:
        return True
    if result_filter == "correct":
        if activity_type == "task_attempt":
            return is_correct is True
        if activity_type == "tutor_session":
            return result == "solved"
        return False
    if result_filter == "incorrect":
        if activity_type == "task_attempt":
            return is_correct is False
        if activity_type == "tutor_session":
            return result == "solution_shown"
        return False
    if result_filter == "partial":
        return activity_type == "task_attempt" and result == "partial"
    if result_filter == "solved":
        return activity_type == "tutor_session" and result == "solved"
    if result_filter == "solution_shown":
        return activity_type == "tutor_session" and result == "solution_shown"
    if result_filter == "in_progress":
        return (
            activity_type == "tutor_session" and result == "in_progress"
        ) or (activity_type == "diagnostic" and result == "in_progress")
    if result_filter == "completed":
        return activity_type == "diagnostic" and result == "completed"
    if result_filter == "abandoned":
        return activity_type == "diagnostic" and result == "abandoned"
    return True


# ---------------------------------------------------------------------------
# Карточки истории
# ---------------------------------------------------------------------------
_ATTEMPT_RESULT_LABELS = {
    "correct": "Верно",
    "partial": "Частично верно",
    "incorrect": "Неверно",
}
_TUTOR_RESULT_LABELS = {
    "solved": "Решено",
    "solution_shown": "Показано решение",
    "in_progress": "В процессе",
}
_DIAGNOSTIC_RESULT_LABELS = {
    "completed": "Завершена",
    "in_progress": "В процессе",
    "abandoned": "Прервана",
}


def _attempt_result(attempt: TaskAttempt) -> str:
    if attempt.is_correct:
        return "correct"
    if float(attempt.score or 0.0) > 0.0:
        return "partial"
    return "incorrect"


def _tutor_result(status: str) -> str:
    if status == "solved":
        return "solved"
    if status == "solution_shown":
        return "solution_shown"
    return "in_progress"


def _diagnostic_summary_fields(session: DiagnosticSession) -> dict[str, Any]:
    result = session.result if isinstance(session.result, dict) else {}
    readiness_percent = (
        int(session.readiness_percent)
        if session.readiness_percent is not None
        else result.get("readiness_percent")
    )
    readiness_level = result.get("readiness_level") or result.get("overall_level")
    summary = result.get("summary")
    return {
        "summary": summary if isinstance(summary, str) else None,
        "readiness_percent": readiness_percent,
        "readiness_level": readiness_level,
        "overall_level": result.get("overall_level"),
        "confidence": result.get("confidence") if isinstance(result.get("confidence"), str) else None,
        "confidence_score": float(session.confidence) if session.confidence is not None else None,
        "stop_reason": session.stop_reason or result.get("stop_reason"),
        "critical_gaps": result.get("critical_gaps") or [],
    }


def _attempt_search_text(attempt: TaskAttempt, task: Task, topic: Topic | None) -> str:
    parts: list[Any] = [
        task.statement,
        task.slug,
        topic.title if topic is not None else None,
        attempt.answer,
        attempt.feedback,
        attempt.error_type,
        attempt.normalized_answer,
    ]
    return _fold(" ".join(str(p) for p in parts if p))


def _tutor_search_text(session: TutorSession, task: Task, topic: Topic | None) -> str:
    parts: list[Any] = [task.statement, task.slug, topic.title if topic is not None else None]
    for message in session.messages or []:
        parts.extend(
            [
                message.content,
                message.hint,
                message.explanation,
                message.next_question,
            ]
        )
        evaluation = message.evaluation
        if isinstance(evaluation, dict):
            parts.append(evaluation.get("feedback"))
    return _fold(" ".join(str(p) for p in parts if p))


def _diagnostic_search_text(
    session: DiagnosticSession,
    answers: Sequence[tuple[DiagnosticAnswer, Task, Topic]],
) -> str:
    parts: list[Any] = []
    result = session.result if isinstance(session.result, dict) else {}
    parts.append(result.get("summary"))
    for answer, task, topic in answers:
        parts.extend(
            [
                task.statement,
                task.slug,
                topic.title if topic is not None else None,
                answer.answer,
                answer.normalized_answer,
            ]
        )
    return _fold(" ".join(str(p) for p in parts if p))


def _attempt_item(attempt: TaskAttempt, task: Task, topic: Topic | None) -> HistoryItem:
    result = _attempt_result(attempt)
    preview = statement_preview(task.statement, 160)
    duration = _compute_duration_ms(
        explicit=attempt.duration_ms,
        started_at=None,
        ended_at=None,
        response_times=[attempt.response_time_ms],
    )
    return HistoryItem(
        id=attempt.id,
        activity_type="task_attempt",
        type="task_attempt",
        created_at=attempt.created_at,
        updated_at=attempt.updated_at,
        last_activity_at=attempt.updated_at,
        subject_code=task.subject_code,
        exam_type=task.exam_type,
        topic_id=task.topic_id,
        topic_title=topic.title if topic is not None else None,
        task_id=task.id,
        task_statement_preview=preview,
        statement_preview=preview,
        title=statement_preview(task.statement, 120),
        result=result,
        result_label=_ATTEMPT_RESULT_LABELS[result],
        is_correct=bool(attempt.is_correct),
        score=float(attempt.score or 0.0),
        error_type=attempt.error_type,
        status=result,
        mode=attempt.mode,
        duration_ms=duration,
        attempts_count=None,
        hints_used=None,
    )


def _tutor_item(session: TutorSession, task: Task, topic: Topic | None) -> HistoryItem:
    result = _tutor_result(session.status)
    is_correct = True if result == "solved" else (False if result == "solution_shown" else None)
    last_activity = _session_last_activity(session)
    response_times = [message.response_time_ms for message in session.messages or []]
    duration = _compute_duration_ms(
        explicit=session.duration_ms,
        started_at=session.created_at,
        ended_at=last_activity,
        response_times=response_times,
    )
    preview = statement_preview(task.statement, 160)
    return HistoryItem(
        id=session.id,
        activity_type="tutor_session",
        type="tutor_session",
        created_at=session.created_at,
        updated_at=session.updated_at,
        last_activity_at=last_activity,
        subject_code=task.subject_code,
        exam_type=task.exam_type,
        topic_id=task.topic_id,
        topic_title=topic.title if topic is not None else None,
        task_id=task.id,
        task_statement_preview=preview,
        statement_preview=preview,
        title=statement_preview(task.statement, 120),
        result=result,
        result_label=_TUTOR_RESULT_LABELS[result],
        is_correct=is_correct,
        score=None,
        status=session.status,
        mode=session.mode,
        duration_ms=duration,
        attempts_count=int(session.attempts or 0),
        hints_used=int(session.hints_used or 0),
    )


def _diagnostic_item(session: DiagnosticSession) -> HistoryItem:
    result = session.status if session.status in _DIAGNOSTIC_RESULT_LABELS else "in_progress"
    fields = _diagnostic_summary_fields(session)
    duration = _compute_duration_ms(
        explicit=None,
        started_at=session.started_at or session.created_at,
        ended_at=session.completed_at,
    )
    exam = session.exam_type or ""
    subject = session.subject_code or ""
    title = f"Диагностика · {exam.upper()} · {subject}".strip(" ·")
    return HistoryItem(
        id=session.id,
        activity_type="diagnostic",
        type="diagnostic",
        created_at=session.created_at,
        updated_at=session.updated_at,
        last_activity_at=session.completed_at or session.updated_at,
        subject_code=session.subject_code,
        exam_type=session.exam_type,
        topic_id=None,
        topic_title=None,
        task_id=None,
        task_statement_preview=None,
        title=title,
        result=result,
        result_label=_DIAGNOSTIC_RESULT_LABELS[result],
        is_correct=None,
        score=None,
        status=session.status,
        mode=None,
        duration_ms=duration,
        attempts_count=None,
        hints_used=None,
        answered_count=int(session.answered_count or 0),
        correct_count=int(session.correct_count or 0),
        readiness_percent=fields["readiness_percent"],
        summary=fields["summary"],
    )


# ---------------------------------------------------------------------------
# Список истории
# ---------------------------------------------------------------------------
async def list_history(
    db: AsyncSession,
    user: User,
    *,
    activity_type: str = "all",
    subject_code: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    topic_id: int | None = None,
    result: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
    history_days: int | None = None,
    now: datetime | None = None,
) -> HistoryListOut:
    """GET /history → объединённый список с фильтрами и плановой границей."""
    current = now or utcnow()
    uid = user.id
    kind = _normalize_activity_type(activity_type, allow_all=True)
    result_filter = _normalize_result(result)
    if date_from is not None and date_to is not None and date_from > date_to:
        raise validation_error(
            message="Дата начала периода позже даты окончания.",
            details=[{"field": "date_from", "message": "date_from не может быть больше date_to."}],
        )
    safe_limit = max(1, min(int(limit), 100))
    safe_offset = max(0, int(offset))
    days = await resolve_history_days(db, user, history_days)
    cutoff = current - timedelta(days=days)
    start, end = _date_window(date_from, date_to)
    subject = subject_code.strip().lower() if subject_code else None
    query = q.strip().casefold() if q else ""
    topic_filter = int(topic_id) if topic_id is not None else None

    candidates: list[tuple[HistoryItem, str]] = []

    # --- standalone task attempts (reverted и tutor-дубли исключены) ---
    if kind in ("all", "task_attempt"):
        stmt = (
            select(TaskAttempt, Task, Topic)
            .join(Task, Task.id == TaskAttempt.task_id)
            .join(Topic, Topic.id == Task.topic_id)
            .where(
                TaskAttempt.user_id == uid,
                TaskAttempt.reverted_at.is_(None),
                TaskAttempt.source == "standalone",
            )
        )
        if subject:
            stmt = stmt.where(Task.subject_code == subject)
        if topic_filter is not None:
            stmt = stmt.where(Task.topic_id == topic_filter)
        if start is not None:
            stmt = stmt.where(TaskAttempt.created_at >= start)
        if end is not None:
            stmt = stmt.where(TaskAttempt.created_at < end)
        rows = (await db.execute(stmt.order_by(TaskAttempt.created_at.desc()))).all()
        for attempt, task, topic in rows:
            item = _attempt_item(attempt, task, topic)
            if not _result_matches("task_attempt", item.result, item.is_correct, result_filter):
                continue
            text = _attempt_search_text(attempt, task, topic)
            if query and query not in text:
                continue
            candidates.append((item, text))

    # --- tutor sessions (все статусы; сообщения загружаются selectin) ---
    if kind in ("all", "tutor_session"):
        stmt = (
            select(TutorSession, Task, Topic)
            .join(Task, Task.id == TutorSession.task_id)
            .join(Topic, Topic.id == Task.topic_id)
            .where(TutorSession.user_id == uid)
        )
        if subject:
            stmt = stmt.where(Task.subject_code == subject)
        if topic_filter is not None:
            stmt = stmt.where(Task.topic_id == topic_filter)
        if start is not None:
            stmt = stmt.where(TutorSession.created_at >= start)
        if end is not None:
            stmt = stmt.where(TutorSession.created_at < end)
        rows = (await db.execute(stmt.order_by(TutorSession.created_at.desc()))).all()
        for session, task, topic in rows:
            item = _tutor_item(session, task, topic)
            if not _result_matches("tutor_session", item.result, item.is_correct, result_filter):
                continue
            text = _tutor_search_text(session, task, topic)
            if query and query not in text:
                continue
            candidates.append((item, text))

    # --- diagnostics (topic/q ищутся по ответам и заданиям) ---
    if kind in ("all", "diagnostic"):
        stmt = select(DiagnosticSession).where(DiagnosticSession.user_id == uid)
        if subject:
            stmt = stmt.where(DiagnosticSession.subject_code == subject)
        if start is not None:
            stmt = stmt.where(DiagnosticSession.created_at >= start)
        if end is not None:
            stmt = stmt.where(DiagnosticSession.created_at < end)
        sessions = (
            await db.scalars(stmt.order_by(DiagnosticSession.created_at.desc()))
        ).all()
        answers_by_session: dict[uuid.UUID, list[tuple[DiagnosticAnswer, Task, Topic]]] = {}
        if sessions:
            session_ids = [session.id for session in sessions]
            answer_rows = (
                await db.execute(
                    select(DiagnosticAnswer, Task, Topic)
                    .join(Task, Task.id == DiagnosticAnswer.task_id)
                    .join(Topic, Topic.id == Task.topic_id)
                    .where(DiagnosticAnswer.session_id.in_(session_ids))
                    .order_by(DiagnosticAnswer.position.asc(), DiagnosticAnswer.created_at.asc())
                )
            ).all()
            for answer, task, topic in answer_rows:
                answers_by_session.setdefault(answer.session_id, []).append((answer, task, topic))
        for session in sessions:
            session_answers = answers_by_session.get(session.id, [])
            if topic_filter is not None and not any(
                task.topic_id == topic_filter for _answer, task, _topic in session_answers
            ):
                continue
            item = _diagnostic_item(session)
            if not _result_matches("diagnostic", item.result, item.is_correct, result_filter):
                continue
            text = _diagnostic_search_text(session, session_answers)
            if query and query not in text:
                continue
            candidates.append((item, text))

    # --- плановая граница history_days ---
    excluded = 0
    accessible: list[HistoryItem] = []
    for item, _text in candidates:
        if item.created_at is not None and item.created_at < cutoff:
            excluded += 1
        else:
            accessible.append(item)

    accessible.sort(key=lambda it: (it.created_at, str(it.id)), reverse=True)
    total = len(accessible)
    page = accessible[safe_offset : safe_offset + safe_limit]
    return HistoryListOut(
        items=page,
        total=total,
        limit=safe_limit,
        offset=safe_offset,
        has_more=safe_offset + len(page) < total,
        history_days=days,
        history_limited=excluded > 0,
        history_cutoff=cutoff if excluded > 0 else None,
    )


# ---------------------------------------------------------------------------
# Детали истории
# ---------------------------------------------------------------------------
def _history_expired(item_created_at: datetime, cutoff: datetime, days: int) -> AppError:
    from app.core.config import get_settings
    billing_on = bool(get_settings().billing_enabled)
    message = (
        f"Запись истории старше {days} дн. недоступна."
        + (" Оформите подписку, чтобы открыть её." if billing_on else " Период истории ограничен настройками сервиса.")
    )
    record_date = _local_naive_utc(item_created_at).date().isoformat()
    # 402 history_expired: по EXTENSION_SPEC §2.4 details — объект.
    # BillingError (если billing подключён) отдаёт объект как есть; иначе — список.
    try:
        from app.services.billing.errors import BillingError
    except Exception:  # noqa: BLE001 - billing опционален для истории
        BillingError = None  # type: ignore[assignment,misc]
    if BillingError is not None:
        return BillingError(
            "history_expired",
            message,
            402,
            details={
                "metric": "history_days",
                "limit": days,
                "period": "history",
                "resets_at": None,
                "used": None,
                "upgrade_required": billing_on,
                "message": message,
                "history_days": days,
                "cutoff": _iso(cutoff),
                "record_date": item_created_at.astimezone(timezone.utc).date().isoformat(),
            },
        )
    return AppError(
        "history_expired",
        message,
        402,
        details=[
            {
                "field": "history",
                "message": message,
                "history_days": days,
                "upgrade_required": billing_on,
                "record_date": record_date,
                "cutoff": _iso(cutoff),
            }
        ],
    )


async def _tutor_detail(
    db: AsyncSession, user: User, item_id: uuid.UUID, *, days: int, cutoff: datetime
) -> HistoryDetailOut:
    session = await db.scalar(
        select(TutorSession).where(
            TutorSession.id == item_id, TutorSession.user_id == user.id
        )
    )
    if session is None:
        raise not_found("history_item_not_found", "Запись истории не найдена.")
    if session.created_at < cutoff:
        raise _history_expired(session.created_at, cutoff, days)

    task = session.task
    topic = getattr(task, "topic", None) if task is not None else None
    answer: TaskAnswer | None = getattr(task, "answer", None) if task is not None else None
    source: TaskSource | None = getattr(task, "source", None) if task is not None else None
    task_source = _task_source_dict(source)

    messages = list(session.messages or [])
    attempts = (
        await db.scalars(
            select(TaskAttempt)
            .where(
                TaskAttempt.tutor_session_id == session.id,
                TaskAttempt.user_id == user.id,
            )
            .order_by(TaskAttempt.created_at.asc(), TaskAttempt.id.asc())
        )
    ).all()
    attempt_dicts: list[HistoryAttemptOut] = []
    for attempt in attempts:
        verification, _vr = _attempt_verification(attempt, None)
        attempt_dicts.append(
            HistoryAttemptOut(
                id=attempt.id,
                task_id=attempt.task_id,
                answer=attempt.answer,
                reasoning=attempt.reasoning,
                normalized_answer=attempt.normalized_answer,
                is_correct=bool(attempt.is_correct),
                score=float(attempt.score or 0.0),
                error_type=attempt.error_type,
                mode=attempt.mode,
                source=attempt.source,
                feedback=attempt.feedback,
                response_time_ms=attempt.response_time_ms,
                duration_ms=attempt.duration_ms
                if attempt.duration_ms is not None
                else attempt.response_time_ms,
                verification_method=attempt.verification_method,
                verification_confidence=attempt.verification_confidence,
                verification=verification,
                reverted_at=attempt.reverted_at,
                created_at=attempt.created_at,
                updated_at=attempt.updated_at,
            )
        )

    message_dicts: list[HistoryMessageOut] = []
    collected_sources: list[Any] = []
    for message in messages:
        message_sources = list(message.sources or [])
        collected_sources.extend(message_sources)
        message_dicts.append(
            HistoryMessageOut(
                id=message.id,
                role=message.role,
                kind=message.kind,
                content=message.content,
                hint=message.hint,
                explanation=message.explanation,
                next_question=message.next_question,
                status=message.status,
                progress=message.progress,
                sources=message_sources,
                evaluation=message.evaluation if isinstance(message.evaluation, dict) else None,
                eval=message.evaluation if isinstance(message.evaluation, dict) else None,
                verification=message.verification if isinstance(message.verification, dict) else None,
                model=message.model,
                prompt_version=message.prompt_version,
                provider=message.provider,
                response_time_ms=message.response_time_ms,
                task_attempt_id=message.task_attempt_id,
                created_at=message.created_at,
            )
        )

    def _last_message_attr(attr: str) -> Any:
        for message in reversed(messages):
            value = getattr(message, attr, None)
            if value:
                return value
        return None

    latest_verification: dict[str, Any] | None = None
    for message in reversed(messages):
        if message.role == "assistant" and isinstance(message.verification, dict):
            latest_verification = message.verification
            break
    verification_row = await _load_verification_result(db, tutor_session_id=session.id)
    verification_result = _verification_result_dict(verification_row) if verification_row else None
    if latest_verification is None and verification_result is not None:
        latest_verification = verification_result

    last_activity = _session_last_activity(session)
    duration = _compute_duration_ms(
        explicit=session.duration_ms,
        started_at=session.created_at,
        ended_at=last_activity,
        response_times=[message.response_time_ms for message in messages],
    )
    result = _tutor_result(session.status)
    is_correct = True if result == "solved" else (False if result == "solution_shown" else None)

    if collected_sources:
        sources = _dedupe_sources(collected_sources)
    elif task_source is not None:
        sources = [task_source]
    else:
        sources = []

    return HistoryDetailOut(
        activity_type="tutor_session",
        id=session.id,
        created_at=session.created_at,
        updated_at=session.updated_at,
        last_activity_at=last_activity,
        subject_code=task.subject_code if task is not None else None,
        exam_type=task.exam_type if task is not None else None,
        topic_id=task.topic_id if task is not None else None,
        topic_title=topic.title if topic is not None else None,
        task_id=task.id if task is not None else None,
        task_statement=task.statement if task is not None else None,
        task=_task_brief(task, topic) if task is not None else None,
        result=result,
        result_label=_TUTOR_RESULT_LABELS[result],
        is_correct=is_correct,
        score=None,
        status=session.status,
        mode=session.mode,
        summary=None,
        duration_ms=duration,
        attempts_count=int(session.attempts or 0),
        hints_used=int(session.hints_used or 0),
        help_level=int(session.help_level or 0),
        progress=int(session.progress or 0),
        current_step=int(session.current_step or 1),
        messages=message_dicts,
        attempts=attempt_dicts,
        model=_last_message_attr("model"),
        prompt_version=_last_message_attr("prompt_version"),
        provider=_last_message_attr("provider"),
        verification_status=session.verification_status,
        verification=latest_verification,
        reference_answer=answer.correct_answer if answer is not None else None,
        correct_answer=answer.correct_answer if answer is not None else None,
        solution=answer.solution if answer is not None else None,
        concept_explanation=answer.concept_explanation if answer is not None else None,
        hint_ladder=list(answer.hint_ladder or []) if answer is not None else [],
        criteria=answer.criteria if answer is not None else None,
        sources=sources,
        task_source=task_source,
        verification_result=verification_result,
    )


async def _attempt_detail(
    db: AsyncSession, user: User, item_id: uuid.UUID, *, days: int, cutoff: datetime
) -> HistoryDetailOut:
    row = (
        await db.execute(
            select(TaskAttempt, Task, Topic)
            .join(Task, Task.id == TaskAttempt.task_id)
            .join(Topic, Topic.id == Task.topic_id)
            .where(TaskAttempt.id == item_id, TaskAttempt.user_id == user.id)
        )
    ).first()
    if row is None:
        raise not_found("history_item_not_found", "Запись истории не найдена.")
    attempt, task, topic = row
    if attempt.created_at < cutoff:
        raise _history_expired(attempt.created_at, cutoff, days)

    answer: TaskAnswer | None = getattr(task, "answer", None)
    source: TaskSource | None = getattr(task, "source", None)
    task_source = _task_source_dict(source)
    verification_row = await _load_verification_result(db, attempt_id=attempt.id)
    verification, verification_result = _attempt_verification(attempt, verification_row)
    result = _attempt_result(attempt)
    duration = _compute_duration_ms(
        explicit=attempt.duration_ms,
        started_at=None,
        ended_at=None,
        response_times=[attempt.response_time_ms],
    )
    return HistoryDetailOut(
        activity_type="task_attempt",
        id=attempt.id,
        created_at=attempt.created_at,
        updated_at=attempt.updated_at,
        last_activity_at=attempt.updated_at,
        subject_code=task.subject_code,
        exam_type=task.exam_type,
        topic_id=task.topic_id,
        topic_title=topic.title,
        task_id=task.id,
        task_statement=task.statement,
        task=_task_brief(task, topic),
        result=result,
        result_label=_ATTEMPT_RESULT_LABELS[result],
        is_correct=bool(attempt.is_correct),
        score=float(attempt.score or 0.0),
        status=result,
        mode=attempt.mode,
        summary=None,
        duration_ms=duration,
        response_time_ms=attempt.response_time_ms,
        answer=attempt.answer,
        reasoning=attempt.reasoning,
        normalized_answer=attempt.normalized_answer,
        error_type=attempt.error_type,
        source=attempt.source,
        feedback=attempt.feedback,
        reverted_at=attempt.reverted_at,
        correct_answer=answer.correct_answer if answer is not None else None,
        reference_answer=answer.correct_answer if answer is not None else None,
        solution=answer.solution if answer is not None else None,
        concept_explanation=answer.concept_explanation if answer is not None else None,
        hint_ladder=list(answer.hint_ladder or []) if answer is not None else [],
        criteria=answer.criteria if answer is not None else None,
        sources=[task_source] if task_source is not None else [],
        task_source=task_source,
        verification_method=attempt.verification_method,
        verification_confidence=attempt.verification_confidence,
        verification=verification,
        verification_result=verification_result,
    )


async def _diagnostic_detail(
    db: AsyncSession, user: User, item_id: uuid.UUID, *, days: int, cutoff: datetime
) -> HistoryDetailOut:
    session = await db.scalar(
        select(DiagnosticSession).where(
            DiagnosticSession.id == item_id, DiagnosticSession.user_id == user.id
        )
    )
    if session is None:
        raise not_found("history_item_not_found", "Запись истории не найдена.")
    if session.created_at < cutoff:
        raise _history_expired(session.created_at, cutoff, days)

    answer_rows = (
        await db.execute(
            select(DiagnosticAnswer, Task, Topic)
            .join(Task, Task.id == DiagnosticAnswer.task_id)
            .join(Topic, Topic.id == Task.topic_id)
            .where(DiagnosticAnswer.session_id == session.id)
            .order_by(DiagnosticAnswer.position.asc(), DiagnosticAnswer.created_at.asc())
        )
    ).all()
    answers: list[DiagnosticAnswerDetailOut] = []
    for answer, task, topic in answer_rows:
        task_answer: TaskAnswer | None = getattr(task, "answer", None)
        answers.append(
            DiagnosticAnswerDetailOut(
                id=answer.id,
                position=answer.position,
                task_id=answer.task_id,
                task_statement=task.statement,
                topic_id=task.topic_id,
                topic_title=topic.title,
                user_answer=answer.answer,
                answer=answer.answer,
                correct_answer=task_answer.correct_answer if task_answer is not None else None,
                is_correct=bool(answer.is_correct),
                score=float(answer.score or 0.0),
                error_type=answer.error_type,
                response_time_ms=answer.response_time_ms,
                created_at=answer.created_at,
                solution=task_answer.solution if task_answer is not None else None,
                explanation=task_answer.concept_explanation if task_answer is not None else None,
            )
        )

    result_data = session.result if isinstance(session.result, dict) else None
    fields = _diagnostic_summary_fields(session)
    result = session.status if session.status in _DIAGNOSTIC_RESULT_LABELS else "in_progress"
    duration = _compute_duration_ms(
        explicit=None,
        started_at=session.started_at or session.created_at,
        ended_at=session.completed_at,
        response_times=[a.response_time_ms for a, _task, _topic in answer_rows],
    )
    plan_id_raw = (result_data or {}).get("plan_id")
    plan_id: uuid.UUID | None = None
    if plan_id_raw:
        try:
            plan_id = uuid.UUID(str(plan_id_raw))
        except (TypeError, ValueError):
            plan_id = None

    return HistoryDetailOut(
        activity_type="diagnostic",
        id=session.id,
        created_at=session.created_at,
        updated_at=session.updated_at,
        last_activity_at=session.completed_at or session.updated_at,
        subject_code=session.subject_code,
        exam_type=session.exam_type,
        topic_id=None,
        topic_title=None,
        task_id=None,
        task_statement=None,
        task=None,
        result=result,
        result_label=_DIAGNOSTIC_RESULT_LABELS[result],
        is_correct=None,
        score=None,
        status=session.status,
        mode=None,
        summary=fields["summary"],
        duration_ms=duration,
        total_questions=int(session.total_questions or 0),
        answered_count=int(session.answered_count or 0),
        correct_count=int(session.correct_count or 0),
        time_limit_seconds=int(session.time_limit_seconds or 0),
        ability_estimate=float(session.ability_estimate or 0.0),
        readiness_percent=fields["readiness_percent"],
        readiness_level=fields["readiness_level"],
        overall_level=fields["overall_level"],
        confidence=fields["confidence"],
        confidence_score=fields["confidence_score"],
        stop_reason=fields["stop_reason"],
        started_at=session.started_at,
        completed_at=session.completed_at,
        answers=answers,
        diagnostic_result=result_data,
        critical_gaps=list(fields["critical_gaps"] or []),
        plan_id=plan_id,
    )


async def get_history_detail(
    db: AsyncSession,
    user: User,
    activity_type: str,
    item_id: uuid.UUID,
    *,
    history_days: int | None = None,
    now: datetime | None = None,
) -> HistoryDetailOut:
    """GET /history/{activity_type}/{id} (ownership + history_days)."""
    current = now or utcnow()
    kind = _normalize_activity_type(activity_type, allow_all=False)
    days = await resolve_history_days(db, user, history_days)
    cutoff = current - timedelta(days=days)
    if kind == "tutor_session":
        return await _tutor_detail(db, user, item_id, days=days, cutoff=cutoff)
    if kind == "task_attempt":
        return await _attempt_detail(db, user, item_id, days=days, cutoff=cutoff)
    return await _diagnostic_detail(db, user, item_id, days=days, cutoff=cutoff)


# ---------------------------------------------------------------------------
# Ошибки (user_mistakes)
# ---------------------------------------------------------------------------
_RECOMMENDED_ACTIONS: dict[str, str] = {
    "concept": "Повторите теорию по теме и разберите решение задания шаг за шагом.",
    "calculation": "Потренируйте вычисления и проверяйте каждый шаг решения.",
    "formula": "Повторите формулы по теме и выпишите их в шпаргалку.",
    "logic": "Разберите условие по шагам и проверьте логику решения.",
    "inattention": "Внимательно перечитайте условие и проверьте ответ перед отправкой.",
    "incomplete": "Убедитесь, что ответ полный и записан в нужном формате.",
    "unknown": "Разберите решение задания и попробуйте решить его снова.",
}
_DEFAULT_RECOMMENDATION = "Разберите решение задания и попробуйте решить его снова."


def _mistake_status(mistake: UserMistake) -> str:
    return "resolved" if mistake.resolved_at is not None else "open"


def _recommended_action(error_type: str | None) -> str:
    return _RECOMMENDED_ACTIONS.get(str(error_type or ""), _DEFAULT_RECOMMENDATION)


async def _mistake_attempt_stats(
    db: AsyncSession, user_id: uuid.UUID, task_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """attempts_count + last attempt per task (non-reverted)."""
    stats: dict[uuid.UUID, dict[str, Any]] = {}
    if not task_ids:
        return stats
    rows = (
        await db.execute(
            select(
                TaskAttempt.task_id,
                func.count(TaskAttempt.id),
                func.max(TaskAttempt.created_at),
            )
            .where(
                TaskAttempt.user_id == user_id,
                TaskAttempt.reverted_at.is_(None),
                TaskAttempt.task_id.in_(list(task_ids)),
            )
            .group_by(TaskAttempt.task_id)
        )
    ).all()
    for task_id, count, last_at in rows:
        stats[task_id] = {"attempts_count": int(count or 0), "last_attempt_at": last_at}
    return stats


def _mistake_out(
    mistake: UserMistake,
    task: Task,
    topic: Topic,
    stat: dict[str, Any] | None,
) -> MistakeOut:
    preview = statement_preview(task.statement, 160)
    status = _mistake_status(mistake)
    attempts_count = int((stat or {}).get("attempts_count") or 0)
    if attempts_count <= 0:
        attempts_count = int(mistake.wrong_count or 0)
    last_attempt = (stat or {}).get("last_attempt_at") or mistake.last_wrong_at
    if mistake.last_wrong_at is not None and last_attempt is not None:
        last_attempt = max(last_attempt, mistake.last_wrong_at)
    return MistakeOut(
        id=mistake.id,
        task_id=mistake.task_id,
        topic_id=mistake.topic_id,
        topic_title=topic.title,
        subject_code=task.subject_code,
        task_statement_preview=preview,
        statement_preview=preview,
        error_type=mistake.error_type,
        wrong_count=int(mistake.wrong_count or 0),
        attempts_count=attempts_count,
        last_attempt_at=last_attempt,
        last_wrong_at=mistake.last_wrong_at,
        status=status,  # type: ignore[arg-type]
        resolved_at=mistake.resolved_at,
        recommended_action=_recommended_action(mistake.error_type),
        created_at=mistake.created_at,
        updated_at=mistake.updated_at,
    )


async def list_mistakes(
    db: AsyncSession,
    user: User,
    *,
    status: str = "all",
    subject_code: str | None = None,
    topic_id: int | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    now: datetime | None = None,
) -> MistakeListOut:
    """GET /mistakes (и родительский ``.../mistakes`` через family-сервис)."""
    current = now or utcnow()
    status_key = str(status or "all").strip().lower()
    if status_key not in ("all", "open", "resolved"):
        raise validation_error(
            message="Недопустимый статус ошибки.",
            details=[{"field": "status", "message": "Допустимые значения: all, open, resolved."}],
        )
    safe_limit = max(1, min(int(limit), 100))
    safe_offset = max(0, int(offset))
    subject = subject_code.strip().lower() if subject_code else None
    query = q.strip().casefold() if q else ""

    stmt = (
        select(UserMistake, Task, Topic)
        .join(Task, Task.id == UserMistake.task_id)
        .join(Topic, Topic.id == UserMistake.topic_id)
        .where(UserMistake.user_id == user.id)
    )
    if subject:
        stmt = stmt.where(Task.subject_code == subject)
    if topic_id is not None:
        stmt = stmt.where(UserMistake.topic_id == int(topic_id))
    rows = (await db.execute(stmt)).all()

    filtered: list[tuple[UserMistake, Task, Topic]] = []
    for mistake, task, topic in rows:
        if query:
            haystack = _fold(
                " ".join(
                    str(part)
                    for part in (
                        task.statement,
                        task.slug,
                        topic.title,
                        mistake.error_type,
                        _recommended_action(mistake.error_type),
                    )
                    if part
                )
            )
            if query not in haystack:
                continue
        filtered.append((mistake, task, topic))

    open_count = sum(1 for mistake, _t, _tp in filtered if mistake.resolved_at is None)
    resolved_count = len(filtered) - open_count
    selected: list[tuple[UserMistake, Task, Topic]] = []
    for mistake, task, topic in filtered:
        state = _mistake_status(mistake)
        if status_key != "all" and state != status_key:
            continue
        selected.append((mistake, task, topic))

    # Сначала открытые, затем по последней ошибке (свежие выше).
    selected.sort(
        key=lambda row: (
            0 if row[0].resolved_at is None else 1,
            -(row[0].last_wrong_at.timestamp() if row[0].last_wrong_at else 0.0),
            str(row[0].id),
        )
    )
    total = len(selected)
    page = selected[safe_offset : safe_offset + safe_limit]
    stats = await _mistake_attempt_stats(db, user.id, [row[0].task_id for row in page])
    items = [
        _mistake_out(mistake, task, topic, stats.get(mistake.task_id))
        for mistake, task, topic in page
    ]
    return MistakeListOut(
        items=items,
        total=total,
        limit=safe_limit,
        offset=safe_offset,
        has_more=safe_offset + len(items) < total,
        open_count=open_count,
        resolved_count=resolved_count,
        generated_at=current,
    )


async def resolve_mistake(
    db: AsyncSession, user: User, mistake_id: uuid.UUID
) -> MistakeOut:
    """POST /mistakes/{id}/resolve — только своя ошибка; идемпотентно."""
    mistake = await db.scalar(
        select(UserMistake).where(
            UserMistake.id == mistake_id, UserMistake.user_id == user.id
        )
    )
    if mistake is None:
        raise not_found("mistake_not_found", "Ошибка не найдена.")
    if mistake.resolved_at is None:
        now = utcnow()
        mistake.resolved_at = now
        mistake.updated_at = now
        await db.commit()
        await db.refresh(mistake)
    row = (
        await db.execute(
            select(UserMistake, Task, Topic)
            .join(Task, Task.id == UserMistake.task_id)
            .join(Topic, Topic.id == UserMistake.topic_id)
            .where(UserMistake.id == mistake.id, UserMistake.user_id == user.id)
        )
    ).first()
    if row is None:  # pragma: no cover - задача не должна исчезать
        raise not_found("mistake_not_found", "Ошибка не найдена.")
    mistake_row, task, topic = row
    stats = await _mistake_attempt_stats(db, user.id, [mistake_row.task_id])
    return _mistake_out(mistake_row, task, topic, stats.get(mistake_row.task_id))


__all__ = [
    "EffectiveLimits",
    "FREE_FEATURES",
    "FREE_LIMITS",
    "get_effective_limits",
    "get_history_detail",
    "list_history",
    "list_mistakes",
    "resolve_history_days",
    "resolve_mistake",
]
