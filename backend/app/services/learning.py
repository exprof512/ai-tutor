"""Попытки и производные агрегаты: knowledge_map, user_mistakes, learning_progress, план.

Публичный интерфейс для ai-rag:
    record_task_attempt(...)  — проверить ответ, записать попытку, обновить агрегаты
    revert_attempt(...)       — rewind: пометить reverted_at и пересчитать агрегаты
    recompute_topic_mastery(...) — пересчитать mastery темы
Все функции НЕ коммитят по умолчанию (commit=False); транзакцией управляет
вызывающий (tutor-ход может откатиться при ошибке AI).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import (
    DiagnosticAnswer,
    DiagnosticSession,
    KnowledgeMap,
    LearningProgress,
    Task,
    TaskAttempt,
    Topic,
    User,
    UserMistake,
)
from app.services.answers import CheckResult, evaluate_answer
from app.services.domain.scoring import (
    MasteryEvidence,
    MasterySnapshot,
    accuracy_percent,
    compute_mastery,
    status_for_mastery,
)

ERROR_TYPES = {"concept", "calculation", "formula", "logic", "inattention", "incomplete", "unknown"}
ATTEMPT_MODES = {"learning", "practice", "exam"}
ATTEMPT_SOURCES = {"standalone", "tutor"}


@dataclass
class AttemptOutcome:
    """Результат record_task_attempt (для роута / tutor-сервиса)."""

    attempt: TaskAttempt
    is_correct: bool
    score: float
    correct_answer: str
    solution: str
    criteria: dict[str, Any] | None
    error_type: str | None
    feedback: str
    normalized_answer: str
    topic_mastery: MasterySnapshot | None
    plan_updated: bool
    reasoning: str | None = None
    verification: dict[str, Any] | None = None


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def _utc_day(value: datetime) -> date:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).date()


# ---------------------------------------------------------------------------
# Пересчёт агрегатов
# ---------------------------------------------------------------------------
async def recompute_topic_mastery(
    db: AsyncSession, user_id: uuid.UUID, topic_id: int
) -> MasterySnapshot | None:
    """Пересчитать knowledge_map по активным попыткам + последней диагностике.

    Учитываются:
    * активные (reverted_at IS NULL) task_attempts по заданиям темы — все режимы;
    * ответы последней завершённой диагностики пользователя по этой теме
      (диагностика другого экзамена не учитывается — тема принадлежит своему exam_type).
    """
    topic = await db.get(Topic, topic_id)
    if topic is None:
        return None

    attempt_rows = (
        await db.scalars(
            select(TaskAttempt)
            .join(Task, Task.id == TaskAttempt.task_id)
            .where(
                TaskAttempt.user_id == user_id,
                TaskAttempt.reverted_at.is_(None),
                Task.topic_id == topic_id,
            )
            .order_by(TaskAttempt.created_at.asc(), TaskAttempt.id.asc())
        )
    ).all()

    evidence: list[MasteryEvidence] = [
        MasteryEvidence(
            score=float(row.score), is_correct=bool(row.is_correct), created_at=row.created_at
        )
        for row in attempt_rows
    ]

    diagnostic = await db.scalar(
        select(DiagnosticSession)
        .where(
            DiagnosticSession.user_id == user_id,
            DiagnosticSession.status == "completed",
            DiagnosticSession.exam_type == topic.exam_type,
            DiagnosticSession.subject_code == topic.subject_code,
        )
        .order_by(DiagnosticSession.completed_at.desc(), DiagnosticSession.created_at.desc())
        .limit(1)
    )
    if diagnostic is not None:
        diag_rows = (
            await db.scalars(
                select(DiagnosticAnswer)
                .join(Task, Task.id == DiagnosticAnswer.task_id)
                .where(DiagnosticAnswer.session_id == diagnostic.id, Task.topic_id == topic_id)
                .order_by(DiagnosticAnswer.position.asc())
            )
        ).all()
        evidence.extend(
            MasteryEvidence(
                score=float(row.score),
                is_correct=bool(row.is_correct),
                created_at=row.created_at,
            )
            for row in diag_rows
        )

    snapshot = compute_mastery(evidence)
    knowledge = await db.scalar(
        select(KnowledgeMap).where(
            KnowledgeMap.user_id == user_id, KnowledgeMap.topic_id == topic_id
        )
    )
    if snapshot.attempts == 0:
        if knowledge is not None:
            await db.delete(knowledge)
            await db.flush()
        return snapshot

    if knowledge is None:
        knowledge = KnowledgeMap(user_id=user_id, topic_id=topic_id)
        db.add(knowledge)
    knowledge.attempts = snapshot.attempts
    knowledge.correct = snapshot.correct
    knowledge.mastery = snapshot.mastery
    knowledge.confidence = snapshot.confidence
    knowledge.status = snapshot.status
    knowledge.last_attempt_at = snapshot.last_attempt_at
    await db.flush()
    return snapshot


async def recompute_knowledge_for_exam(
    db: AsyncSession, user_id: uuid.UUID, exam_type: str, subject_code: str
) -> None:
    """Пересчитать knowledge_map по всем темам экзамена (например, после диагностики)."""
    topic_ids = (
        await db.scalars(
            select(Topic.id)
            .where(Topic.exam_type == exam_type, Topic.subject_code == subject_code)
            .order_by(Topic.order_index.asc(), Topic.id.asc())
        )
    ).all()
    for topic_id in topic_ids:
        await recompute_topic_mastery(db, user_id, topic_id)


async def recompute_user_mistakes(
    db: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID
) -> UserMistake | None:
    """Синхронизировать user_mistakes по активным попыткам задания."""
    task = await db.get(Task, task_id)
    if task is None:
        return None
    rows = (
        await db.scalars(
            select(TaskAttempt)
            .where(
                TaskAttempt.user_id == user_id,
                TaskAttempt.task_id == task_id,
                TaskAttempt.reverted_at.is_(None),
            )
            .order_by(TaskAttempt.created_at.asc(), TaskAttempt.id.asc())
        )
    ).all()
    existing = await db.scalar(
        select(UserMistake).where(UserMistake.user_id == user_id, UserMistake.task_id == task_id)
    )
    wrong = [row for row in rows if not row.is_correct]
    if not wrong:
        if existing is not None:
            await db.delete(existing)
            await db.flush()
        return None

    latest_wrong = wrong[-1]
    last_attempt = rows[-1]
    if existing is None:
        existing = UserMistake(
            user_id=user_id,
            task_id=task_id,
            topic_id=task.topic_id,
            error_type=latest_wrong.error_type or "unknown",
            wrong_count=len(wrong),
            last_wrong_at=latest_wrong.created_at,
        )
        db.add(existing)
    else:
        existing.topic_id = task.topic_id
        existing.error_type = latest_wrong.error_type or "unknown"
        existing.wrong_count = len(wrong)
        existing.last_wrong_at = latest_wrong.created_at
    existing.resolved_at = last_attempt.created_at if last_attempt.is_correct else None
    await db.flush()
    return existing


async def recompute_daily_progress(db: AsyncSession, user_id: uuid.UUID, day: date) -> None:
    """Пересчитать learning_progress за UTC-день по активным попыткам."""
    start, end = _day_bounds(day)
    rows = (
        await db.scalars(
            select(TaskAttempt).where(
                TaskAttempt.user_id == user_id,
                TaskAttempt.reverted_at.is_(None),
                TaskAttempt.created_at >= start,
                TaskAttempt.created_at < end,
            )
        )
    ).all()
    attempts = len(rows)
    correct = sum(1 for row in rows if row.is_correct)
    study_minutes = int(round(sum((row.response_time_ms or 0) for row in rows) / 60000))
    existing = await db.scalar(
        select(LearningProgress).where(
            LearningProgress.user_id == user_id, LearningProgress.activity_date == day
        )
    )
    if attempts == 0:
        if existing is not None:
            await db.delete(existing)
            await db.flush()
        return
    if existing is None:
        existing = LearningProgress(user_id=user_id, activity_date=day)
        db.add(existing)
    existing.attempts = attempts
    existing.correct = correct
    existing.study_minutes = study_minutes
    await db.flush()


# ---------------------------------------------------------------------------
# Публичный helper для standalone и tutor
# ---------------------------------------------------------------------------
async def record_task_attempt(
    db: AsyncSession,
    user: User,
    task: Task,
    answer: str,
    *,
    reasoning: str | None = None,
    mode: str = "practice",
    response_time_ms: int | None = None,
    source: str = "standalone",
    tutor_session_id: uuid.UUID | None = None,
    feedback: str | None = None,
    error_type: str | None = None,
    score_override: float | None = None,
    created_at: datetime | None = None,
    hints_used: int = 0,
    commit: bool = False,
) -> AttemptOutcome:
    """Проверить ответ и записать попытку со всеми производными.

    * Детерминированный чекер авторитетен для ``is_correct``.
    * ``error_type``/``feedback`` от Evaluator используются только при неверном ответе.
    * ``score_override`` (0..1) — частичный балл Evaluator при неверном ответе;
      при верном ответе всегда 1.0.
    * Не коммитит, если ``commit=False`` (по умолчанию). Делает flush, поэтому
      ``attempt.id`` доступен сразу.
    """
    if mode not in ATTEMPT_MODES:
        raise ValueError(f"Недопустимый режим попытки: {mode!r}")
    if source not in ATTEMPT_SOURCES:
        raise ValueError(f"Недопустимый источник попытки: {source!r}")

    check: CheckResult = evaluate_answer(task, answer)
    answer_row = task.answer
    assert answer_row is not None  # evaluate_answer уже проверил
    is_correct = bool(check.is_correct)

    final_error_type: str | None
    if is_correct:
        final_error_type = None
        final_score = 1.0
    else:
        candidate = error_type if error_type in ERROR_TYPES else None
        final_error_type = candidate or check.error_type or "unknown"
        if score_override is not None:
            try:
                final_score = min(1.0, max(0.0, float(score_override)))
            except (TypeError, ValueError):
                final_score = float(check.score)
        else:
            final_score = float(check.score)

    given_feedback = feedback.strip() if isinstance(feedback, str) and feedback.strip() else None
    final_feedback = given_feedback or check.feedback
    now = created_at or utcnow()

    attempt = TaskAttempt(
        user_id=user.id,
        task_id=task.id,
        tutor_session_id=tutor_session_id,
        answer=answer,
        reasoning=(reasoning.strip()[:4000] if isinstance(reasoning, str) and reasoning.strip() else None),
        normalized_answer=check.normalized_answer,
        is_correct=is_correct,
        score=final_score,
        error_type=final_error_type,
        mode=mode,
        response_time_ms=response_time_ms,
        source=source,
        feedback=final_feedback,
        created_at=now,
        updated_at=now,
    )
    db.add(attempt)
    await db.flush()

    # Extension v2: независимая проверка ответа (эталон + SymPy-правила и т.д.).
    verification_dict: dict[str, Any] | None = None
    try:
        from app.services.verification import verify_task_answer

        async with db.begin_nested():
            verification = await verify_task_answer(
                db,
                task,
                answer,
                user_id=user.id,
                attempt_id=attempt.id,
                tutor_session_id=tutor_session_id,
            )
            verification_dict = verification.to_dict()
    except Exception:  # pragma: no cover - верификация не должна ломать попытку
        import logging

        logging.getLogger(__name__).warning("verification_failed", exc_info=True)
    if verification_dict is not None:
        try:
            attempt.verification_method = str(verification_dict.get("verification_method") or "")[:32] or None
            attempt.verification_confidence = float(verification_dict.get("confidence") or 0.0)
            # Если эталонный чекер отклонил допустимую форму, а SymPy-правило
            # независимо подтвердило ответ — программный вердикт имеет приоритет.
            if verification_dict.get("verification_method") == "programmatic":
                override = bool(verification_dict.get("is_correct"))
                if override != is_correct:
                    is_correct = override
                    attempt.is_correct = override
                    final_score = 1.0 if override else 0.0
                    attempt.score = final_score
                    final_error_type = None if override else (final_error_type or "unknown")
                    attempt.error_type = final_error_type
                    if override:
                        final_feedback = "Ответ подтверждён программной проверкой SymPy."
                        attempt.feedback = final_feedback
        except Exception:  # noqa: BLE001
            pass

    snapshot = await recompute_topic_mastery(db, user.id, task.topic_id)
    # Extension v2: тонкий слой skill_mastery + калибровки (не роняет основную попытку).
    try:
        from app.services.diagnostic.estimator import record_skill_evidence

        async with db.begin_nested():
            await record_skill_evidence(
                db,
                user.id,
                task.id,
                is_correct=is_correct,
                score=final_score,
                source="tutor" if source == "tutor" else "attempt",
                response_time_ms=response_time_ms,
                hints_used=max(0, int(hints_used or 0)),
                ability_estimate=None,
                now=now,
            )
    except Exception:  # pragma: no cover - навыки не должны ломать запись попытки
        import logging

        logging.getLogger(__name__).warning("skill_evidence_failed", exc_info=True)

    await recompute_user_mistakes(db, user.id, task.id)
    await recompute_daily_progress(db, user.id, _utc_day(now))

    plan_updated = False
    try:
        from app.services.planner import update_plan_after_attempt

        plan_updated = await update_plan_after_attempt(db, user, task, attempt)
    except Exception:  # pragma: no cover - план не должен ломать запись попытки
        plan_updated = False
        raise

    await db.flush()
    if commit:
        await db.commit()

    return AttemptOutcome(
        attempt=attempt,
        is_correct=is_correct,
        score=final_score,
        correct_answer=answer_row.correct_answer,
        solution=answer_row.solution,
        criteria=answer_row.criteria,
        error_type=final_error_type,
        feedback=final_feedback,
        normalized_answer=check.normalized_answer,
        topic_mastery=snapshot,
        plan_updated=plan_updated,
        reasoning=attempt.reasoning,
        verification=verification_dict,
    )


async def revert_attempt(
    db: AsyncSession, attempt: TaskAttempt, *, commit: bool = False
) -> None:
    """Rewind: пометить попытку отменённой и пересчитать все агрегаты.

    * ``reverted_at`` выставляется один раз (повторный вызов — no-op).
    * knowledge_map, user_mistakes, learning_progress и активный план
      пересчитываются; отменённая попытка исключается из статистики.
    * Не коммитит, если ``commit=False``.
    """
    if attempt.reverted_at is not None:
        return
    task = await db.get(Task, attempt.task_id)
    attempt.reverted_at = utcnow()
    await db.flush()
    if task is not None:
        await recompute_topic_mastery(db, attempt.user_id, task.topic_id)
    await recompute_user_mistakes(db, attempt.user_id, attempt.task_id)
    await recompute_daily_progress(db, attempt.user_id, _utc_day(attempt.created_at))

    try:
        from app.services.planner import sync_plan_after_rewind

        await sync_plan_after_rewind(db, attempt.user_id)
    except Exception:  # pragma: no cover
        raise
    await db.flush()
    if commit:
        await db.commit()


# ---------------------------------------------------------------------------
# Вспомогательные выборки для API
# ---------------------------------------------------------------------------
async def get_attempt_progress(db: AsyncSession, user_id: uuid.UUID) -> dict[str, Any]:
    """Краткий срез для AttemptResult.progress (активные попытки)."""
    active = (TaskAttempt.user_id == user_id, TaskAttempt.reverted_at.is_(None))
    attempts_count = int(
        await db.scalar(select(func.count()).select_from(TaskAttempt).where(*active)) or 0
    )
    correct_attempts = int(
        await db.scalar(
            select(func.count())
            .select_from(TaskAttempt)
            .where(*active, TaskAttempt.is_correct.is_(True))
        )
        or 0
    )
    tasks_solved = int(
        await db.scalar(
            select(func.count(func.distinct(TaskAttempt.task_id))).where(
                *active, TaskAttempt.is_correct.is_(True)
            )
        )
        or 0
    )
    return {
        "tasks_solved": tasks_solved,
        "attempts_count": attempts_count,
        "accuracy_percent": accuracy_percent(correct_attempts, attempts_count),
    }


async def get_latest_completed_diagnostic(
    db: AsyncSession, user_id: uuid.UUID, *, exam_type: str, subject_code: str
) -> DiagnosticSession | None:
    """Последняя завершённая диагностика пользователя по экзамену."""
    return await db.scalar(
        select(DiagnosticSession)
        .where(
            DiagnosticSession.user_id == user_id,
            DiagnosticSession.status == "completed",
            DiagnosticSession.exam_type == exam_type,
            DiagnosticSession.subject_code == subject_code,
        )
        .order_by(DiagnosticSession.completed_at.desc(), DiagnosticSession.created_at.desc())
        .limit(1)
    )


__all__ = [
    "AttemptOutcome",
    "ERROR_TYPES",
    "evaluate_answer",
    "get_attempt_progress",
    "get_latest_completed_diagnostic",
    "recompute_daily_progress",
    "recompute_knowledge_for_exam",
    "recompute_topic_mastery",
    "recompute_user_mistakes",
    "record_task_attempt",
    "revert_attempt",
    "status_for_mastery",
]
