"""Release 1.0 learning-flow: вопрос ≠ попытка, лимиты помощи, запрет утечки эталона.

Проверяем сервис тьютора на фейковых AI-агентах (без сети) и реальном seed
контента/БД (SQLite in-memory):
* «не понимаю…» — помощь: attempts не растёт, TaskAttempt не создаётся,
  evaluation/verification отсутствуют, эталон не раскрывается;
* 3 шага помощи -> граница; повторные вопросы не увеличивают счётчики и не
  плодят сообщения; can_hint/can_explain/can_solve соответствуют состоянию;
* 1-я и 2-я неверные попытки не содержат verification/эталона; 3-я показывает
  полный разбор с эталоном;
* «Разобрать решение» — отдельное действие: solution_shown, без попытки и без
  AI, с проверенным разбором; после него сессия закрыта;
* «Объясни» доступно один раз.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.errors import AppError
from app.db.base import Base
from app.db.seed import seed_all
from app.models import Task, TaskAttempt, TutorMessage, TutorSession, User
from app.schemas.tutor import TutorMessageCreate
from app.services.ai.schemas import EvaluatorResult, ExplainerResponse, TutorTurn
from app.services.tutor.intents import classify_message_intent
from app.services.tutor.service import HELP_LIMIT_TEXT, TutorService
from app.services.tutor.state import TutorState

NOW = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)


def _completion(data: Any) -> SimpleNamespace:
    return SimpleNamespace(data=data, meta=None)


class FakeRag:
    settings = SimpleNamespace(rag_top_k=4)

    async def search(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []

    def build_context(self, chunks: Any) -> str:
        return ""

    def sources(self, chunks: Any) -> list[dict[str, str]]:
        return []


class FakeTutorAgent:
    async def respond(self, **kwargs: Any) -> SimpleNamespace:
        task = kwargs["task"]
        status = kwargs.get("required_status", "in_progress")
        if status == "solved":
            message = f"Верно! Ответ: {task.correct_answer}."
        elif status == "solution_shown":
            message = (
                "Попытки закончились — давай разберём решение по шагам.\n\n"
                f"{task.solution}\n\nОтвет: {task.correct_answer}."
            )
        else:
            message = "Пока неверно. Подумай, какой следующий шаг сделать."
        return _completion(
            TutorTurn(
                message=message,
                status=status,
                progress=kwargs.get("required_progress", 30),
                next_question="Какой следующий шаг?",
            )
        )


class FakeEvaluator:
    async def evaluate(self, **kwargs: Any) -> SimpleNamespace:
        deterministic = kwargs["deterministic"]
        correct = bool(deterministic.get("is_correct"))
        return _completion(
            EvaluatorResult(
                is_correct=correct,
                score=1.0 if correct else 0.25,
                error_type=None if correct else "unknown",
                feedback="Верно!" if correct else "Пока неверно, проверь следующий шаг.",
                confidence=0.9,
            )
        )


class FakeExplainer:
    async def explain(self, **kwargs: Any) -> SimpleNamespace:
        return _completion(
            ExplainerResponse(
                explanation="Логарифм — это показатель степени: логарифм числа по основанию показывает, в какую степень его возвести.",
                check_question="Какое уравнение получится после перехода к степени?",
                hint=None,
            )
        )


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def db(engine):
    maker = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    async with maker() as session:
        yield session


async def _setup(db: AsyncSession, *, mode: str = "learning"):
    await seed_all(db, include_rag=False, include_extensions=True, commit=False)
    await db.commit()
    tasks = (await db.scalars(select(Task))).all()
    task = next(t for t in tasks if "7-x" in (t.statement or ""))
    user = User(
        email=f"tutor-learning-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="not-a-real-hash",
        display_name="Ученик",
        role="student",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    state = TutorState()
    session = TutorSession(
        id=uuid.uuid4(),
        user_id=user.id,
        task_id=task.id,
        mode=mode,
        status="active",
        attempts=0,
        hints_used=0,
        help_level=0,
        progress=10,
        current_step=1,
        hint_index=0,
        explain_count=0,
        snapshot=state.as_dict(),
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(session)
    await db.flush()
    db.add(
        TutorMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="assistant",
            kind="welcome",
            content="Привет! Давай разберём задачу.",
            status="in_progress",
            progress=10,
            snapshot=state.as_dict(),
            created_at=NOW,
        )
    )
    await db.commit()
    service = TutorService(db, ai_service=object(), rag_service=FakeRag())  # type: ignore[arg-type]
    service.tutor_agent = FakeTutorAgent()  # type: ignore[assignment]
    service.evaluator_agent = FakeEvaluator()  # type: ignore[assignment]
    service.explainer_agent = FakeExplainer()  # type: ignore[assignment]
    return user, session, task, service


def _msg(content: str, action: str = "message") -> TutorMessageCreate:
    return TutorMessageCreate(action=action, content=content)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text,intent",
    [
        ("я не понимаю", "help"),
        ("я не пойму тему", "help"),
        ("не понимаю, как избавиться от логарифма?", "help"),
        ("как избавиться от логарифма?", "help"),
        ("объясни, пожалуйста", "help"),
        ("не знаю", "help"),
        ("-25", "answer"),
        ("25", "answer"),
        ("ответ: -25", "answer"),
        ("x = -25", "answer"),
        ("получается -25", "answer"),
        ("сдаюсь", "solve_request"),
        ("покажи решение", "solve_request"),
    ],
)
def test_message_intent_classification(text: str, intent: str):
    assert classify_message_intent(text) == intent


@pytest.mark.asyncio
async def test_help_message_is_not_an_attempt_and_does_not_leak_answer(db):
    user, session, _task, service = await _setup(db)
    sid = session.id
    out = await service.post_message(
        user, sid, _msg("я не понимаю, как избавиться от логарифма?")
    )
    assert out.status == "active"
    assert out.attempts == 0 and out.hints_used == 1
    assert out.attempts_limit == 3 and out.help_limit == 3
    assert out.can_hint is True
    assert out.can_explain is True
    assert out.can_solve is True
    assistant = out.messages[-1]
    assert assistant.role == "assistant"
    assert assistant.kind == "hint"
    assert assistant.evaluation is None
    # У подсказки может быть curated-verification (без эталона); карточку
    # «Проверка ответа» UI для kind=hint не показывает. Эталона быть не должно.
    if assistant.verification is not None:
        assert assistant.verification.get("reference_answer") in (None, "")
    assert "не понимаю" in out.messages[-2].content
    payload = out.model_dump_json()
    assert "Правильный ответ" not in payload
    assert "Ответ неверный" not in payload
    assert "-25" not in payload
    n_attempts = await db.scalar(
        select(func.count()).select_from(TaskAttempt).where(TaskAttempt.tutor_session_id == sid)
    )
    assert n_attempts == 0


@pytest.mark.asyncio
async def test_help_limit_blocks_further_help_without_attempts_or_spam(db):
    user, session, _task, service = await _setup(db)
    sid = session.id
    for i in range(3):
        out = await service.post_message(user, sid, _msg("не понимаю"))
        assert out.attempts == 0
        assert out.hints_used == i + 1
    assert out.can_hint is False
    assert out.can_explain is False
    assert out.can_solve is True
    # Четвёртый вопрос после лимита: граница помощи, попытки не растут.
    out4 = await service.post_message(user, sid, _msg("ну не понимаю же"))
    assert out4.attempts == 0 and out4.hints_used == 3
    last = out4.messages[-1]
    assert last.content == HELP_LIMIT_TEXT
    assert last.evaluation is None and last.verification is None
    n_messages = len(out4.messages)
    # Повтор того же вопроса после границы не плодит сообщения и AI-вызовы.
    out5 = await service.post_message(user, sid, _msg("не понимаю"))
    assert out5.attempts == 0 and out5.hints_used == 3
    assert len(out5.messages) == n_messages
    n_attempts = await db.scalar(
        select(func.count()).select_from(TaskAttempt).where(TaskAttempt.tutor_session_id == sid)
    )
    assert n_attempts == 0


@pytest.mark.asyncio
async def test_wrong_attempts_hide_reference_until_third_then_show_solution(db):
    user, session, _task, service = await _setup(db)
    sid = session.id
    out1 = await service.post_message(user, sid, _msg("0"))
    assert out1.attempts == 1
    assert out1.status == "active"
    assert out1.messages[-1].kind == "text"
    assert out1.messages[-1].evaluation is not None
    assert out1.messages[-1].evaluation.is_correct is False
    assert out1.messages[-1].verification is None
    assert "-25" not in out1.model_dump_json()
    assert "Правильный ответ" not in out1.model_dump_json()

    out2 = await service.post_message(user, sid, _msg("1"))
    assert out2.attempts == 2
    assert out2.status == "active"
    assert out2.messages[-1].verification is None
    assert "-25" not in out2.model_dump_json()

    out3 = await service.post_message(user, sid, _msg("2"))
    assert out3.attempts == 3
    assert out3.status == "solution_shown"
    assert out3.can_hint is False and out3.can_explain is False and out3.can_solve is False
    solution = out3.messages[-1]
    assert solution.kind == "solution"
    assert solution.verification is not None
    verification_json = json.dumps(solution.verification, ensure_ascii=False)
    assert "-25" in verification_json
    assert "-25" in solution.content


@pytest.mark.asyncio
async def test_explicit_solve_is_not_attempt_and_shows_verified_solution(db):
    user, session, _task, service = await _setup(db)
    sid = session.id
    out = await service.post_message(user, sid, _msg("", action="solve"))
    assert out.status == "solution_shown"
    assert out.attempts == 0 and out.hints_used == 0
    assert out.can_solve is False and out.can_hint is False and out.can_explain is False
    solution = out.messages[-1]
    assert solution.kind == "solution"
    assert "Разбор" not in solution.content or "разберём" in solution.content
    assert "-25" in solution.content
    assert solution.evaluation is None
    assert solution.verification is not None
    assert "-25" in json.dumps(solution.verification, ensure_ascii=False)
    assert out.messages[-2].content == "Разобрать решение"
    n_attempts = await db.scalar(
        select(func.count()).select_from(TaskAttempt).where(TaskAttempt.tutor_session_id == sid)
    )
    assert n_attempts == 0
    # Сессия закрыта: новые сообщения/разбор недоступны.
    with pytest.raises(AppError) as exc:
        await service.post_message(user, sid, _msg("25"))
    assert exc.value.code == "tutor_session_closed"


@pytest.mark.asyncio
async def test_explain_once_and_help_budget(db):
    user, session, _task, service = await _setup(db)
    sid = session.id
    out1 = await service.post_message(user, sid, _msg("", action="explain"))
    assert out1.hints_used == 1
    assert out1.can_explain is False
    assert out1.messages[-1].kind == "explanation"
    with pytest.raises(AppError) as exc:
        await service.post_message(user, sid, _msg("", action="explain"))
    assert exc.value.code == "explain_limit_reached"
    # Остаток помощи (2 шага) — подсказки.
    out2 = await service.post_message(user, sid, _msg("", action="hint"))
    assert out2.hints_used == 2 and out2.can_hint is True
    out3 = await service.post_message(user, sid, _msg("", action="hint"))
    assert out3.hints_used == 3
    assert out3.can_hint is False and out3.can_explain is False and out3.can_solve is True
    with pytest.raises(AppError) as exc2:
        await service.post_message(user, sid, _msg("", action="hint"))
    assert exc2.value.code == "help_limit_reached"
    assert out3.attempts == 0


@pytest.mark.asyncio
async def test_typed_solve_request_asks_for_confirmation_without_counters(db):
    user, session, _task, service = await _setup(db)
    out = await service.post_message(user, session.id, _msg("сдаюсь"))
    assert out.attempts == 0 and out.hints_used == 0
    assert out.status == "active"
    last = out.messages[-1]
    assert last.kind == "text"
    assert last.evaluation is None and last.verification is None
    assert "Разобрать решение" in last.content
    assert "-25" not in out.model_dump_json()
