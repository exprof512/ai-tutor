"""Адаптивная диагностика: старт, ответы, автозавершение, результат и план.

10 заданий, 900 секунд, не более одного активного прохождения. Выбор вопросов
и оценка способности — в ``app.services.domain.diagnostics`` (Rasch).
При завершении обновляются knowledge_map, профиль (diagnostic_completed) и
индивидуальный план; summary генерирует AI при наличии, иначе — детерминированно.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, not_found, validation_error
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models import (
    DiagnosticAnswer,
    DiagnosticSession,
    Exam,
    KnowledgeMap,
    Subject,
    Task,
    Topic,
    User,
    UserProfile,
)
from app.schemas.catalog import ChoiceOut, TopicBrief
from app.schemas.diagnostics import (
    DiagnosticAnswerRequest,
    DiagnosticAnswerResponse,
    DiagnosticGap,
    DiagnosticQuestion,
    DiagnosticResult,
    DiagnosticStartRequest,
    DiagnosticState,
    DiagnosticTopicResult,
)
from app.services.answers import evaluate_answer
from app.services.domain.diagnostics import (
    TaskCandidate,
    confidence_level,
    diagnostic_readiness,
    initial_ability,
    normalized_ability,
    select_next_task,
    update_ability,
)

logger = get_logger("exam_tutor.diagnostics")

TOTAL_QUESTIONS = 10
TIME_LIMIT_SECONDS = 900


# ---------------------------------------------------------------------------
# Вспомогательные загрузки
# ---------------------------------------------------------------------------
async def _get_task(db: AsyncSession, task_id: uuid.UUID | None) -> Task | None:
    if task_id is None:
        return None
    return await db.scalar(select(Task).where(Task.id == task_id))


async def _load_candidates(
    db: AsyncSession, exam_type: str, subject_code: str
) -> list[TaskCandidate]:
    rows = (
        await db.scalars(
            select(Task)
            .join(Topic, Task.topic_id == Topic.id)
            .where(
                Task.is_verified.is_(True),
                Topic.exam_type == exam_type,
                Topic.subject_code == subject_code,
            )
        )
    ).all()
    return [
        TaskCandidate(
            task_id=str(task.id),
            topic_id=task.topic_id,
            difficulty=task.difficulty,
            exam_number=task.exam_number,
        )
        for task in rows
    ]


async def _exam_topics(db: AsyncSession, exam_type: str, subject_code: str) -> list[Topic]:
    return list(
        (
            await db.scalars(
                select(Topic)
                .where(Topic.exam_type == exam_type, Topic.subject_code == subject_code)
                .order_by(Topic.order_index.asc(), Topic.id.asc())
            )
        ).all()
    )


def _question(task: Task, index: int, total: int) -> DiagnosticQuestion:
    choices: list[ChoiceOut] | None = None
    if task.choices:
        choices = [
            ChoiceOut(key=str(item.get("key")), text=str(item.get("text", "")))
            for item in task.choices
        ]
    topic = task.topic
    return DiagnosticQuestion(
        index=index,
        total=total,
        task_id=task.id,
        topic=TopicBrief(id=topic.id, title=topic.title),
        exam_number=task.exam_number,
        difficulty=task.difficulty,
        task_type=task.task_type,
        answer_format=task.answer_format,
        statement=task.statement,
        choices=choices,
        unit=task.unit,
    )


def _remaining_seconds(session: DiagnosticSession, now: datetime) -> int:
    if session.status != "in_progress":
        return 0
    delta = (session.expires_at - now).total_seconds()
    return max(0, int(math.ceil(delta)))


async def build_state(
    db: AsyncSession, session: DiagnosticSession, *, now: datetime | None = None
) -> DiagnosticState:
    """Собрать DiagnosticState по сессии (current_question/result/remaining)."""
    current = now or utcnow()
    progress = (
        round(100 * session.answered_count / session.total_questions)
        if session.total_questions
        else 0
    )
    question: DiagnosticQuestion | None = None
    if session.status == "in_progress" and session.current_task_id is not None:
        task = await _get_task(db, session.current_task_id)
        if task is not None:
            question = _question(task, session.answered_count + 1, session.total_questions)
    result: DiagnosticResult | None = None
    if session.result:
        try:
            result = DiagnosticResult.model_validate(session.result)
        except Exception:  # pragma: no cover - повреждённый JSON не должен ронять GET
            result = None
    return DiagnosticState(
        id=session.id,
        status=session.status,
        exam_type=session.exam_type,
        subject_code=session.subject_code,
        total_questions=session.total_questions,
        answered_count=session.answered_count,
        time_limit_seconds=session.time_limit_seconds,
        remaining_seconds=_remaining_seconds(session, current),
        progress_percent=progress,
        current_question=question,
        result=result,
    )


async def _owner_session(
    db: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID
) -> DiagnosticSession:
    session = await db.scalar(
        select(DiagnosticSession).where(
            DiagnosticSession.id == session_id, DiagnosticSession.user_id == user_id
        )
    )
    if session is None:
        raise not_found("diagnostic_not_found", "Диагностика не найдена.")
    return session


# ---------------------------------------------------------------------------
# Завершение и результат
# ---------------------------------------------------------------------------
def _fallback_summary(
    correct_count: int,
    answered_count: int,
    strengths: list[DiagnosticTopicResult],
    weaknesses: list[DiagnosticTopicResult],
) -> str:
    sentences = [f"Диагностика завершена: верных ответов {correct_count} из {answered_count}."]
    if strengths:
        names = ", ".join(f"«{item.title}»" for item in strengths[:3])
        sentences.append(f"Уверенно освоены темы: {names}.")
    if weaknesses:
        names = ", ".join(f"«{item.title}»" for item in weaknesses[:3])
        sentences.append(f"Требуют внимания: {names}.")
    elif strengths:
        sentences.append("Явных пробелов по итогам диагностики не выявлено.")
    else:
        sentences.append("Пока рано говорить о сильных и слабых темах — данных мало.")
    sentences.append("Индивидуальный план подготовки уже составлен и будет обновляться после каждой попытки.")
    return " ".join(sentences)


def _diagnostic_basis(
    correct_count: int,
    answered_count: int,
    strengths: list[DiagnosticTopicResult],
    weaknesses: list[DiagnosticTopicResult],
) -> str:
    strong = ", ".join(item.title for item in strengths[:3]) if strengths else "не выявлены"
    weak = ", ".join(item.title for item in weaknesses[:3]) if weaknesses else "не выявлены"
    return (
        f"{correct_count} из {answered_count} ответов верны; "
        f"сильные темы: {strong}; зоны роста: {weak}."
    )


def _recommendation(title: str) -> str:
    return (
        f"Повторите теорию по теме «{title}» и разберите 2–3 задания с проверкой решения. "
        "Вернитесь к этой теме в плане и отметьте результат после попыток."
    )


async def _ai_summary(
    *,
    user_id: uuid.UUID,
    session: DiagnosticSession,
    result_payload: dict[str, Any],
) -> str | None:
    """Диагностическое резюме через Diagnostic Agent (None при недоступности AI)."""
    try:
        from app.services.ai.integration import generate_diagnostic_summary

        context = {
            "exam_type": session.exam_type,
            "subject_code": session.subject_code,
            "correct_count": result_payload["correct_count"],
            "answered_count": result_payload["answered_count"],
            "ability_estimate": result_payload["ability_estimate"],
            "readiness_percent": result_payload["readiness_percent"],
            "readiness_level": result_payload["readiness_level"],
            "strengths": [
                {"title": item["title"], "mastery": item["mastery"]}
                for item in result_payload["strengths"]
            ],
            "weaknesses": [
                {"title": item["title"], "mastery": item["mastery"]}
                for item in result_payload["weaknesses"]
            ],
            "gaps": [
                {"title": item["title"], "error_types": item["error_types"]}
                for item in result_payload["gaps"]
            ],
            "basis": result_payload["basis"],
        }
        text = await generate_diagnostic_summary(context, user_id=user_id)
        if isinstance(text, str) and text.strip():
            return text.strip()[:2000]
    except Exception:  # noqa: BLE001 - fallback обязателен
        pass
    return None


async def _finalize(
    db: AsyncSession,
    user_id: uuid.UUID,
    session: DiagnosticSession,
    *,
    now: datetime | None = None,
) -> DiagnosticResult:
    """Завершить сессию: knowledge_map, профиль, план, result JSON."""
    from app.services.learning import recompute_knowledge_for_exam
    from app.services.planner import generate_plan_for_user

    completed_at = now or utcnow()
    session.status = "completed"
    session.completed_at = completed_at
    session.current_task_id = None
    session.updated_at = completed_at
    await db.flush()

    # knowledge_map пересчитывается по активным попыткам + этой диагностике.
    await recompute_knowledge_for_exam(
        db, user_id, session.exam_type, session.subject_code
    )

    topics = await _exam_topics(db, session.exam_type, session.subject_code)
    knowledge_rows = (
        await db.scalars(select(KnowledgeMap).where(KnowledgeMap.user_id == user_id))
    ).all()
    knowledge = {row.topic_id: row for row in knowledge_rows}

    topic_results: list[DiagnosticTopicResult] = []
    for topic in topics:
        km = knowledge.get(topic.id)
        if km is not None and km.attempts > 0:
            topic_results.append(
                DiagnosticTopicResult(
                    topic_id=topic.id,
                    title=topic.title,
                    mastery=km.mastery,
                    confidence=km.confidence,
                    attempts=km.attempts,
                    correct=km.correct,
                    status=km.status,
                )
            )
        else:
            topic_results.append(
                DiagnosticTopicResult(
                    topic_id=topic.id,
                    title=topic.title,
                    mastery=0.0,
                    confidence=0.0,
                    attempts=0,
                    correct=0,
                    status="not_assessed",
                )
            )

    # При короткой диагностике (1–2 задания на тему) mastery обычно ниже
    # порога «strong» (0.75), даже если ученик ответил верно на всё. Чтобы
    # результат не сообщал «сильные темы не выявлены» при 10/10, показываем
    # как сильные лучшие темы со статусом developing и mastery >= 0.6.
    strengths = sorted(
        [item for item in topic_results if item.status == "strong"],
        key=lambda item: (-item.mastery, item.topic_id),
    )
    if not strengths:
        strengths = sorted(
            [
                item
                for item in topic_results
                if item.status == "developing" and item.mastery >= 0.6
            ],
            key=lambda item: (-item.mastery, item.topic_id),
        )
    weaknesses = sorted(
        [item for item in topic_results if item.status == "weak"],
        key=lambda item: (item.mastery, item.topic_id),
    )

    answers = (
        await db.scalars(
            select(DiagnosticAnswer).where(DiagnosticAnswer.session_id == session.id)
        )
    ).all()
    task_ids = {answer.task_id for answer in answers}
    task_topic: dict[uuid.UUID, int] = {}
    if task_ids:
        task_rows = (await db.scalars(select(Task).where(Task.id.in_(task_ids)))).all()
        task_topic = {task.id: task.topic_id for task in task_rows}
    errors_by_topic: dict[int, set[str]] = {}
    for answer in answers:
        if answer.is_correct:
            continue
        topic_id = task_topic.get(answer.task_id)
        if topic_id is not None:
            errors_by_topic.setdefault(topic_id, set()).add(answer.error_type or "unknown")

    gaps = [
        DiagnosticGap(
            topic_id=item.topic_id,
            title=item.title,
            mastery=item.mastery,
            error_types=sorted(errors_by_topic.get(item.topic_id, set())) or ["unknown"],
            recommendation=_recommendation(item.title),
        )
        for item in weaknesses
    ]

    ability_estimate = normalized_ability(session.ability_estimate)
    readiness_percent, readiness_level = diagnostic_readiness(
        session.correct_count, session.answered_count, session.ability_estimate
    )
    confidence = confidence_level(session.answered_count)
    basis = _diagnostic_basis(
        session.correct_count, session.answered_count, strengths, weaknesses
    )

    # Профиль и план: только для «своего» экзамена из профиля.
    profile = await db.get(UserProfile, user_id)
    plan_id: uuid.UUID | None = None
    if (
        profile is not None
        and profile.exam_type == session.exam_type
        and profile.subject_code == session.subject_code
    ):
        profile.diagnostic_completed = True
        plan = await generate_plan_for_user(db, user_id, profile)
        plan_id = plan.id

    payload_for_ai: dict[str, Any] = {
        "correct_count": session.correct_count,
        "answered_count": session.answered_count,
        "ability_estimate": ability_estimate,
        "readiness_percent": readiness_percent,
        "readiness_level": readiness_level,
        "strengths": [item.model_dump() for item in strengths],
        "weaknesses": [item.model_dump() for item in weaknesses],
        "gaps": [item.model_dump() for item in gaps],
        "basis": basis,
    }
    summary = await _ai_summary(user_id=user_id, session=session, result_payload=payload_for_ai)
    if not summary:
        summary = _fallback_summary(
            session.correct_count, session.answered_count, strengths, weaknesses
        )

    result = DiagnosticResult(
        session_id=session.id,
        exam_type=session.exam_type,
        subject_code=session.subject_code,
        completed_at=completed_at,
        answered_count=session.answered_count,
        correct_count=session.correct_count,
        ability_estimate=ability_estimate,
        readiness_percent=readiness_percent,
        readiness_level=readiness_level,
        confidence=confidence,
        summary=summary,
        basis=basis,
        topics=topic_results,
        strengths=strengths,
        weaknesses=weaknesses,
        gaps=gaps,
        plan_id=plan_id,
    )
    session.readiness_percent = readiness_percent
    session.result = result.model_dump(mode="json")
    await db.flush()
    return result


# ---------------------------------------------------------------------------
# Публичные операции
# ---------------------------------------------------------------------------
async def start_diagnostic(
    db: AsyncSession, user: User, payload: DiagnosticStartRequest
) -> DiagnosticState:
    """POST /diagnostics/start → 201 DiagnosticState."""
    profile = await db.get(UserProfile, user.id)
    exam_type = payload.exam_type or (profile.exam_type if profile is not None else None)
    if exam_type is None:
        raise conflict(
            "profile_required",
            "Сначала заполните профиль или укажите exam_type и subject_code.",
        )
    subject_code = payload.normalized_subject_code()
    if subject_code is None:
        if profile is not None and profile.exam_type == exam_type:
            subject_code = profile.subject_code
        else:
            subject_code = "math"

    exam = await db.scalar(
        select(Exam)
        .join(Subject, Exam.subject_id == Subject.id)
        .where(Subject.code == subject_code, Exam.exam_type == exam_type)
    )
    if exam is None:
        raise validation_error(
            details=[
                {
                    "field": "body.exam_type",
                    "message": "Экзамен для указанного типа и предмета не найден.",
                }
            ]
        )

    now = utcnow()
    active_sessions = (
        await db.scalars(
            select(DiagnosticSession).where(
                DiagnosticSession.user_id == user.id,
                DiagnosticSession.status == "in_progress",
            )
        )
    ).all()
    for existing in active_sessions:
        if existing.expires_at <= now:
            # Время вышло — сессия автоматически завершается.
            await _finalize(db, user.id, existing, now=now)
        else:
            existing.status = "abandoned"
            existing.current_task_id = None
            existing.updated_at = now
    await db.flush()

    candidates = await _load_candidates(db, exam_type, subject_code)
    if not candidates:
        raise AppError(
            "bad_request",
            "Для выбранного экзамена пока нет заданий. Попробуйте позже.",
            400,
        )
    total = min(TOTAL_QUESTIONS, len(candidates))
    first = select_next_task(candidates, [], initial_ability())
    assert first is not None

    session = DiagnosticSession(
        user_id=user.id,
        exam_type=exam_type,
        subject_code=subject_code,
        status="in_progress",
        total_questions=total,
        answered_count=0,
        correct_count=0,
        time_limit_seconds=TIME_LIMIT_SECONDS,
        started_at=now,
        expires_at=now + timedelta(seconds=TIME_LIMIT_SECONDS),
        current_task_id=uuid.UUID(first.task_id),
        asked_task_ids=[first.task_id],
        ability_estimate=initial_ability(),
        result=None,
        created_at=now,
        updated_at=now,
    )
    db.add(session)
    await db.flush()
    state = await build_state(db, session, now=now)
    await db.commit()
    logger.info(
        "diagnostic_started",
        extra={"event": "diagnostic_started", "user_id": str(user.id), "session_id": str(session.id)},
    )
    return state


async def get_diagnostic_state(
    db: AsyncSession, user: User, session_id: uuid.UUID
) -> DiagnosticState:
    """GET /diagnostics/{id}: при истечении времени сессия завершается автоматически."""
    session = await _owner_session(db, user.id, session_id)
    now = utcnow()
    if session.status == "in_progress" and now >= session.expires_at:
        await _finalize(db, user.id, session, now=now)
        await db.commit()
    return await build_state(db, session, now=now)


async def answer_diagnostic(
    db: AsyncSession,
    user: User,
    session_id: uuid.UUID,
    payload: DiagnosticAnswerRequest,
) -> DiagnosticAnswerResponse:
    """POST /diagnostics/{id}/answer → 200 DiagnosticAnswerResponse."""
    session = await _owner_session(db, user.id, session_id)
    now = utcnow()

    if session.status == "completed":
        raise conflict("diagnostic_already_completed", "Диагностика уже завершена.")
    if session.status == "abandoned":
        raise conflict(
            "diagnostic_expired",
            "Сессия диагностики прервана. Начните новую диагностику.",
        )
    if now >= session.expires_at:
        await _finalize(db, user.id, session, now=now)
        await db.commit()
        raise conflict(
            "diagnostic_expired",
            "Время диагностики истекло. Результат сформирован по уже данным ответам.",
        )
    if session.current_task_id is None or payload.task_id != session.current_task_id:
        raise conflict(
            "diagnostic_wrong_task",
            "Этот вопрос уже не является текущим. Обновите состояние диагностики.",
        )

    task = await _get_task(db, session.current_task_id)
    if task is None:  # pragma: no cover - задание не должно исчезать
        raise conflict("diagnostic_expired", "Текущее задание недоступно. Начните новую диагностику.")

    check = evaluate_answer(task, payload.answer)
    position = session.answered_count
    answer = DiagnosticAnswer(
        session_id=session.id,
        user_id=user.id,
        task_id=task.id,
        position=position,
        answer=payload.answer,
        normalized_answer=check.normalized_answer,
        is_correct=check.is_correct,
        score=float(check.score),
        error_type=check.error_type,
        response_time_ms=payload.response_time_ms,
        created_at=now,
    )
    db.add(answer)
    session.answered_count = position + 1
    if check.is_correct:
        session.correct_count += 1
    session.ability_estimate = update_ability(
        session.ability_estimate,
        is_correct=check.is_correct,
        score=float(check.score),
        difficulty=task.difficulty,
    )
    session.updated_at = now
    await db.flush()

    # Последний ответ — завершаем.
    if session.answered_count >= session.total_questions:
        result = await _finalize(db, user.id, session, now=now)
        await db.commit()
        return DiagnosticAnswerResponse(
            accepted=True,
            answered_count=session.answered_count,
            total_questions=session.total_questions,
            progress_percent=100,
            status=session.status,
            next_question=None,
            result=result,
        )

    candidates = await _load_candidates(db, session.exam_type, session.subject_code)
    asked = list(session.asked_task_ids or [])
    next_candidate = select_next_task(candidates, asked, session.ability_estimate)
    if next_candidate is None:
        # Заданий не хватило (например, контент изменился) — корректно завершаем.
        result = await _finalize(db, user.id, session, now=now)
        await db.commit()
        return DiagnosticAnswerResponse(
            accepted=True,
            answered_count=session.answered_count,
            total_questions=session.total_questions,
            progress_percent=round(100 * session.answered_count / session.total_questions),
            status=session.status,
            next_question=None,
            result=result,
        )

    session.current_task_id = uuid.UUID(next_candidate.task_id)
    session.asked_task_ids = [*asked, next_candidate.task_id]
    session.updated_at = now
    await db.flush()
    next_task = await _get_task(db, session.current_task_id)
    next_question = (
        _question(next_task, session.answered_count + 1, session.total_questions)
        if next_task is not None
        else None
    )
    progress = round(100 * session.answered_count / session.total_questions)
    status = session.status
    await db.commit()
    return DiagnosticAnswerResponse(
        accepted=True,
        answered_count=session.answered_count,
        total_questions=session.total_questions,
        progress_percent=progress,
        status=status,
        next_question=next_question,
        result=None,
    )


async def get_diagnostic_result(
    db: AsyncSession, user: User, session_id: uuid.UUID
) -> DiagnosticResult:
    """GET /diagnostics/{id}/result → 200 DiagnosticResult или 409."""
    session = await _owner_session(db, user.id, session_id)
    now = utcnow()
    if session.status == "in_progress" and now >= session.expires_at:
        await _finalize(db, user.id, session, now=now)
        await db.commit()
    if session.status != "completed" or not session.result:
        raise conflict("diagnostic_not_completed", "Диагностика ещё не завершена.")
    return DiagnosticResult.model_validate(session.result)


__all__ = [
    "TIME_LIMIT_SECONDS",
    "TOTAL_QUESTIONS",
    "answer_diagnostic",
    "build_state",
    "get_diagnostic_result",
    "get_diagnostic_state",
    "start_diagnostic",
]
