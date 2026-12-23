"""Прогресс и статистика: summary, готовность (gating), темы, динамика, план."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import (
    DiagnosticAnswer,
    KnowledgeMap,
    StudyPlan,
    StudyPlanItem,
    Task,
    TaskAttempt,
    Topic,
    User,
    UserProfile,
)
from app.schemas.progress import (
    DynamicsPoint,
    ExamReadiness,
    PlanProgress,
    ProgressOut,
    ProgressSummary,
    ProgressTopic,
    RecentAttempt,
)
from app.services.domain.scoring import (
    DISCLAIMER,
    accuracy_percent,
    build_dynamics,
    compute_readiness,
    compute_streak,
    statement_preview,
)
from app.services.learning import get_latest_completed_diagnostic


async def build_progress(
    db: AsyncSession,
    user: User,
    *,
    days: int = 30,
    now: datetime | None = None,
) -> ProgressOut:
    """Собрать GET /progress."""
    current = now or utcnow()
    today = current.astimezone(timezone.utc).date()

    profile = await db.get(UserProfile, user.id)

    # --- Активные попытки (источник истины для summary/dynamics) ---
    attempt_rows = (
        await db.execute(
            select(
                TaskAttempt.task_id,
                TaskAttempt.is_correct,
                TaskAttempt.created_at,
                TaskAttempt.response_time_ms,
            )
            .where(TaskAttempt.user_id == user.id, TaskAttempt.reverted_at.is_(None))
            .order_by(TaskAttempt.created_at.asc(), TaskAttempt.id.asc())
        )
    ).all()
    attempts_count = len(attempt_rows)
    correct_attempts = sum(1 for row in attempt_rows if row.is_correct)
    tasks_solved = len({row.task_id for row in attempt_rows if row.is_correct})
    study_minutes = int(round(sum((row.response_time_ms or 0) for row in attempt_rows) / 60000))
    accuracy = accuracy_percent(correct_attempts, attempts_count)

    # --- Активность по дням: попытки + ответы диагностики (для streak) ---
    activity_dates = {row.created_at.astimezone(timezone.utc).date() for row in attempt_rows}
    diag_dates = (
        await db.scalars(select(DiagnosticAnswer.created_at).where(DiagnosticAnswer.user_id == user.id))
    ).all()
    activity_dates.update(
        value.astimezone(timezone.utc).date() for value in diag_dates if value is not None
    )
    streak_days = compute_streak(activity_dates, today)

    dynamics = [
        DynamicsPoint(
            date=point.date,
            attempts=point.attempts,
            correct=point.correct,
            accuracy_percent=point.accuracy_percent,
        )
        for point in build_dynamics(
            [
                (row.created_at.astimezone(timezone.utc).date(), bool(row.is_correct))
                for row in attempt_rows
            ],
            days=days,
            today=today,
        )
    ]

    # --- Темы с данными (knowledge_map) ---
    topic_rows = (
        await db.execute(
            select(KnowledgeMap, Topic)
            .join(Topic, Topic.id == KnowledgeMap.topic_id)
            .where(KnowledgeMap.user_id == user.id, KnowledgeMap.attempts > 0)
            .order_by(Topic.order_index.asc(), Topic.id.asc())
        )
    ).all()
    topics: list[ProgressTopic] = []
    for km, topic in topic_rows:
        topics.append(
            ProgressTopic(
                topic_id=topic.id,
                title=topic.title,
                mastery_percent=round(float(km.mastery) * 100),
                mastery=float(km.mastery),
                confidence=float(km.confidence),
                attempts=int(km.attempts),
                correct=int(km.correct),
                status=km.status,
            )
        )
    weak_topics = sorted(
        [item for item in topics if item.status == "weak"],
        key=lambda item: (item.mastery, item.topic_id),
    )
    topics_assessed = len(topics)

    if profile is not None:
        topics_total = int(
            await db.scalar(
                select(func.count())
                .select_from(Topic)
                .where(
                    Topic.exam_type == profile.exam_type,
                    Topic.subject_code == profile.subject_code,
                )
            )
            or 0
        )
    else:
        topics_total = int(await db.scalar(select(func.count()).select_from(Topic)) or 0)

    # --- Диагностика и готовность (gating) ---
    diagnostic = None
    diagnostic_percent: int | None = None
    if profile is not None:
        diagnostic = await get_latest_completed_diagnostic(
            db, user.id, exam_type=profile.exam_type, subject_code=profile.subject_code
        )
        if diagnostic is not None and diagnostic.readiness_percent is not None:
            diagnostic_percent = int(diagnostic.readiness_percent)
    diagnostic_completed = bool(
        profile is not None and profile.diagnostic_completed and diagnostic is not None
    )

    readiness = compute_readiness(
        attempts_count=attempts_count,
        correct_attempts=correct_attempts,
        topics_covered=topics_assessed,
        diagnostic_completed=diagnostic_completed,
        diagnostic_percent=diagnostic_percent,
        topic_masteries=[item.mastery for item in topics],
    )
    exam_readiness = ExamReadiness(
        status=readiness.status,
        percent=readiness.percent,
        level=readiness.level,
        confidence=readiness.confidence,
        data_points=readiness.data_points,
        min_data_points=readiness.min_data_points,
        topics_covered=readiness.topics_covered,
        min_topics=readiness.min_topics,
        diagnostic_completed=readiness.diagnostic_completed,
        basis=readiness.basis,
        disclaimer=DISCLAIMER,
    )

    # --- План ---
    plan_progress = PlanProgress()
    active_plan = await db.scalar(
        select(StudyPlan)
        .where(StudyPlan.user_id == user.id, StudyPlan.status == "active")
        .order_by(StudyPlan.created_at.desc())
        .limit(1)
    )
    if active_plan is not None:
        statuses = (
            await db.scalars(
                select(StudyPlanItem.status).where(StudyPlanItem.plan_id == active_plan.id)
            )
        ).all()
        total_items = len(statuses)
        completed_items = sum(1 for status in statuses if status == "completed")
        plan_progress = PlanProgress(
            completed_items=completed_items,
            total_items=total_items,
            percent=round(100 * completed_items / total_items) if total_items else 0,
        )

    # --- Последние 10 активных попыток ---
    recent_rows = (
        await db.execute(
            select(TaskAttempt, Task, Topic)
            .join(Task, Task.id == TaskAttempt.task_id)
            .join(Topic, Topic.id == Task.topic_id)
            .where(TaskAttempt.user_id == user.id, TaskAttempt.reverted_at.is_(None))
            .order_by(TaskAttempt.created_at.desc(), TaskAttempt.id.desc())
            .limit(10)
        )
    ).all()
    recent_attempts = [
        RecentAttempt(
            id=attempt.id,
            task_id=attempt.task_id,
            task_statement_preview=statement_preview(task.statement),
            topic_title=topic.title,
            is_correct=bool(attempt.is_correct),
            mode=attempt.mode,
            created_at=attempt.created_at,
        )
        for attempt, task, topic in recent_rows
    ]

    summary = ProgressSummary(
        tasks_solved=tasks_solved,
        attempts_count=attempts_count,
        correct_attempts=correct_attempts,
        accuracy_percent=accuracy,
        study_minutes=study_minutes,
        streak_days=streak_days,
        topics_assessed=topics_assessed,
        topics_total=topics_total,
    )
    return ProgressOut(
        generated_at=current,
        summary=summary,
        exam_readiness=exam_readiness,
        topics=topics,
        weak_topics=weak_topics,
        dynamics=dynamics,
        recent_attempts=recent_attempts,
        plan_progress=plan_progress,
    )


__all__ = ["build_progress"]
