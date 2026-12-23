"""Самостоятельная сдача ответа: POST /tasks/{task_id}/attempts."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.core.errors import not_found
from app.core.roles import require_student
from app.schemas.attempts import AttemptCreate, AttemptProgressOut, AttemptResult, TopicMasteryOut
from app.schemas.catalog import criteria_from_any
from app.schemas.common import ErrorResponse
from app.services.catalog import get_verified_task
from app.services.billing import consume as consume_quota
from app.services.learning import get_attempt_progress, record_task_attempt

router = APIRouter(prefix="/tasks", tags=["attempts"], responses=PROTECTED_RESPONSES)


@router.post(
    "/{task_id}/attempts",
    response_model=AttemptResult,
    summary="Проверить ответ и записать попытку",
    responses={404: {"model": ErrorResponse, "description": "Задание не найдено."}},
)
async def create_attempt(
    task_id: UUID,
    payload: AttemptCreate,
    user: CurrentUser,
    db: DbSession,
) -> AttemptResult:
    """Детерминированная проверка; эталон и решение возвращаются после отправки.

    Попытка обновляет knowledge_map, user_mistakes, learning_progress и активный план.
    """
    # Extension v2: родитель не решает задания и не создаёт попытки (403 role_forbidden).
    require_student(user)
    # Квота каталога (FREE: 10 попыток/день; PRO/FAMILY — выше). 402 quota_exceeded.
    await consume_quota(db, user.id, "catalog_attempts")
    task = await get_verified_task(db, task_id)
    if task is None:
        raise not_found("task_not_found", "Задание не найдено.")

    outcome = await record_task_attempt(
        db,
        user,
        task,
        payload.answer,
        mode=payload.mode,
        response_time_ms=payload.response_time_ms,
        source="standalone",
        commit=False,
    )
    progress = await get_attempt_progress(db, user.id)
    snapshot = outcome.topic_mastery
    topic_mastery = (
        TopicMasteryOut(
            topic_id=task.topic_id,
            mastery=snapshot.mastery,
            confidence=snapshot.confidence,
            status=snapshot.status,
        )
        if snapshot is not None and snapshot.attempts > 0
        else None
    )
    await db.commit()

    return AttemptResult(
        attempt_id=outcome.attempt.id,
        task_id=task.id,
        is_correct=outcome.is_correct,
        score=outcome.score,
        feedback=outcome.feedback,
        error_type=outcome.error_type,
        correct_answer=outcome.correct_answer,
        solution=outcome.solution,
        criteria=criteria_from_any(outcome.criteria),
        topic_mastery=topic_mastery,
        plan_updated=outcome.plan_updated,
        progress=AttemptProgressOut(**progress),
        verification=outcome.verification,
    )


__all__ = ["router"]
