"""Оркестрация AI-тьютора (docs/API.md §6).

Ключевые решения (задокументированы в docs/AI.md):
* ownership: чужая/несуществующая сессия → 404 ``tutor_session_not_found``
  (не раскрываем существование);
* детерминированный чекер — источник истины о верности; AI Evaluator только
  классифицирует ошибку и не может «поднять» неверный ответ;
* ``message`` — содержательная попытка (attempts+1); ``hint``/``explain`` —
  без attempts, но увеличивают hints_used/help_level; порог разбора — 3
  ошибки в обоих режимах; practice: 1 hint + 1 explain, после 2-й ошибки
  только предлагаем разбор;
* ответы AI проходят answer-leak guard; при утечке/неадекватном разборе —
  детерминированный fallback из проверенных hint_ladder/solution;
* все изменения хода коммитятся одной транзакцией; при ошибке AI до записи
  ничего не сохраняется, при ошибке записи — rollback;
* rewind удаляет последнюю пару user+assistant, помечает попытку reverted_at
  и пересчитывает mastery/план через helper backend-core, восстанавливая
  счётчики из snapshot предыдущего assistant-сообщения.
"""

from __future__ import annotations

import inspect
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError
from app.models import (
    KnowledgeMap,
    Task,
    TaskAttempt,
    TutorMessage,
    TutorSession,
    User,
)
from app.schemas.tutor import (
    TutorEvaluationOut,
    TutorMessageCreate,
    TutorMessageOut,
    TutorSessionCreate,
    TutorSessionList,
    TutorSessionOut,
    TutorSessionSummary,
    TutorSourceOut,
)
from app.services.ai.agents import (
    EvaluatorAgent,
    ExplainerAgent,
    TutorAgent,
    fallback_explainer,
    format_history,
)
from app.services.ai.context import TaskContext
from app.services.ai.errors import AIError
from app.services.ai.guards import (
    leaking_tutor_fields,
    leaks_answer,
    safe_evaluator_feedback,
)
from app.services.ai.schemas import EvaluatorResult, TutorTurn
from app.services.ai.service import AIService, get_ai_service
from app.services.rag.service import RAGService, get_rag_service
from app.services.tutor import fallbacks
from app.services.tutor.intents import classify_message_intent
from app.services.tutor.state import (
    MAX_EXPLAINS,
    MAX_PRACTICE_EXPLAINS,
    MAX_PRACTICE_HINTS,
    RECENT_HISTORY_LIMIT,
    SOLUTION_THRESHOLD,
    TutorState,
    apply_state_to_session,
    can_rewind,
    derive_state_from_messages,
    find_rewind_pair,
    help_limit_for,
    next_hint_for,
    progress_for,
    state_from_session,
)

logger = logging.getLogger("app.tutor.service")

_VALID_MODES = {"learning", "practice"}
_URL_RE = re.compile(r"https?://", re.IGNORECASE)

# Тексты детерминированных ответов тьютора (без AI и без проверки ответа).
HELP_LIMIT_TEXT = "Шаги помощи закончились. Запиши свой ответ или открой разбор."
HELP_EXHAUSTED_TEXT = (
    "Пошаговые подсказки уже открыты. Нажми «Объясни» или запиши свой ответ."
)
SOLVE_REQUEST_TEXT = (
    "Чтобы открыть полное решение и правильный ответ, нажми «Разобрать решение» "
    "под полем ввода. Это отдельный шаг — он не считается ошибкой."
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_uuid(value: Any) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError) as exc:
        raise AppError("tutor_session_not_found", "Сессия тьютора не найдена.", 404) from exc


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def _check_to_dict(check: Any, ctx: TaskContext) -> dict[str, Any]:
    """CheckResult backend-core → dict для EvaluatorAgent/guard-ов."""
    return {
        "is_correct": bool(getattr(check, "is_correct", False)),
        "score": float(getattr(check, "score", 0.0) or 0.0),
        "normalized_answer": getattr(check, "normalized_answer", None),
        "correct_answer": getattr(check, "correct_answer", None) or ctx.correct_answer,
        "error_type": getattr(check, "error_type", None),
        "feedback": getattr(check, "feedback", "") or "",
    }


async def _record_tutor_quality_event(
    db: AsyncSession,
    event_type: str,
    *,
    user_id: Any = None,
    tutor_session_id: Any = None,
    task_id: Any = None,
    meta: Any = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Extension v2: best-effort запись события качества (не роняет тьютора)."""
    try:
        from app.services.verification.quality import record_quality_event

        await record_quality_event(
            db,
            event_type,
            "medium" if event_type == "evaluator_conflict" else "high",
            user_id=user_id,
            tutor_session_id=tutor_session_id,
            task_id=task_id,
            provider=getattr(meta, "provider", None) if meta is not None else None,
            model=getattr(meta, "model", None) if meta is not None else None,
            prompt_version=getattr(meta, "prompt_version", None) if meta is not None else None,
            details=details,
        )
    except Exception:  # noqa: BLE001
        logger.warning("tutor_quality_event_failed", exc_info=True)


class TutorService:
    """Бизнес-логика тьютора. Один экземпляр на запрос (сессия БД на запрос)."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        ai_service: AIService | None = None,
        rag_service: RAGService | None = None,
    ) -> None:
        self.db = db
        self.ai = ai_service or get_ai_service()
        self.rag = rag_service or get_rag_service()
        self.tutor_agent = TutorAgent(self.ai)
        self.evaluator_agent = EvaluatorAgent(self.ai)
        self.explainer_agent = ExplainerAgent(self.ai)
        self._record_supports_score_override: bool | None = None

    # ================================================================== helpers
    async def _load_task(self, task_id: uuid.UUID) -> Task:
        from app.services.catalog import get_verified_task

        task = await get_verified_task(self.db, task_id)
        if task is None or getattr(task, "answer", None) is None:
            raise AppError("task_not_found", "Задание не найдено.", 404)
        return task

    @staticmethod
    def _context(task: Task) -> TaskContext:
        answer = task.answer
        if answer is None:
            raise AppError("task_not_found", "Задание не найдено.", 404)
        return TaskContext(
            statement=task.statement,
            topic_title=task.topic.title if task.topic is not None else "",
            task_type=task.task_type,
            answer_format=task.answer_format,
            unit=task.unit,
            correct_answer=answer.correct_answer or "",
            solution=answer.solution or "",
            concept_explanation=answer.concept_explanation or "",
            hint_ladder=list(answer.hint_ladder or []),
            criteria=answer.criteria,
            choices=task.choices,
        )

    async def _get_owned_session(self, user_id: uuid.UUID, session_id: Any) -> TutorSession:
        sid = _as_uuid(session_id)
        stmt = (
            select(TutorSession)
            .where(TutorSession.id == sid, TutorSession.user_id == user_id)
            .options(
                selectinload(TutorSession.messages),
                selectinload(TutorSession.task),
            )
            .execution_options(populate_existing=True)
        )
        session = (await self.db.execute(stmt)).scalar_one_or_none()
        if session is None:
            # Чужая сессия неотличима от несуществующей — 404.
            raise AppError("tutor_session_not_found", "Сессия тьютора не найдена.", 404)
        return session

    async def _reload(self, session_id: uuid.UUID) -> TutorSession:
        stmt = (
            select(TutorSession)
            .where(TutorSession.id == session_id)
            .options(
                selectinload(TutorSession.messages),
                selectinload(TutorSession.task),
            )
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one()

    @staticmethod
    def _ordered_messages(session: TutorSession) -> list[TutorMessage]:
        return sorted(
            list(session.messages or []),
            key=lambda m: (m.created_at or datetime.min.replace(tzinfo=timezone.utc), str(m.id)),
        )

    @staticmethod
    def _history_block(messages: list[TutorMessage]) -> str:
        data = [
            {"role": m.role, "content": m.content}
            for m in messages[-RECENT_HISTORY_LIMIT:]
        ]
        return format_history(data, limit=RECENT_HISTORY_LIMIT)

    async def _student_context(self, user: User) -> tuple[str, str]:
        """(profile_line, weak_topics_line) — безопасно, без падения тьютора."""
        profile = None
        try:
            profile = user.profile
        except Exception:  # noqa: BLE001 - ленивая связь могла не загрузиться
            profile = None
        if profile is None:
            try:
                await self.db.refresh(user, ["profile"])
                profile = user.profile
            except Exception:  # noqa: BLE001
                profile = None
        if profile is not None:
            exam_date = getattr(profile, "exam_date", None)
            profile_line = (
                f"экзамен={getattr(profile, 'exam_type', '—')}, "
                f"предмет={getattr(profile, 'subject_code', '—')}, "
                f"цель={getattr(profile, 'target_score', '—')} первичных баллов, "
                f"дата экзамена={exam_date.isoformat() if exam_date else 'не задана'}, "
                f"{getattr(profile, 'daily_minutes', '—')} мин/день"
            )
        else:
            profile_line = "не заполнен"

        weak_topics: list[str] = []
        try:
            # SAVEPOINT: даже если карта знаний недоступна, тьютор продолжает работу.
            async with self.db.begin_nested():
                rows = (
                    await self.db.execute(
                        select(KnowledgeMap)
                        .where(
                            KnowledgeMap.user_id == user.id,
                            KnowledgeMap.mastery < 0.6,
                        )
                        .order_by(KnowledgeMap.mastery.asc())
                        .limit(5)
                    )
                ).scalars().all()
                for row in rows:
                    topic = getattr(row, "topic", None)
                    if topic is not None:
                        weak_topics.append(
                            f"{topic.title} (освоение {int(round(float(row.mastery) * 100))}%)"
                        )
        except Exception as exc:  # noqa: BLE001 - вспомогательный контекст
            logger.warning("Не удалось загрузить слабые темы (%s); пропускаем", type(exc).__name__)
            weak_topics = []
        return profile_line, ("; ".join(weak_topics) if weak_topics else "нет данных")

    async def _retrieve_rag(
        self, task: Task, *, extra: str = ""
    ) -> tuple[str, list[dict[str, str]]]:
        """RAG top-k + безопасный контекст + sources. Никогда не роняет ход."""
        topic_title = task.topic.title if task.topic is not None else None
        query = "\n".join(
            part
            for part in (
                task.statement,
                f"Тема: {topic_title}" if topic_title else "",
                (extra or "").strip(),
            )
            if part
        )
        chunks: list[Any] = []
        try:
            chunks = await self.rag.search(
                query,
                exam_type=task.exam_type,
                subject_code=task.subject_code,
                topic=topic_title,
                limit=self.rag.settings.rag_top_k,
            )
        except Exception as exc:  # noqa: BLE001 - graceful degradation
            logger.warning("RAG: поиск не удался (%s); продолжаем без источников", type(exc).__name__)
            chunks = []
        try:
            rag_block = self.rag.build_context(chunks)
            sources = self.rag.sources(chunks) if chunks else []
        except Exception as exc:  # noqa: BLE001
            logger.warning("RAG: не удалось собрать контекст (%s)", type(exc).__name__)
            rag_block = ""
            sources = []
        return rag_block, sources

    @staticmethod
    def _assistant_hint_count(messages: list[TutorMessage]) -> int:
        return sum(
            1 for m in messages if m.role == "assistant" and m.kind == "hint"
        )

    async def _persist_notice(
        self,
        session: TutorSession,
        state: TutorState,
        user_content: str,
        assistant_content: str,
    ) -> TutorSessionOut:
        """Короткий детерминированный ответ без AI, попытки и проверки.

        Используется для границы помощи и подсказки «нажми Разобрать решение».
        Повтор того же сообщения не плодит одинаковые пары в истории и не
        вызывает AI: возвращаем текущую сессию.
        """
        ordered = self._ordered_messages(session)
        last = next(
            (m for m in reversed(ordered) if m.role == "assistant"), None
        )
        if last is not None and (last.content or "").strip() == assistant_content:
            return self._to_out(session)
        now = _utcnow()
        new_state = TutorState(**state.as_dict())
        user_msg = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="user",
            kind="text",
            content=user_content[:1000],
            sources=None,
            created_at=now,
        )
        assistant = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="assistant",
            kind="text",
            content=assistant_content,
            hint=None,
            explanation=None,
            next_question=None,
            status="in_progress",
            progress=new_state.progress,
            sources=[],
            evaluation=None,
            snapshot=new_state.as_dict(),
            task_attempt_id=None,
            created_at=now + timedelta(milliseconds=1),
        )
        return await self._persist_turn(session, new_state, user_msg, assistant)

    # ================================================================ create
    async def create_session(self, user: User, payload: TutorSessionCreate) -> TutorSessionOut:
        if payload.mode == "exam":
            raise AppError(
                "exam_mode_no_tutor",
                "В режиме экзамена ИИ-тьютор недоступен. Используйте отправку ответа на задание.",
                422,
            )
        if payload.mode not in _VALID_MODES:
            raise AppError(
                "validation_error",
                "Проверьте правильность заполнения полей.",
                422,
                details=[{"field": "body.mode", "message": "Допустимо: learning или practice."}],
            )
        task = await self._load_task(payload.task_id)
        ctx = self._context(task)
        profile_line, weak_line = await self._student_context(user)
        rag_block, sources = await self._retrieve_rag(task, extra="первый наводящий вопрос")

        # Сначала AI — при 503/502 в БД ничего не попадает.
        completion = await self.tutor_agent.welcome(
            task=ctx,
            mode=payload.mode,
            rag_block=rag_block,
            profile_line=profile_line,
            weak_topics_line=weak_line,
            history_block="нет предыдущих сообщений",
            user_id=user.id,
        )
        turn = completion.data
        leaked = leaking_tutor_fields(turn, ctx, allow_answer=False)
        has_question = bool((turn.next_question or "").strip()) or "?" in (turn.message or "")
        if leaked or not has_question:
            if leaked:
                logger.warning("Tutor welcome: answer leak in fields=%s; fallback", ",".join(leaked))
            turn = fallbacks.fallback_welcome(payload.mode, ctx.topic_title)
        turn.status = "in_progress"
        turn.progress = 10
        turn.hint = None
        turn.explanation = None
        turn.evaluation = None

        state = TutorState()
        now = _utcnow()
        session = TutorSession(
            id=uuid.uuid4(),
            user_id=user.id,
            task_id=task.id,
            mode=payload.mode,
            status="active",
            attempts=0,
            hints_used=0,
            help_level=0,
            progress=10,
            current_step=1,
            hint_index=0,
            explain_count=0,
            snapshot=state.as_dict(),
            created_at=now,
            updated_at=now,
        )
        message = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="assistant",
            kind="welcome",
            content=turn.message,
            hint=None,
            explanation=None,
            next_question=turn.next_question,
            status="in_progress",
            progress=10,
            sources=sources or [],
            evaluation=None,
            snapshot=state.as_dict(),
            task_attempt_id=None,
            created_at=now,
        )
        self._apply_ai_meta(message, completion.meta)
        try:
            from app.services.verification import ai_message_verification

            message.verification = ai_message_verification(
                explanation=turn.message,
                provider=getattr(completion.meta, "provider", None),
                model=getattr(completion.meta, "model", None),
                warnings=["Приветствие AI не проверяет ответ ученика; это педагогический вопрос."],
            ).to_dict()
        except Exception:  # noqa: BLE001
            logger.warning("tutor_welcome_verification_failed", exc_info=True)
        session.last_activity_at = now
        try:
            self.db.add(session)
            self.db.add(message)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        fresh = await self._reload(session.id)
        return self._to_out(fresh)

    # ================================================================== read
    async def get_session(self, user: User, session_id: Any) -> TutorSessionOut:
        session = await self._get_owned_session(user.id, session_id)
        return self._to_out(session)

    async def delete_session(self, user: User, session_id: Any) -> None:
        """Удалить диалог тьютора (только владелец).

        Удаляются сессия и все её сообщения. Учебные попытки, созданные в этом
        диалоге, сохраняются в прогрессе/истории как обычные попытки, но
        отвязываются от удалённой сессии (tutor_session_id → NULL). Чужая
        сессия неотличима от несуществующей: 404 tutor_session_not_found.
        """
        from sqlalchemy import update

        from app.models import TaskAttempt

        session = await self._get_owned_session(user.id, session_id)
        await self.db.execute(
            update(TaskAttempt)
            .where(TaskAttempt.tutor_session_id == session.id)
            .values(tutor_session_id=None)
        )
        await self.db.delete(session)
        await self.db.commit()

    async def list_sessions(
        self, user: User, *, task_id: uuid.UUID | None = None, limit: int = 10
    ) -> TutorSessionList:
        limit = max(1, min(int(limit or 10), 50))
        stmt = (
            select(TutorSession)
            .where(TutorSession.user_id == user.id)
            .options(selectinload(TutorSession.task))
            .order_by(TutorSession.updated_at.desc(), TutorSession.created_at.desc())
            .limit(limit)
        )
        if task_id is not None:
            stmt = stmt.where(TutorSession.task_id == task_id)
        rows = (await self.db.execute(stmt)).scalars().all()
        items: list[TutorSessionSummary] = []
        for row in rows:
            task = row.task
            statement = task.statement if task is not None else ""
            topic_title = task.topic.title if task is not None and task.topic is not None else ""
            items.append(
                TutorSessionSummary(
                    id=row.id,
                    task_id=row.task_id,
                    task_statement_preview=_clip(statement, 120),
                    topic_title=topic_title,
                    mode=row.mode,
                    status=row.status,
                    progress=row.progress,
                    attempts=row.attempts,
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                )
            )
        return TutorSessionList(items=items)

    # ================================================================ messages
    async def post_message(
        self, user: User, session_id: Any, payload: TutorMessageCreate
    ) -> TutorSessionOut:
        session = await self._get_owned_session(user.id, session_id)
        if session.status != "active":
            raise AppError(
                "tutor_session_closed",
                "Сессия уже завершена. Начните новую сессию или откатите последний шаг.",
                409,
            )
        task = session.task
        if task is None or getattr(task, "answer", None) is None:
            raise AppError("task_not_found", "Задание не найдено.", 404)
        ctx = self._context(task)
        messages = self._ordered_messages(session)
        state = state_from_session(session)
        # Extension v2: длительность занятия и активность для истории/родителей.
        session.duration_ms = int(session.duration_ms or 0) + max(
            0, int(payload.response_time_ms or 0)
        )
        session.last_activity_at = _utcnow()

        if payload.action == "hint":
            return await self._handle_hint(user, session, task, ctx, state, messages)
        if payload.action == "explain":
            return await self._handle_explain(user, session, task, ctx, state, messages)
        if payload.action == "solve":
            return await self._handle_solve(user, session, task, ctx, state, messages)
        # Свободный текст: сначала отличаем вопрос/просьбу о помощи от ответа.
        content = (payload.content or "").strip()
        intent = classify_message_intent(content)
        if intent == "solve_request":
            return await self._persist_notice(
                session, state, content, SOLVE_REQUEST_TEXT
            )
        if intent == "help":
            return await self._handle_help(
                user, session, task, ctx, state, messages, payload, content
            )
        return await self._handle_answer(user, session, task, ctx, state, messages, payload)

    # --------------------------------------------------------------- hint
    async def _handle_hint(
        self,
        user: User,
        session: TutorSession,
        task: Task,
        ctx: TaskContext,
        state: TutorState,
        messages: list[TutorMessage],
    ) -> TutorSessionOut:
        ladder = list(ctx.hint_ladder or [])
        help_limit = help_limit_for(session.mode)
        explicit_hints = sum(
            1 for m in messages if m.role == "assistant" and m.kind == "hint"
        )
        if session.mode == "practice" and explicit_hints >= MAX_PRACTICE_HINTS:
            raise AppError(
                "hint_limit_reached",
                "В режиме практики доступна только одна подсказка за сессию.",
                409,
            )
        if state.hints_used >= help_limit:
            raise AppError("help_limit_reached", HELP_LIMIT_TEXT, 409)
        if state.hint_index >= len(ladder):
            raise AppError("hint_limit_reached", HELP_EXHAUSTED_TEXT, 409)
        hint, exhausted = next_hint_for(state, ladder)
        if hint and leaks_answer(hint, ctx):
            # Контент-баг/подмена: не показываем утечку.
            logger.warning("Tutor hint: ladder hint leaks the answer; using safe generic hint")
            hint = None

        new_state = TutorState(**state.as_dict())
        new_state.hints_used = state.hints_used + 1
        new_state.help_level = max(state.help_level, 2)
        new_state.current_step = state.current_step + 1
        if ladder and not exhausted:
            new_state.hint_index = min(len(ladder), state.hint_index + 1)
        new_state.progress = progress_for(
            new_state.attempts, new_state.hints_used, new_state.help_level, status="active"
        )
        new_state.status = "active"

        if hint is None:
            message = (
                "К этому заданию нет готовой подсказки. Попробуй объяснить, какой шаг "
                "уже понятен, или нажми «Объясни», чтобы разобрать метод."
            )
            next_question = "Что известно из условия и что нужно найти?"
        elif exhausted:
            message = (
                f"{hint}\n\nПодсказки закончились. Можешь нажать «Объясни», "
                "чтобы разобрать шаги."
            )
            next_question = "Попробуй применить подсказку и запиши следующий шаг."
        else:
            message = hint
            next_question = "Попробуй применить подсказку и запиши следующий шаг."

        if new_state.hints_used >= help_limit:
            message = (
                f"{message}\n\nЭто был последний шаг помощи. "
                "Теперь запиши ответ или открой разбор."
            )

        now = _utcnow()
        user_msg = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="user",
            kind="hint",
            content="Подсказка",
            sources=None,
            created_at=now,
        )
        assistant = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="assistant",
            kind="hint",
            content=message,
            hint=hint,
            explanation=None,
            next_question=next_question,
            status="in_progress",
            progress=new_state.progress,
            sources=[],
            evaluation=None,
            snapshot=new_state.as_dict(),
            task_attempt_id=None,
            created_at=now + timedelta(milliseconds=1),
        )
        # Подсказка из проверенной лестницы контента (не сгенерирована моделью).
        # Если hint is None — это общий шаблон, а не проверенный контент: не выдаём
        # ему статус «подтверждено учебным источником».
        if hint is not None:
            assistant.provider = "content"
            assistant.model = "authored-hint"
            assistant.prompt_version = "curated-content-v1"
            assistant.response_time_ms = 0
            try:
                from app.services.verification import curated_message_verification

                assistant.verification = curated_message_verification(
                    kind="hint",
                    explanation=message,
                    sources=[],
                    warnings=["Подсказка из проверенной лестницы; полное решение намеренно не раскрыто."],
                ).to_dict()
            except Exception:  # noqa: BLE001
                logger.warning("tutor_hint_verification_failed", exc_info=True)
        return await self._persist_turn(session, new_state, user_msg, assistant)

    # ------------------------------------------------------------- explain
    async def _handle_explain(
        self,
        user: User,
        session: TutorSession,
        task: Task,
        ctx: TaskContext,
        state: TutorState,
        messages: list[TutorMessage],
    ) -> TutorSessionOut:
        help_limit = help_limit_for(session.mode)
        if state.hints_used >= help_limit:
            raise AppError("help_limit_reached", HELP_LIMIT_TEXT, 409)
        if state.explain_count >= MAX_EXPLAINS:
            raise AppError(
                "explain_limit_reached",
                "Объяснение уже было. Попробуй применить его и записать ответ.",
                409,
            )
        ladder = list(ctx.hint_ladder or [])
        hint_for_prompt = (
            ladder[state.hint_index] if 0 <= state.hint_index < len(ladder) else None
        )
        history_block = self._history_block(messages)
        rag_block, sources = await self._retrieve_rag(task, extra="объяснение темы")

        explain_meta = None
        try:
            completion = await self.explainer_agent.explain(
                task=ctx,
                mode=session.mode,
                next_hint=hint_for_prompt,
                rag_block=rag_block,
                history_block=history_block,
                user_id=user.id,
                tutor_session_id=session.id,
            )
            response = completion.data
            explain_meta = completion.meta
        except AIError as exc:
            # Объяснение концепции есть в проверенном контенте — деградируем
            # безопасно, а не роняем сессию (usage-ошибка уже залогирована).
            logger.warning(
                "ExplainerAgent недоступен (%s); используем проверенный concept_explanation",
                exc.code,
            )
            response = fallback_explainer(ctx, next_hint=hint_for_prompt, mode=session.mode)

        leaked = any(
            leaks_answer(value, ctx)
            for value in (response.explanation, response.check_question, response.hint)
        )
        if leaked or not (response.explanation or "").strip():
            logger.warning("Explainer: answer leak/empty; using verified concept fallback")
            response = fallback_explainer(ctx, next_hint=hint_for_prompt, mode=session.mode)
            explain_meta = None
        if state.hints_used + 1 >= help_limit:
            response.explanation = (
                f"{response.explanation}\n\nЭто был последний шаг помощи. "
                "Теперь запиши ответ или открой разбор."
            )

        new_state = TutorState(**state.as_dict())
        new_state.hints_used = state.hints_used + 1
        new_state.explain_count = state.explain_count + 1
        new_state.help_level = max(state.help_level, 2)
        new_state.current_step = state.current_step + 1
        new_state.progress = progress_for(
            new_state.attempts, new_state.hints_used, new_state.help_level, status="active"
        )
        new_state.status = "active"

        now = _utcnow()
        user_msg = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="user",
            kind="explanation",
            content="Объясни тему",
            sources=None,
            created_at=now,
        )
        assistant = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="assistant",
            kind="explanation",
            content=response.explanation,
            hint=response.hint,
            explanation=response.explanation,
            next_question=response.check_question,
            status="in_progress",
            progress=new_state.progress,
            sources=sources or [],
            evaluation=None,
            snapshot=new_state.as_dict(),
            task_attempt_id=None,
            created_at=now + timedelta(milliseconds=1),
        )
        self._apply_ai_meta(assistant, explain_meta)
        try:
            from app.services.verification import (
                ai_message_verification,
                curated_message_verification,
            )

            if explain_meta is not None:
                assistant.verification = ai_message_verification(
                    explanation=response.explanation,
                    provider=getattr(explain_meta, "provider", None),
                    model=getattr(explain_meta, "model", None),
                    warnings=[
                        "Объяснение сгенерировано AI; проверен только его контекст, не каждое утверждение."
                    ],
                ).to_dict()
            else:
                assistant.verification = curated_message_verification(
                    kind="explanation",
                    explanation=response.explanation,
                    warnings=["Объяснение из проверенного авторского контента задания."],
                ).to_dict()
        except Exception:  # noqa: BLE001
            logger.warning("tutor_explain_verification_failed", exc_info=True)
        return await self._persist_turn(session, new_state, user_msg, assistant)

    # ---------------------------------------------------------------- help
    async def _handle_help(
        self,
        user: User,
        session: TutorSession,
        task: Task,
        ctx: TaskContext,
        state: TutorState,
        messages: list[TutorMessage],
        payload: TutorMessageCreate,
        content: str,
    ) -> TutorSessionOut:
        """Вопрос/просьба о помощи: без проверки, без попытки и без AI-спама.

        Свободный вопрос расходует один шаг помощи и возвращает следующую
        авторскую подсказку (kind='hint'). Это не TaskAttempt, не ошибка и не
        verification; эталон не раскрывается. После лимита — детерминированная
        граница, без новых AI-вызовов.
        """
        help_limit = help_limit_for(session.mode)
        if state.hints_used >= help_limit:
            return await self._persist_notice(session, state, content, HELP_LIMIT_TEXT)
        if session.mode == "practice":
            explicit_hints = self._assistant_hint_count(messages)
            if explicit_hints >= MAX_PRACTICE_HINTS:
                if state.explain_count < MAX_EXPLAINS:
                    return await self._persist_notice(
                        session,
                        state,
                        content,
                        "Подсказка в практике уже была. Нажми «Объясни», чтобы "
                        "разобрать метод, или запиши свой ответ.",
                    )
                return await self._persist_notice(session, state, content, HELP_LIMIT_TEXT)
        ladder = list(ctx.hint_ladder or [])
        if state.hint_index >= len(ladder):
            return await self._persist_notice(session, state, content, HELP_EXHAUSTED_TEXT)

        hint, _exhausted = next_hint_for(state, ladder)
        if hint and leaks_answer(hint, ctx):
            logger.warning("Tutor help: ladder hint leaks the answer; using safe general hint")
            hint = None
        new_state = TutorState(**state.as_dict())
        new_state.hints_used = state.hints_used + 1
        new_state.help_level = max(state.help_level, 2)
        new_state.current_step = state.current_step + 1
        new_state.hint_index = min(len(ladder), state.hint_index + 1)
        new_state.progress = progress_for(
            new_state.attempts, new_state.hints_used, new_state.help_level, status="active"
        )
        new_state.status = "active"

        if hint:
            message = f"Понимаю. Давай разберёмся по шагам.\n\n{hint}"
            next_question = "Попробуй применить подсказку и записать следующий шаг."
        else:
            message = (
                "Понимаю. Давай разберёмся по шагам: что известно из условия "
                "и что нужно найти?"
            )
            next_question = "Что известно из условия и что нужно найти?"
        if new_state.hints_used >= help_limit:
            message = (
                f"{message}\n\nЭто был последний шаг помощи. "
                "Теперь запиши ответ или открой разбор."
            )

        now = _utcnow()
        user_msg = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="user",
            kind="text",
            content=content[:1000],
            sources=None,
            created_at=now,
        )
        assistant = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="assistant",
            kind="hint",
            content=message,
            hint=hint,
            explanation=None,
            next_question=next_question,
            status="in_progress",
            progress=new_state.progress,
            sources=[],
            evaluation=None,
            snapshot=new_state.as_dict(),
            task_attempt_id=None,
            created_at=now + timedelta(milliseconds=1),
        )
        if hint is not None:
            assistant.provider = "content"
            assistant.model = "authored-hint"
            assistant.prompt_version = "curated-content-v1"
            assistant.response_time_ms = 0
            try:
                from app.services.verification import curated_message_verification

                assistant.verification = curated_message_verification(
                    kind="hint",
                    explanation=message,
                    sources=[],
                    warnings=[
                        "Подсказка из проверенной лестницы; полное решение намеренно не раскрыто."
                    ],
                ).to_dict()
            except Exception:  # noqa: BLE001
                logger.warning("tutor_help_verification_failed", exc_info=True)
        user_msg.response_time_ms = payload.response_time_ms
        return await self._persist_turn(session, new_state, user_msg, assistant)

    # --------------------------------------------------------------- solve
    async def _handle_solve(
        self,
        user: User,
        session: TutorSession,
        task: Task,
        ctx: TaskContext,
        state: TutorState,
        messages: list[TutorMessage],
    ) -> TutorSessionOut:
        """Явное «Разобрать решение» (по кнопке/подтверждению).

        Не попытка и не помощь: показывает проверенный полный разбор и эталон,
        переводит сессию в solution_shown, закрывает попытки/подсказки. Не
        вызывает AI и не создаёт TaskAttempt (задача не считается решённой).
        """
        turn = fallbacks.fallback_solution_turn(ctx, opened_by_user=True)
        new_state = TutorState(**state.as_dict())
        new_state.status = "solution_shown"
        new_state.help_level = 3
        new_state.progress = 100
        new_state.current_step = state.current_step + 1
        now = _utcnow()
        user_msg = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="user",
            kind="text",
            content="Разобрать решение",
            sources=None,
            created_at=now,
        )
        assistant = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="assistant",
            kind="solution",
            content=turn.message,
            hint=None,
            explanation=turn.explanation,
            next_question=turn.next_question,
            status="solution_shown",
            progress=100,
            sources=[],
            evaluation=None,
            snapshot=new_state.as_dict(),
            task_attempt_id=None,
            created_at=now + timedelta(milliseconds=1),
        )
        assistant.provider = "content"
        assistant.model = "authored-solution"
        assistant.prompt_version = "curated-content-v1"
        assistant.response_time_ms = 0
        try:
            from app.services.verification import curated_message_verification

            assistant.verification = curated_message_verification(
                kind="solution",
                explanation="Полное решение из проверенного авторского контента задания.",
                reference_answer=ctx.correct_answer or None,
                sources=[],
                warnings=[
                    "Разбор открыт по запросу ученика; задача отмечена как разобранная, а не решённая."
                ],
            ).to_dict()
        except Exception:  # noqa: BLE001
            logger.warning("tutor_solve_verification_failed", exc_info=True)
        return await self._persist_turn(session, new_state, user_msg, assistant)

    # -------------------------------------------------------------- answer
    async def _handle_answer(
        self,
        user: User,
        session: TutorSession,
        task: Task,
        ctx: TaskContext,
        state: TutorState,
        messages: list[TutorMessage],
        payload: TutorMessageCreate,
    ) -> TutorSessionOut:
        content = (payload.content or "").strip()
        if not content:
            raise AppError(
                "validation_error",
                "Проверьте правильность заполнения полей.",
                422,
                details=[{"field": "body.content", "message": "Поле content обязательно для action=message."}],
            )
        content = content[:1000]

        from app.services.learning import evaluate_answer

        check = evaluate_answer(task, content)
        deterministic = _check_to_dict(check, ctx)
        det_correct = bool(deterministic["is_correct"])
        attempts_new = state.attempts + 1

        # Evaluator Agent: при верном ответе LLM не вызывается; при неверном —
        # классифицирует ошибку, но не может изменить вердикт чекера.
        eval_completion = await self.evaluator_agent.evaluate(
            task=ctx,
            student_answer=content,
            deterministic=deterministic,
            attempt_number=attempts_new,
            mode=session.mode,
            user_id=user.id,
            tutor_session_id=session.id,
        )
        evaluation = eval_completion.data

        # Финальный guard: детерминированный чекер авторитетен.
        if det_correct and not evaluation.is_correct:
            await _record_tutor_quality_event(
                self.db,
                "evaluator_conflict",
                user_id=user.id,
                tutor_session_id=session.id,
                task_id=task.id,
                meta=eval_completion.meta,
                details={
                    "kind": "ai_rejected_correct_answer",
                    "deterministic_is_correct": True,
                    "ai_is_correct": False,
                    "student_answer": content[:300],
                },
            )
            evaluation = EvaluatorResult(
                is_correct=True,
                score=1.0,
                error_type=None,
                feedback=safe_evaluator_feedback(
                    ctx, True, None, deterministic.get("feedback")
                ),
                confidence=1.0,
            )
        elif not det_correct and evaluation.is_correct:
            logger.warning("Evaluator guard: AI marked non-canonical answer correct; overridden")
            await _record_tutor_quality_event(
                self.db,
                "evaluator_conflict",
                user_id=user.id,
                tutor_session_id=session.id,
                task_id=task.id,
                meta=eval_completion.meta,
                details={
                    "kind": "ai_accepted_wrong_answer",
                    "deterministic_is_correct": False,
                    "ai_is_correct": True,
                    "student_answer": content[:300],
                },
            )
            evaluation = EvaluatorResult(
                is_correct=False,
                score=0.25,
                error_type="unknown",
                feedback=safe_evaluator_feedback(ctx, False, "unknown", None),
                confidence=0.5,
            )
        else:
            safe_feedback = safe_evaluator_feedback(
                ctx, evaluation.is_correct, evaluation.error_type, evaluation.feedback
            )
            if safe_feedback != evaluation.feedback:
                evaluation = EvaluatorResult(
                    is_correct=evaluation.is_correct,
                    score=evaluation.score,
                    error_type=evaluation.error_type,
                    feedback=safe_feedback,
                    detected_step=evaluation.detected_step,
                    confidence=evaluation.confidence,
                )

        wrong_count = attempts_new
        if evaluation.is_correct:
            required_status = "solved"
            new_status = "solved"
            new_help = state.help_level
            progress = 100
            allowed_solution = False
            practice_offer = False
            next_hint = None
        elif wrong_count >= SOLUTION_THRESHOLD:
            required_status = "solution_shown"
            new_status = "solution_shown"
            new_help = 3
            progress = 100
            allowed_solution = True
            practice_offer = False
            next_hint = None
        else:
            required_status = "in_progress"
            new_status = "active"
            new_help = max(state.help_level, 1)
            progress = progress_for(
                attempts_new, state.hints_used, new_help, status="active"
            )
            allowed_solution = False
            practice_offer = session.mode == "practice" and wrong_count == 2
            next_hint = (
                ctx.hint_at(state.hint_index)
                if session.mode == "learning" and state.hint_index < len(ctx.hint_ladder)
                else None
            )

        profile_line, weak_line = await self._student_context(user)
        history_block = self._history_block(messages)
        rag_block, sources = await self._retrieve_rag(task, extra=content)

        # AI-ход тьютора. Любая AIError здесь → наружу (503/502), БД не тронута.
        completion = await self.tutor_agent.respond(
            task=ctx,
            mode=session.mode,
            evaluation=evaluation,
            student_answer=content,
            attempt_count=attempts_new,
            threshold=SOLUTION_THRESHOLD,
            hints_used=state.hints_used,
            help_level=new_help,
            required_status=required_status,
            required_progress=progress,
            next_hint=next_hint,
            allowed_to_show_solution=allowed_solution,
            practice_offer_solution=practice_offer,
            rag_block=rag_block,
            profile_line=profile_line,
            weak_topics_line=weak_line,
            history_block=history_block,
            user_id=user.id,
            tutor_session_id=session.id,
        )
        turn: TutorTurn = completion.data

        # Сервер переопределяет статус/progress; источники — только серверные.
        turn.status = required_status
        turn.progress = progress
        turn.evaluation = None

        if required_status == "solved":
            turn.hint = None
            if not (turn.message or "").strip():
                turn = fallbacks.fallback_solved_turn(ctx, evaluation.feedback)
        elif required_status == "solution_shown":
            if not fallbacks.solution_turn_adequate(turn, ctx):
                logger.warning(
                    "Tutor solution turn inadequate (нет полного разбора/эталона); "
                    "используем проверенный solution"
                )
                turn = fallbacks.fallback_solution_turn(ctx)
            turn.hint = None
        else:
            leaked_fields = leaking_tutor_fields(turn, ctx, allow_answer=False)
            if leaked_fields:
                logger.warning(
                    "Tutor answer leak detected in fields=%s; safe fallback",
                    ",".join(leaked_fields),
                )
                turn = fallbacks.fallback_wrong_turn(
                    mode=session.mode,
                    next_hint=next_hint,
                    feedback=evaluation.feedback,
                    practice_offer_solution=practice_offer,
                    task=ctx,
                    progress=progress,
                )
            # Подсказка из лестницы — только в learning и только следующая;
            # в practice подсказка на ходе-ответе не выдаётся.
            if session.mode == "learning" and next_hint:
                turn.hint = next_hint
            else:
                turn.hint = None
            turn.status = "in_progress"
            turn.progress = progress
            turn.evaluation = None

        new_state = TutorState(
            attempts=attempts_new,
            hints_used=state.hints_used,
            help_level=new_help,
            progress=progress,
            status=new_status,
            current_step=state.current_step + 1,
            hint_index=state.hint_index,
            explain_count=state.explain_count,
        )
        if (
            required_status == "in_progress"
            and session.mode == "learning"
            and next_hint
            and state.hint_index < len(ctx.hint_ladder)
        ):
            # Следующая ступень лестницы была предложена на этом ходе.
            new_state.hint_index = state.hint_index + 1

        # Запись попытки + knowledge/mistakes/progress/plan (helper backend-core,
        # без commit). После успешного AI-хода; при сбое — rollback.
        attempt_id: uuid.UUID | None = None
        now = _utcnow()
        try:
            from app.services.learning import record_task_attempt

            if self._record_supports_score_override is None:
                try:
                    params = inspect.signature(record_task_attempt).parameters
                    self._record_supports_score_override = "score_override" in params
                except (TypeError, ValueError):
                    self._record_supports_score_override = False
            kwargs: dict[str, Any] = {
                "mode": session.mode,
                "response_time_ms": payload.response_time_ms,
                "source": "tutor",
                "tutor_session_id": session.id,
                "feedback": evaluation.feedback,
                "error_type": (evaluation.error_type if not evaluation.is_correct else None),
                "hints_used": state.hints_used,
                "commit": False,
            }
            if self._record_supports_score_override and not evaluation.is_correct:
                kwargs["score_override"] = min(0.49, max(0.0, float(evaluation.score)))
            outcome = await record_task_attempt(
                self.db, user, task, content, **kwargs
            )
            await self.db.flush()
            if bool(outcome.is_correct) != bool(evaluation.is_correct):
                logger.warning(
                    "record_task_attempt is_correct=%s vs deterministic=%s (unexpected)",
                    outcome.is_correct,
                    evaluation.is_correct,
                )
            attempt_id = outcome.attempt.id
        except Exception:
            await self.db.rollback()
            raise

        evaluation_payload = {
            "is_correct": bool(evaluation.is_correct),
            "error_type": evaluation.error_type if not evaluation.is_correct else None,
            "feedback": evaluation.feedback,
            "score": float(evaluation.score),
        }
        user_msg = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="user",
            kind="text",
            content=content,
            sources=None,
            created_at=now,
        )
        assistant = TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="assistant",
            kind=("solution" if required_status == "solution_shown" else "text"),
            content=turn.message,
            hint=turn.hint,
            explanation=turn.explanation,
            next_question=turn.next_question,
            status=required_status,
            progress=progress,
            sources=sources or [],
            evaluation=evaluation_payload,
            snapshot=new_state.as_dict(),
            task_attempt_id=attempt_id,
            created_at=now + timedelta(milliseconds=1),
        )
        self._apply_ai_meta(assistant, completion.meta)
        user_msg.response_time_ms = payload.response_time_ms
        # До полного разбора/верного ответа не отдаём verification с эталоном:
        # иначе карточка «Проверка ответа» раскрывает правильный ответ уже на
        # 1–2-й попытке (утечка раньше порога 3). Сама проверка сохранена в
        # verification_results/task_attempts; в историю попадёт после завершения.
        if required_status != "in_progress" and outcome.verification is not None:
            assistant.verification = outcome.verification
        return await self._persist_turn(session, new_state, user_msg, assistant)

    # ================================================================ rewind
    async def rewind(self, user: User, session_id: Any) -> TutorSessionOut:
        session = await self._get_owned_session(user.id, session_id)
        messages = self._ordered_messages(session)
        pair = find_rewind_pair(messages)
        if pair is None:
            raise AppError(
                "nothing_to_rewind",
                "Откатывать нечего: в диалоге осталось только приветствие.",
                409,
            )
        user_idx, assistant_idx = pair
        user_msg = messages[user_idx]
        assistant_msg = messages[assistant_idx]
        remaining = [
            m for idx, m in enumerate(messages) if idx not in (user_idx, assistant_idx)
        ]
        task = session.task
        if task is None or getattr(task, "answer", None) is None:
            raise AppError("task_not_found", "Задание не найдено.", 404)
        ctx = self._context(task)

        # Восстанавливаем состояние предыдущего шага (snapshot предыдущего
        # assistant; fallback — вывод из оставшейся истории).
        previous_assistant = next(
            (m for m in reversed(remaining) if m.role == "assistant"), None
        )
        snapshot = getattr(previous_assistant, "snapshot", None) if previous_assistant else None
        if isinstance(snapshot, dict) and snapshot.get("current_step") is not None:
            new_state = TutorState.from_dict(snapshot)
        else:
            new_state = derive_state_from_messages(
                remaining, ladder_len=len(ctx.hint_ladder)
            )
        # Согласуем статус с фактическим последним assistant-сообщением.
        if previous_assistant is not None:
            last_status = str(getattr(previous_assistant, "status", "") or "")
            if last_status == "solution_shown":
                new_state.status = "solution_shown"
            elif last_status == "solved":
                new_state.status = "solved"
            else:
                new_state.status = "active"
        else:
            new_state = TutorState()
        if new_state.status == "active":
            new_state.progress = progress_for(
                new_state.attempts,
                new_state.hints_used,
                new_state.help_level,
                status="active",
            )
        else:
            new_state.progress = 100

        now = _utcnow()
        try:
            attempt_id = getattr(assistant_msg, "task_attempt_id", None)
            if attempt_id is not None:
                attempt = await self.db.get(TaskAttempt, attempt_id)
                if attempt is not None and attempt.reverted_at is None:
                    from app.services.learning import revert_attempt

                    await revert_attempt(self.db, attempt)
            apply_state_to_session(session, new_state)
            session.updated_at = now
            await self.db.delete(assistant_msg)
            await self.db.delete(user_msg)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        fresh = await self._reload(session.id)
        return self._to_out(fresh)

    @staticmethod
    def _apply_ai_meta(message: "TutorMessage", meta: Any) -> None:
        """Extension v2: сохранить версию модели/промпта и usage для истории."""
        if meta is None or message is None:
            return
        try:
            from decimal import Decimal

            message.provider = str(getattr(meta, "provider", "") or "")[:32] or None
            message.model = str(getattr(meta, "model", "") or "")[:64] or None
            message.prompt_version = str(getattr(meta, "prompt_version", "") or "")[:32] or None
            usage = getattr(meta, "usage", None)
            message.prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else None
            message.completion_tokens = (
                int(getattr(usage, "completion_tokens", 0) or 0) if usage else None
            )
            cost = getattr(meta, "estimated_cost_usd", None)
            message.cost_usd = Decimal(str(cost)) if cost is not None else None
            message.response_time_ms = int(getattr(meta, "latency_ms", 0) or 0)
        except Exception:  # noqa: BLE001 - метаданные не должны ломать ответ тьютора
            logger.warning("tutor_meta_attach_failed", exc_info=True)

    # ============================================================= persistence
    async def _persist_turn(
        self,
        session: TutorSession,
        new_state: TutorState,
        user_msg: TutorMessage,
        assistant: TutorMessage,
    ) -> TutorSessionOut:
        try:
            previous_status = session.status
            apply_state_to_session(session, new_state)
            session.updated_at = assistant.created_at
            session.last_activity_at = assistant.created_at
            self.db.add(user_msg)
            self.db.add(assistant)
            await self.db.flush()
            if assistant.verification and assistant.task_attempt_id is not None:
                try:
                    from app.services.verification import get_verification_engine

                    await get_verification_engine().link_result_to_tutor_message(
                        self.db,
                        tutor_message_id=assistant.id,
                        attempt_id=assistant.task_attempt_id,
                        tutor_session_id=assistant.session_id,
                    )
                except Exception:  # noqa: BLE001
                    logger.warning("tutor_verification_link_failed", exc_info=True)
            # Extension v2: уведомить связанных родителей о завершении занятия.
            if previous_status == "active" and new_state.status in ("solved", "solution_shown"):
                try:
                    from app.services.notifications import notify_parents_of_child

                    if new_state.status == "solved":
                        title = "Ребёнок решил задачу"
                        body = "Задание решено самостоятельно; результат и диалог доступны в истории."
                    else:
                        title = "Ребёнок открыл разбор"
                        body = "Открыт пошаговый разбор решения; результат доступен в истории."
                    await notify_parents_of_child(
                        self.db,
                        session.user_id,
                        "tutor_solved",
                        title,
                        body,
                        {
                            "tutor_session_id": str(session.id),
                            "task_id": str(session.task_id),
                            "status": new_state.status,
                        },
                    )
                except Exception:  # noqa: BLE001
                    logger.warning("tutor_parent_notify_failed", exc_info=True)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        fresh = await self._reload(session.id)
        return self._to_out(fresh)

    # ============================================================= serializers
    @staticmethod
    def _serialize_message(m: TutorMessage) -> TutorMessageOut:
        if m.role == "user":
            # У сообщений пользователя заполнены только id, role, kind, content, created_at.
            return TutorMessageOut(
                id=m.id,
                role="user",
                kind=m.kind,
                content=m.content,
                created_at=m.created_at,
            )
        sources: list[TutorSourceOut] = []
        for item in m.sources or []:
            if not isinstance(item, dict):
                continue
            try:
                sources.append(
                    TutorSourceOut(
                        title=str(item.get("title") or ""),
                        url=str(item.get("url") or ""),
                        excerpt=str(item.get("excerpt") or ""),
                        document_title=str(item.get("document_title") or ""),
                    )
                )
            except Exception:  # noqa: BLE001 - не отдаём битые sources
                continue
        evaluation: TutorEvaluationOut | None = None
        if isinstance(m.evaluation, dict) and "is_correct" in m.evaluation:
            try:
                evaluation = TutorEvaluationOut(
                    is_correct=bool(m.evaluation.get("is_correct")),
                    error_type=m.evaluation.get("error_type"),
                    feedback=str(m.evaluation.get("feedback") or ""),
                    score=float(m.evaluation.get("score") or 0.0),
                )
            except Exception:  # noqa: BLE001
                evaluation = None
        # Защита от старых сохранённых сообщений: до Release 1.1 промежуточные
        # неверные ответы могли нести verification с эталоном. Не отдаём его
        # наружу до завершения сессии (решение/разбор показываются ниже).
        verification = m.verification if isinstance(m.verification, dict) else None
        if (
            verification is not None
            and m.kind == "text"
            and isinstance(m.evaluation, dict)
            and not bool(m.evaluation.get("is_correct"))
            and str(m.status or "") == "in_progress"
        ):
            verification = None
        return TutorMessageOut(
            id=m.id,
            role="assistant",
            kind=m.kind,
            content=m.content,
            hint=m.hint,
            explanation=m.explanation,
            next_question=m.next_question,
            status=m.status,
            progress=m.progress,
            sources=sources,
            evaluation=evaluation,
            provider=m.provider,
            model=m.model,
            prompt_version=m.prompt_version,
            verification=verification,
            created_at=m.created_at,
        )

    def _to_out(self, session: TutorSession) -> TutorSessionOut:
        from app.services.catalog import task_to_detail

        messages = self._ordered_messages(session)
        state = state_from_session(session)
        help_limit = help_limit_for(session.mode)
        active = session.status == "active"
        answer_row = getattr(session.task, "answer", None) if session.task is not None else None
        ladder = list(getattr(answer_row, "hint_ladder", None) or [])
        explicit_hints = self._assistant_hint_count(messages)
        can_hint = (
            active
            and state.hints_used < help_limit
            and state.hint_index < len(ladder)
            and not (session.mode == "practice" and explicit_hints >= MAX_PRACTICE_HINTS)
        )
        can_explain = (
            active
            and state.hints_used < help_limit
            and state.explain_count < MAX_EXPLAINS
        )
        return TutorSessionOut(
            id=session.id,
            mode=session.mode,
            status=session.status,
            task=task_to_detail(session.task),
            attempts=session.attempts,
            hints_used=session.hints_used,
            help_level=session.help_level,
            progress=session.progress,
            current_step=session.current_step,
            attempts_limit=SOLUTION_THRESHOLD,
            help_limit=help_limit,
            can_hint=can_hint,
            can_explain=can_explain,
            can_solve=active,
            can_rewind=can_rewind(messages),
            duration_ms=int(session.duration_ms or 0),
            messages=[self._serialize_message(m) for m in messages],
            created_at=session.created_at,
            updated_at=session.updated_at,
        )


__all__ = ["TutorService"]
