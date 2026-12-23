"""Адаптивная диагностика: старт/резюм, ответы, early-stop, результат и план.

Движок — пакет ``app.services.diagnostic``:
* ``skill_graph`` — граф навыков (навыки + зависимости + связи заданий);
* ``selection.QuestionSelectionEngine`` — адаптивный подбор (базовые навыки →
  рост сложности → remediation);
* ``evaluator`` — детерминированная проверка без утечки эталона;
* ``estimator.KnowledgeEstimator`` — Elo-подобная способность + байесовский
  mastery, калибровки, история;
* ``report.DiagnosticReportGenerator`` — результат (legacy-поля + v2-поля);
* ``planner.build_plan_from_diagnostic`` — план через существующий сервис.

Поведение:
* 10 вопросов max, 900 секунд; early-stop после >= 8 ответов, если средняя
  confidence по >= 6 оценённым в этой диагностике навыкам >= 0.78
  (``stop_reason='confidence'``), иначе 10 → ``max_questions``, таймаут →
  ``time_limit``;
* повторный ``POST /diagnostics/start`` при активной сессии возвращает её же
  (резюм) и НЕ списывает квоту; квота ``diagnostics`` списывается только при
  создании новой сессии (402 quota_exceeded пробрасывается из billing);
* при завершении обновляются ``skill_mastery``/``skill_mastery_history``/
  ``question_calibrations``/``diagnostic_question_history``,
  ``knowledge_map`` (тема-уровень для planner/progress), профиль и план.

Публичные функции: ``start_diagnostic``, ``get_diagnostic_state``,
``answer_diagnostic``, ``get_diagnostic_result``, ``build_state``.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, not_found, validation_error
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models import (
    DiagnosticAnswer,
    DiagnosticQuestionHistory,
    DiagnosticSession,
    Exam,
    SkillNode,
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
    DiagnosticQuestion,
    DiagnosticResult,
    DiagnosticSkillRef,
    DiagnosticStartRequest,
    DiagnosticState,
)
from app.services.diagnostic.estimator import (
    early_stop_reason,
    evidence_weight,
    load_calibrations,
    load_skill_states,
    mean_confidence,
    assessed_skill_confidences,
    record_skill_evidence,
    update_ability,
)
from app.services.diagnostic.evaluator import evaluate_diagnostic_answer
from app.services.diagnostic.planner import build_plan_from_diagnostic
from app.services.diagnostic.report import DiagnosticReportGenerator, ReportContext
from app.services.diagnostic.selection import (
    LastAnswer,
    QuestionSelectionEngine,
    SelectionCandidate,
    SelectionContext,
)
from app.services.diagnostic.skill_graph import SkillGraph, load_skill_graph
from app.services.domain.diagnostics import initial_ability

logger = get_logger("exam_tutor.diagnostics")

TOTAL_QUESTIONS = 10
TIME_LIMIT_SECONDS = 900
MIN_READINESS_ANSWERS = 5  # см. report.MIN_READINESS_ANSWERS (для документации)


# ---------------------------------------------------------------------------
# Вспомогательные загрузки
# ---------------------------------------------------------------------------
async def _get_task(db: AsyncSession, task_id: uuid.UUID | None) -> Task | None:
    if task_id is None:
        return None
    return await db.scalar(select(Task).where(Task.id == task_id))


async def _load_task_rows(
    db: AsyncSession, exam_type: str, subject_code: str
) -> list[Task]:
    """Проверенные (активные) задания экзамена/предмета, детерминированный порядок."""
    rows = (
        await db.scalars(
            select(Task)
            .join(Topic, Task.topic_id == Topic.id)
            .where(
                Task.is_verified.is_(True),
                Topic.exam_type == exam_type,
                Topic.subject_code == subject_code,
            )
            .order_by(
                Topic.order_index.asc(),
                Task.difficulty.asc(),
                Task.exam_number.asc(),
                Task.id.asc(),
            )
        )
    ).all()
    return list(rows)


async def _build_candidate_pool(
    db: AsyncSession,
    exam_type: str,
    subject_code: str,
    graph: SkillGraph,
) -> tuple[list[Task], list[SelectionCandidate]]:
    """Собрать пул кандидатов: активные задания, привязанные к активным навыкам.

    Если граф не засеян (нет навыков) или ни одно задание не привязано —
    безопасный legacy-режим (все проверенные задания, skill_code=None).
    Если привязанных заданий меньше 10, в хвост пула добавляются непривязанные
    проверенные задания (fallback «оставшиеся неспрошенные»).
    """
    tasks = await _load_task_rows(db, exam_type, subject_code)
    if not tasks:
        return [], []
    skill_codes = {node.code for node in graph.skills(exam_type, subject_code)}
    if not skill_codes:
        candidates = [
            SelectionCandidate(
                task_id=str(task.id),
                skill_code=None,
                difficulty=int(task.difficulty or 2),
                exam_number=int(task.exam_number or 0),
                topic_id=task.topic_id,
            )
            for task in tasks
        ]
        return tasks, candidates

    linked: list[SelectionCandidate] = []
    unlinked: list[SelectionCandidate] = []
    for task in tasks:
        code = graph.primary_skill_code(str(task.id))
        candidate = SelectionCandidate(
            task_id=str(task.id),
            skill_code=code if code in skill_codes else None,
            difficulty=int(task.difficulty or 2),
            exam_number=int(task.exam_number or 0),
            topic_id=task.topic_id,
        )
        if candidate.skill_code:
            linked.append(candidate)
        else:
            unlinked.append(candidate)

    if not linked:
        # Граф засеян, но связи заданий отсутствуют — не оставляем ученика без диагностики.
        return tasks, unlinked
    candidates = linked
    if len(linked) < TOTAL_QUESTIONS and unlinked:
        candidates = [*linked, *unlinked]
    return tasks, candidates


def _remaining_seconds(session: DiagnosticSession, now: datetime) -> int:
    if session.status != "in_progress":
        return 0
    delta = (session.expires_at - now).total_seconds()
    return max(0, int(math.ceil(delta)))


async def _question_for(
    db: AsyncSession,
    session: DiagnosticSession,
    task: Task,
    *,
    index: int,
    total: int,
) -> DiagnosticQuestion:
    """Собрать DiagnosticQuestion (навык + причина выбора — из журнала, без эталона)."""
    choices: list[ChoiceOut] | None = None
    if task.choices:
        choices = [
            ChoiceOut(key=str(item.get("key")), text=str(item.get("text", "")))
            for item in task.choices
        ]
    topic = task.topic
    if topic is None:  # pragma: no cover - FK topic_id обязателен
        topic = await db.get(Topic, task.topic_id)
    skill_ref: DiagnosticSkillRef | None = None
    strategy: str | None = None
    reason: str | None = None
    history = await db.scalar(
        select(DiagnosticQuestionHistory).where(
            DiagnosticQuestionHistory.session_id == session.id,
            DiagnosticQuestionHistory.task_id == task.id,
        )
    )
    if history is not None:
        strategy = history.selection_strategy
        reason = history.selection_reason
        if history.skill_id is not None:
            node = await db.get(SkillNode, history.skill_id)
            if node is not None:
                skill_ref = DiagnosticSkillRef(id=node.id, code=node.code, title=node.title)
    return DiagnosticQuestion(
        index=index,
        total=total,
        task_id=task.id,
        topic=TopicBrief(id=topic.id, title=topic.title),  # type: ignore[union-attr]
        exam_number=task.exam_number,
        difficulty=task.difficulty,
        task_type=task.task_type,
        answer_format=task.answer_format,
        statement=task.statement,
        choices=choices,
        unit=task.unit,
        skill=skill_ref,
        selection_strategy=strategy,
        selection_reason=reason,
    )


async def build_state(
    db: AsyncSession, session: DiagnosticSession, *, now: datetime | None = None
) -> DiagnosticState:
    """Собрать DiagnosticState по сессии (current_question/result/remaining)."""
    current = now or utcnow()
    if session.status == "completed":
        progress = 100
    else:
        progress = (
            round(100 * session.answered_count / session.total_questions)
            if session.total_questions
            else 0
        )
    question: DiagnosticQuestion | None = None
    if session.status == "in_progress" and session.current_task_id is not None:
        task = await _get_task(db, session.current_task_id)
        if task is not None:
            question = await _question_for(
                db,
                session,
                task,
                index=session.answered_count + 1,
                total=session.total_questions,
            )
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
        stop_reason=session.stop_reason,
        confidence=session.confidence,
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
# AI-резюме (fallback обязателен)
# ---------------------------------------------------------------------------
async def _ai_summary(
    *,
    user_id: uuid.UUID,
    session: DiagnosticSession,
    result_payload: dict[str, Any],
) -> str | None:
    """Диагностическое резюме через Diagnostic Agent (None при недоступности AI)."""
    try:
        from app.services.ai.integration import generate_diagnostic_summary

        context = dict(result_payload)
        context.setdefault("exam_type", session.exam_type)
        context.setdefault("subject_code", session.subject_code)
        text = await generate_diagnostic_summary(context, user_id=user_id)
        if isinstance(text, str) and text.strip():
            return text.strip()[:2000]
    except Exception:  # noqa: BLE001 - fallback обязателен
        pass
    return None


async def _notify_completion(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    session: DiagnosticSession,
    result: DiagnosticResult,
) -> None:
    """Best-effort уведомления о завершении диагностики: ученику и родителям.

    Не влияет на результат/транзакцию: каждый вызов — в savepoint, ошибки
    только логируются. Тип ``diagnostic_completed`` разрешён CHECK-ом.
    """
    try:
        from app.services.notifications import create_notification, notify_parents_of_child
    except Exception:  # noqa: BLE001 - модуль уведомлений может быть недоступен
        logger.warning(
            "diagnostic_notification_unavailable",
            extra={"event": "diagnostic_notification_unavailable"},
        )
        return

    data = {
        "session_id": str(session.id),
        "exam_type": session.exam_type,
        "subject_code": session.subject_code,
        "overall_level": result.overall_level,
        "readiness_percent": result.readiness_percent,
        "stop_reason": result.stop_reason,
    }
    if int(result.answered_count or 0) > 0:
        student_body = (
            f"Ответов: {result.answered_count}. Готовность по текущим данным: "
            f"{result.readiness_percent}% (это ориентир, а не прогноз балла). "
            "Откройте результат, чтобы увидеть сильные стороны и зоны роста."
        )
        parent_body = (
            f"Ребёнок завершил диагностику: ответов {result.answered_count}, "
            f"готовность по текущим данным {result.readiness_percent}%. "
            "Подробности — в кабинете родителя."
        )
    else:
        student_body = (
            "Диагностика завершена без ответов: данных для выводов пока недостаточно. "
            "Пройдите её заново, когда будете готовы."
        )
        parent_body = (
            "Диагностика ребёнка завершена без ответов: данных для выводов пока "
            "недостаточно. Можно пройти её повторно."
        )
    try:
        async with db.begin_nested():
            await create_notification(
                db, user_id, "diagnostic_completed", "Диагностика завершена", student_body, data
            )
    except Exception:  # noqa: BLE001 - уведомления не должны ломать диагностику
        logger.warning(
            "diagnostic_notification_student_failed",
            extra={"event": "diagnostic_notification_student_failed", "user_id": str(user_id)},
        )
    try:
        async with db.begin_nested():
            await notify_parents_of_child(
                db,
                user_id,
                "diagnostic_completed",
                "Диагностика ребёнка завершена",
                parent_body,
                data,
            )
    except Exception:  # noqa: BLE001
        logger.warning(
            "diagnostic_notification_parents_failed",
            extra={"event": "diagnostic_notification_parents_failed", "user_id": str(user_id)},
        )


# ---------------------------------------------------------------------------
# Завершение и результат
# ---------------------------------------------------------------------------
async def _finalize(
    db: AsyncSession,
    user_id: uuid.UUID,
    session: DiagnosticSession,
    *,
    now: datetime | None = None,
    stop_reason: str | None = None,
) -> DiagnosticResult:
    """Завершить сессию: mastery/history, knowledge_map, профиль, план, result JSON."""
    completed_at = now or utcnow()
    session.status = "completed"
    session.completed_at = completed_at
    session.current_task_id = None
    session.updated_at = completed_at

    resolved_stop = stop_reason or session.stop_reason
    if not resolved_stop:
        if int(session.answered_count or 0) >= int(session.total_questions or 0):
            resolved_stop = "max_questions"
        elif session.expires_at is not None and completed_at >= session.expires_at:
            resolved_stop = "time_limit"
        else:
            resolved_stop = "max_questions"
    if resolved_stop not in ("max_questions", "time_limit", "confidence"):
        resolved_stop = "max_questions"
    session.stop_reason = resolved_stop
    await db.flush()

    graph = await load_skill_graph(
        db, exam_type=session.exam_type, subject_code=session.subject_code
    )
    generator = DiagnosticReportGenerator(graph)
    # prepare: пересчитывает knowledge_map (тема-уровень) и собирает новый отчёт.
    context = await generator.prepare(db, session, stop_reason=resolved_stop)
    session.confidence = round(float(context.skill_confidence or 0.0), 4)
    await db.flush()

    # Профиль и план: только для «своего» экзамена из профиля (как раньше).
    profile = await db.get(UserProfile, user_id)
    plan_id: uuid.UUID | None = None
    if (
        profile is not None
        and profile.exam_type == session.exam_type
        and profile.subject_code == session.subject_code
    ):
        profile.diagnostic_completed = True
        plan = await build_plan_from_diagnostic(db, user_id, profile, report=context)
        plan_id = plan.id if plan is not None else None

    summary = await _ai_summary(
        user_id=user_id, session=session, result_payload=context.summary_payload()
    )
    result = generator.build_result(
        session,
        context,
        plan_id=plan_id,
        summary=summary,
        completed_at=completed_at,
    )
    session.readiness_percent = result.readiness_percent
    session.result = result.model_dump(mode="json")
    await db.flush()
    # Уведомления ученику и связанным родителям (best-effort, в savepoint).
    await _notify_completion(db, user_id=user_id, session=session, result=result)
    await db.flush()
    return result


# ---------------------------------------------------------------------------
# Квота диагностик (billing; безопасный импорт)
# ---------------------------------------------------------------------------
async def _consume_diagnostics_quota(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Списать 1 диагностику. BillingError (402) пробрасывается выше.

    Если billing-модуль ещё не подключён в этой сборке — работаем без квоты
    (fail-open только для отсутствующего модуля, не для ошибок БД/лимита).
    """
    consume = None
    try:
        from app.services.billing.entitlements import consume as _consume  # type: ignore

        consume = _consume
    except (ImportError, ModuleNotFoundError, AttributeError):
        try:
            from app.services.billing import consume as _consume  # type: ignore

            consume = _consume
        except (ImportError, ModuleNotFoundError, AttributeError):
            consume = None
    if consume is None:
        logger.warning(
            "diagnostics_quota_unavailable",
            extra={"event": "diagnostics_quota_unavailable", "user_id": str(user_id)},
        )
        return False
    await consume(db, user_id, "diagnostics")
    return True


# ---------------------------------------------------------------------------
# Публичные операции
# ---------------------------------------------------------------------------
async def start_diagnostic(
    db: AsyncSession, user: User, payload: DiagnosticStartRequest
) -> DiagnosticState:
    """POST /diagnostics/start → 201 DiagnosticState.

    * активная (неистёкшая) сессия → резюм без повторного списания квоты;
    * истёкшие сессии завершаются (``time_limit``), затем создаётся новая;
    * новая сессия → списание квоты ``diagnostics`` (402 при превышении).
    """
    now = utcnow()
    profile = await db.get(UserProfile, user.id)

    active_sessions = list(
        (
            await db.scalars(
                select(DiagnosticSession)
                .where(
                    DiagnosticSession.user_id == user.id,
                    DiagnosticSession.status == "in_progress",
                )
                .order_by(DiagnosticSession.created_at.desc(), DiagnosticSession.id.desc())
            )
        ).all()
    )
    live: list[DiagnosticSession] = []
    finalized_any = False
    for existing in active_sessions:
        if existing.expires_at <= now:
            # Время вышло — сессия автоматически завершается (time_limit).
            await _finalize(db, user.id, existing, now=now, stop_reason="time_limit")
            finalized_any = True
        else:
            live.append(existing)
    if finalized_any:
        await db.flush()

    # --- резюм активной сессии (без списания квоты) ------------------------
    if live:
        payload_exam = payload.exam_type
        payload_subject = payload.normalized_subject_code()
        chosen: DiagnosticSession | None = None
        if payload_exam is None and payload_subject is None:
            chosen = live[0]
        else:
            req_exam = payload_exam or (profile.exam_type if profile is not None else None)
            req_subject = payload_subject
            if req_subject is None:
                if profile is not None and profile.exam_type == req_exam:
                    req_subject = profile.subject_code
                else:
                    req_subject = "math"
            for candidate_session in live:
                if (
                    candidate_session.exam_type == req_exam
                    and candidate_session.subject_code == req_subject
                ):
                    chosen = candidate_session
                    break
        if chosen is not None:
            for other in live:
                if other is not chosen:
                    other.status = "abandoned"
                    other.current_task_id = None
                    other.updated_at = now
            if finalized_any or len(live) > 1:
                await db.flush()
                await db.commit()
            logger.info(
                "diagnostic_resumed",
                extra={
                    "event": "diagnostic_resumed",
                    "user_id": str(user.id),
                    "session_id": str(chosen.id),
                },
            )
            return await build_state(db, chosen, now=now)
        # Явно запрошен другой экзамен/предмет — старые активные сессии закрываем.
        for other in live:
            other.status = "abandoned"
            other.current_task_id = None
            other.updated_at = now
        await db.flush()

    # --- новая сессия ------------------------------------------------------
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

    graph = await load_skill_graph(db, exam_type=exam_type, subject_code=subject_code)
    tasks, candidates = await _build_candidate_pool(db, exam_type, subject_code, graph)
    if not candidates:
        raise AppError(
            "bad_request",
            "Для выбранного экзамена пока нет заданий. Попробуйте позже.",
            400,
        )

    # Квота: только для новой сессии (резюм выше квоту не трогает).
    await _consume_diagnostics_quota(db, user.id)

    total = min(TOTAL_QUESTIONS, len(candidates))
    session_id = uuid.uuid4()
    states = await load_skill_states(db, user.id, graph)
    calibrations = await load_calibrations(db, [c.task_id for c in candidates])
    engine = QuestionSelectionEngine(graph)
    selection_context = SelectionContext(
        candidates=candidates,
        states=states,
        calibrations=calibrations,
        asked_task_ids=(),
        ability=initial_ability(),
        last_answer=None,
        seed=str(session_id),
        question_index=0,
    )
    first = engine.select(selection_context)
    task_by_id = {str(task.id): task for task in tasks}
    first_task = task_by_id.get(first.task_id) if first is not None else None
    if first is None or first_task is None:  # pragma: no cover - защита от пустого пула
        raise AppError(
            "bad_request",
            "Не удалось подобрать первое задание диагностики. Попробуйте позже.",
            400,
        )

    session = DiagnosticSession(
        id=session_id,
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
        current_task_id=first_task.id,
        asked_task_ids=[first.task_id],
        ability_estimate=initial_ability(),
        readiness_percent=None,
        result=None,
        stop_reason=None,
        confidence=0.0,
        created_at=now,
        updated_at=now,
    )
    db.add(session)
    await db.flush()
    db.add(
        DiagnosticQuestionHistory(
            session_id=session.id,
            task_id=first_task.id,
            skill_id=first.skill_id,
            order_index=0,
            selection_strategy=first.strategy,
            selection_reason=first.reason,
            predicted_correct_prob=first.predicted_correct_prob,
            info_gain=first.info_gain,
            ability_before=first.ability_before,
            ability_after=None,
            served_at=now,
        )
    )
    await db.flush()
    state = await build_state(db, session, now=now)
    await db.commit()
    logger.info(
        "diagnostic_started",
        extra={
            "event": "diagnostic_started",
            "user_id": str(user.id),
            "session_id": str(session.id),
            "strategy": first.strategy,
            "skill_code": first.skill_code,
        },
    )
    return state


async def get_diagnostic_state(
    db: AsyncSession, user: User, session_id: uuid.UUID
) -> DiagnosticState:
    """GET /diagnostics/{id}: при истечении времени сессия завершается автоматически."""
    session = await _owner_session(db, user.id, session_id)
    now = utcnow()
    if session.status == "in_progress" and now >= session.expires_at:
        await _finalize(db, user.id, session, now=now, stop_reason="time_limit")
        await db.commit()
    return await build_state(db, session, now=now)


async def _early_completion_response(
    db: AsyncSession,
    user: User,
    session: DiagnosticSession,
    *,
    now: datetime,
    stop_reason: str,
) -> DiagnosticAnswerResponse:
    """Завершить сессию и вернуть финальный DiagnosticAnswerResponse."""
    result = await _finalize(db, user.id, session, now=now, stop_reason=stop_reason)
    await db.commit()
    return DiagnosticAnswerResponse(
        accepted=True,
        answered_count=session.answered_count,
        total_questions=session.total_questions,
        progress_percent=100,
        status=session.status,
        next_question=None,
        result=result,
        stop_reason=session.stop_reason,
        confidence=session.confidence,
    )


async def answer_diagnostic(
    db: AsyncSession,
    user: User,
    session_id: uuid.UUID,
    payload: DiagnosticAnswerRequest,
) -> DiagnosticAnswerResponse:
    """POST /diagnostics/{id}/answer → 200 DiagnosticAnswerResponse.

    Обновляет mastery/ability/калибровки/журнал; early-stop после >= 8 ответов
    при высокой confidence и >= 6 оценённых навыках; иначе до 10 вопросов.
    """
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
        await _finalize(db, user.id, session, now=now, stop_reason="time_limit")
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
        raise conflict(
            "diagnostic_expired",
            "Текущее задание недоступно. Начните новую диагностику.",
        )

    # Детерминированная проверка; Evaluation не содержит эталона/решения.
    check = evaluate_diagnostic_answer(task, payload.answer)

    graph = await load_skill_graph(
        db, exam_type=session.exam_type, subject_code=session.subject_code
    )
    theta_before = float(session.ability_estimate or 0.0)
    calibrations = await load_calibrations(db, [task.id])
    calibration = calibrations.get(str(task.id))
    weight = evidence_weight(payload.response_time_ms, hints_used=0)
    ability_after = update_ability(
        theta_before,
        is_correct=check.is_correct,
        score=float(check.score),
        difficulty=int(task.difficulty or 2),
        calibration=calibration,
        weight=weight,
    )

    position = int(session.answered_count or 0)
    db.add(
        DiagnosticAnswer(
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
    )
    session.answered_count = position + 1
    if check.is_correct:
        session.correct_count = int(session.correct_count or 0) + 1
    session.ability_estimate = ability_after
    session.updated_at = now

    primary_code = graph.primary_skill_code(str(task.id))
    primary_node = graph.get(primary_code) if primary_code else None

    history = await db.scalar(
        select(DiagnosticQuestionHistory).where(
            DiagnosticQuestionHistory.session_id == session.id,
            DiagnosticQuestionHistory.task_id == task.id,
        )
    )
    if history is None:
        # Сессия могла быть начата до обновления движка (нет журнала) — создаём.
        history = DiagnosticQuestionHistory(
            session_id=session.id,
            task_id=task.id,
            skill_id=primary_node.id if primary_node is not None else None,
            order_index=position,
            selection_strategy="legacy_resume",
            selection_reason=(
                "Вопрос был выдан до обновления движка — ответ учтён в оценке."
            ),
            predicted_correct_prob=None,
            info_gain=None,
            ability_before=theta_before,
            served_at=session.started_at or now,
        )
        db.add(history)
    history.answered_at = now
    history.response_time_ms = payload.response_time_ms
    history.is_correct = check.is_correct
    history.ability_after = ability_after
    history.evidence_weight = weight
    if history.skill_id is None and primary_node is not None:
        history.skill_id = primary_node.id
    await db.flush()

    # Mastery/история/калибровка (и для заданий без связей — только калибровка).
    await record_skill_evidence(
        db,
        user.id,
        task.id,
        check.is_correct,
        float(check.score),
        source="diagnostic",
        response_time_ms=payload.response_time_ms,
        hints_used=0,
        ability_estimate=theta_before,
        now=now,
        graph=graph,
    )
    await db.flush()

    confidences = await assessed_skill_confidences(
        db, user_id=user.id, session_id=session.id
    )
    session.confidence = mean_confidence(confidences) if confidences else 0.0

    stop = early_stop_reason(
        session.answered_count,
        confidences,
        max_questions=int(session.total_questions or TOTAL_QUESTIONS),
    )
    if stop is None and session.answered_count >= session.total_questions:
        stop = "max_questions"
    if stop is not None:
        return await _early_completion_response(
            db, user, session, now=now, stop_reason=stop
        )

    # --- следующий вопрос --------------------------------------------------
    tasks, candidates = await _build_candidate_pool(
        db, session.exam_type, session.subject_code, graph
    )
    states = await load_skill_states(db, user.id, graph)
    calibs = await load_calibrations(db, [c.task_id for c in candidates])
    asked = [str(x) for x in (session.asked_task_ids or [])]
    last = LastAnswer(
        task_id=str(task.id),
        skill_code=primary_node.code if primary_node is not None else None,
        is_correct=check.is_correct,
        difficulty=int(task.difficulty or 2),
    )
    engine = QuestionSelectionEngine(graph)
    selection_context = SelectionContext(
        candidates=candidates,
        states=states,
        calibrations=calibs,
        asked_task_ids=asked,
        ability=float(session.ability_estimate or 0.0),
        last_answer=last,
        seed=str(session.id),
        question_index=int(session.answered_count),
    )
    next_sel = engine.select(selection_context)
    if next_sel is None:
        # Задания закончились (контент sparse/изменился) — корректно завершаем.
        return await _early_completion_response(
            db, user, session, now=now, stop_reason="max_questions"
        )

    next_task = await _get_task(db, uuid.UUID(str(next_sel.task_id)))
    if next_task is None:  # pragma: no cover - кандидат получен из БД
        return await _early_completion_response(
            db, user, session, now=now, stop_reason="max_questions"
        )

    session.current_task_id = next_task.id
    session.asked_task_ids = [*asked, str(next_sel.task_id)]
    session.updated_at = now
    db.add(
        DiagnosticQuestionHistory(
            session_id=session.id,
            task_id=next_task.id,
            skill_id=next_sel.skill_id,
            order_index=int(session.answered_count),
            selection_strategy=next_sel.strategy,
            selection_reason=next_sel.reason,
            predicted_correct_prob=next_sel.predicted_correct_prob,
            info_gain=next_sel.info_gain,
            ability_before=next_sel.ability_before,
            ability_after=None,
            served_at=now,
        )
    )
    await db.flush()
    next_question = await _question_for(
        db,
        session,
        next_task,
        index=int(session.answered_count) + 1,
        total=int(session.total_questions),
    )
    progress = (
        round(100 * session.answered_count / session.total_questions)
        if session.total_questions
        else 0
    )
    await db.commit()
    return DiagnosticAnswerResponse(
        accepted=True,
        answered_count=session.answered_count,
        total_questions=session.total_questions,
        progress_percent=progress,
        status=session.status,
        next_question=next_question,
        result=None,
        stop_reason=None,
        confidence=session.confidence,
    )


async def get_diagnostic_result(
    db: AsyncSession, user: User, session_id: uuid.UUID
) -> DiagnosticResult:
    """GET /diagnostics/{id}/result → 200 DiagnosticResult или 409."""
    session = await _owner_session(db, user.id, session_id)
    now = utcnow()
    if session.status == "in_progress" and now >= session.expires_at:
        await _finalize(db, user.id, session, now=now, stop_reason="time_limit")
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
