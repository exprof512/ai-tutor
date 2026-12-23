"""Семья, история, ошибки и уведомления (Extension v2) — интеграционные тесты.

Самодостаточны: временная SQLite-БД (aiosqlite), собственное тестовое
FastAPI-приложение с реальными роутерами/сервисами; живая PostgreSQL и
запущенный backend на :8000 не затрагиваются. Billing используется реальный
(``app.services.billing``) — планы сидируются через ``seed_plans``.

Покрытие:
* регистрация student/parent (+ admin запрещён), parent profile = null;
* привязка: запрос → pending → accept/reject → active → revoke → re-link;
  квоты max_children, дубли, self, неизвестный email, чужие заявки;
* разрешения (PATCH только ученик; зеркало share_history; немедленный эффект);
* чтение данных ребёнка родителем + 404/403/role_forbidden;
* история: объединение, фильтры, поиск, пагинация, history_days/402,
  detail tutor/attempt/diagnostic, чужое → 404;
* ошибки: список/фильтры/resolve, родительский доступ;
* уведомления: список/прочитано/read-all, helper'ы create/notify_parents;
* отчёт: базовый (FREE) и расширенный (FAMILY, family_reports).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1 import attempts as attempts_api
from app.api.v1 import auth as auth_api
from app.api.v1 import diagnostics as diagnostics_api
from app.api.v1 import family as family_api
from app.api.v1 import history as history_api
from app.api.v1 import notifications as notif_api
from app.api.v1 import users as users_api
from app.api.v1.deps import get_db
from app.core.errors import AppError, error_envelope, validation_details
from app.core.security import utcnow
from app.db.base import Base
from app.models import (
    DiagnosticAnswer,
    DiagnosticSession,
    FamilyGroup,
    FamilyLinkEvent,
    FamilyMember,
    KnowledgeMap,
    Notification,
    ParentStudentLink,
    ParentalPermission,
    StudyPlan,
    StudyPlanItem,
    Subscription,
    SubscriptionPlan,
    Task,
    TaskAnswer,
    TaskAttempt,
    TaskSource,
    Topic,
    TutorMessage,
    TutorSession,
    User,
    UserMistake,
    UserProfile,
)
from app.schemas.notifications import NotificationOut
from app.services.notifications import create_notification, notify_parents_of_child

API = "/api/v1"
PASSWORD = "Passw0rd!x"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest_asyncio.fixture
async def engine():
    """In-memory SQLite на тест (StaticPool — одно соединение, как в test_extension_schema)."""
    eng = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _enable_fk(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def maker(engine):
    return async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )


def _build_app(session_factory) -> FastAPI:
    """Мини-приложение с реальными роутерами и обработчиками ошибок как в main."""
    app = FastAPI()
    app.include_router(auth_api.router, prefix=API)
    app.include_router(users_api.router, prefix=API)
    app.include_router(history_api.router, prefix=API)
    app.include_router(notif_api.router, prefix=API)
    app.include_router(family_api.router, prefix=API)
    app.include_router(attempts_api.router, prefix=API)
    app.include_router(diagnostics_api.router, prefix=API)

    @app.exception_handler(AppError)
    async def _app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_envelope(),
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_envelope(
                "validation_error", "Проверьте правильность заполнения полей.", validation_details(exc.errors())
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 401: "unauthorized", 403: "forbidden", 405: "bad_request"}.get(
            int(exc.status_code), "bad_request"
        )
        return JSONResponse(
            status_code=int(exc.status_code), content=error_envelope(code, str(exc.detail))
        )

    async def _override_db():
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_db
    return app


@pytest_asyncio.fixture
async def client(maker):
    app = _build_app(maker)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(
    client: httpx.AsyncClient,
    role: str = "student",
    *,
    email: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    email = email or f"{role}-{uuid.uuid4().hex[:12]}@example.com"
    names = {"student": "Ученик Тестов", "parent": "Родитель Тестов"}
    res = await client.post(
        f"{API}/auth/register",
        json={
            "email": email,
            "password": PASSWORD,
            "display_name": name or names.get(role, "Пользователь"),
            "role": role,
        },
    )
    assert res.status_code == 201, res.text
    data = res.json()
    return {
        "user": data["user"],
        "id": data["user"]["id"],
        "email": email,
        "token": data["access_token"],
        "refresh": data["refresh_token"],
    }


async def _link_request(client: httpx.AsyncClient, parent: dict, student: dict, share_history: bool = True):
    return await client.post(
        f"{API}/family/link-requests",
        headers=_headers(parent["token"]),
        json={"student_email": student["email"], "share_history": share_history},
    )


async def _link_and_accept(
    client: httpx.AsyncClient,
    parent: dict,
    student: dict,
    *,
    share_history: bool = True,
    accept: bool = True,
) -> dict[str, Any]:
    res = await _link_request(client, parent, student, share_history)
    assert res.status_code == 201, res.text
    link = res.json()
    res2 = await client.post(
        f"{API}/family/link-requests/{link['id']}/respond",
        headers=_headers(student["token"]),
        json={"accept": accept, "share_history": share_history},
    )
    assert res2.status_code == 200, res2.text
    return res2.json()


async def _seed_task(
    maker,
    *,
    title: str = "Квадратные уравнения",
    statement: str = "Решите уравнение x^2 - 5x + 6 = 0.",
    exam_number: int = 1,
    reuse: dict[str, Any] | None = None,
) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    async with maker() as s:
        if reuse is not None:
            topic = await s.get(Topic, reuse["topic_id"])
            assert topic is not None
        else:
            topic = Topic(
                code=f"topic-{suffix}",
                exam_type="oge",
                subject_code="math",
                title=title,
                description="",
                order_index=1,
            )
            s.add(topic)
            await s.flush()
        task = Task(
            slug=f"task-{suffix}",
            exam_type="oge",
            subject_code="math",
            topic_id=topic.id,
            exam_number=exam_number,
            difficulty=2,
            task_type="short_answer",
            answer_format="text",
            statement=statement,
            choices=None,
            unit=None,
            has_formula=False,
            is_verified=True,
        )
        s.add(task)
        await s.flush()
        s.add(
            TaskAnswer(
                task_id=task.id,
                correct_answer="2;3",
                solution="x^2 - 5x + 6 = (x - 2)(x - 3), поэтому x1 = 2, x2 = 3.",
                concept_explanation="Квадратный трёхчлен раскладывается на множители по теореме Виета.",
                hint_ladder=["Найдите сумму и произведение корней.", "Разложите на множители."],
                criteria={"steps": ["разложение на множители", "оба корня"], "max_score": 2},
                tolerance=None,
            )
        )
        s.add(
            TaskSource(
                task_id=task.id,
                kind="exam_tutor_original",
                label="Авторское задание ExamTutor",
                url=None,
                publisher="ExamTutor",
                publication_year=2026,
            )
        )
        await s.commit()
        return {
            "topic_id": topic.id,
            "topic_title": topic.title,
            "task_id": str(task.id),
            "task_statement": statement,
        }


async def _add_attempt(
    maker,
    user_id: str,
    task_id: str,
    *,
    created_at: datetime | None = None,
    is_correct: bool = True,
    score: float | None = None,
    answer: str = "2;3",
    source: str = "standalone",
    error_type: str | None = None,
    mode: str = "practice",
    response_time_ms: int | None = 60000,
    duration_ms: int | None = None,
    verification_method: str | None = None,
    verification_confidence: float | None = None,
    tutor_session_id: str | None = None,
    reverted_at: datetime | None = None,
) -> str:
    when = created_at or utcnow()
    async with maker() as s:
        attempt = TaskAttempt(
            user_id=uuid.UUID(str(user_id)),
            task_id=uuid.UUID(str(task_id)),
            answer=answer,
            normalized_answer=answer.strip().lower(),
            is_correct=is_correct,
            score=(1.0 if is_correct else 0.0) if score is None else score,
            error_type=error_type,
            mode=mode,
            response_time_ms=response_time_ms,
            source=source,
            feedback="Проверено",
            reverted_at=reverted_at,
            created_at=when,
            updated_at=when,
            verification_method=verification_method,
            verification_confidence=verification_confidence,
            duration_ms=duration_ms,
            tutor_session_id=uuid.UUID(str(tutor_session_id)) if tutor_session_id else None,
        )
        s.add(attempt)
        await s.commit()
        return str(attempt.id)


async def _add_tutor(
    maker,
    user_id: str,
    task_id: str,
    *,
    created_at: datetime,
    status: str = "solved",
    messages: list[dict[str, Any]] | None = None,
    attempts: int = 1,
    hints_used: int = 1,
    duration_ms: int = 0,
    verification_status: str | None = "confirmed",
) -> str:
    updated = created_at + timedelta(minutes=2)
    async with maker() as s:
        session = TutorSession(
            user_id=uuid.UUID(str(user_id)),
            task_id=uuid.UUID(str(task_id)),
            mode="learning",
            status=status,
            attempts=attempts,
            hints_used=hints_used,
            help_level=1,
            progress=100 if status == "solved" else 40,
            current_step=2,
            hint_index=0,
            explain_count=0,
            duration_ms=duration_ms,
            last_activity_at=updated,
            verification_status=verification_status,
            created_at=created_at,
            updated_at=updated,
        )
        s.add(session)
        await s.flush()
        for message in messages or []:
            s.add(
                TutorMessage(
                    session_id=session.id,
                    role=message.get("role", "assistant"),
                    kind=message.get("kind", "text"),
                    content=message["content"],
                    hint=message.get("hint"),
                    explanation=message.get("explanation"),
                    next_question=message.get("next_question"),
                    status=message.get("status"),
                    progress=message.get("progress"),
                    sources=message.get("sources"),
                    evaluation=message.get("evaluation"),
                    provider=message.get("provider"),
                    model=message.get("model"),
                    prompt_version=message.get("prompt_version"),
                    response_time_ms=message.get("response_time_ms"),
                    verification=message.get("verification"),
                    created_at=message.get("created_at", created_at),
                )
            )
        await s.commit()
        return str(session.id)


async def _add_diagnostic(
    maker,
    user_id: str,
    task_id: str,
    topic_id: int,
    *,
    created_at: datetime,
    status: str = "completed",
    answers: list[dict[str, Any]] | None = None,
    task_ids: list[str] | None = None,
    summary: str = "Диагностика завершена: верных ответов 1 из 2.",
    readiness_percent: int = 42,
) -> str:
    session_id = uuid.uuid4()
    started = created_at
    completed = started + timedelta(minutes=10) if status == "completed" else None
    answers = answers or []
    correct = sum(1 for item in answers if item.get("is_correct", True))
    answer_task_ids = [
        uuid.UUID(str(task_ids[i])) if task_ids and i < len(task_ids) else uuid.UUID(str(task_id))
        for i in range(len(answers))
    ]
    asked_ids: list[str] = []
    for answer_task_id in answer_task_ids:
        if str(answer_task_id) not in asked_ids:
            asked_ids.append(str(answer_task_id))
    if not asked_ids:
        asked_ids = [str(task_id)]
    result: dict[str, Any] | None = None
    if status == "completed":
        result = {
            "session_id": str(session_id),
            "exam_type": "oge",
            "subject_code": "math",
            "completed_at": completed.isoformat() if completed else started.isoformat(),
            "answered_count": len(answers),
            "correct_count": correct,
            "ability_estimate": 0.25,
            "readiness_percent": readiness_percent,
            "readiness_level": "medium",
            "confidence": "medium",
            "summary": summary,
            "basis": "2 вопроса, 1 тема",
            "topics": [
                {
                    "topic_id": topic_id,
                    "title": "Квадратные уравнения",
                    "mastery": 0.32,
                    "confidence": 0.7,
                    "attempts": max(1, len(answers)),
                    "correct": correct,
                    "status": "weak",
                }
            ],
            "strengths": [],
            "weaknesses": [],
            "gaps": [
                {
                    "topic_id": topic_id,
                    "title": "Квадратные уравнения",
                    "mastery": 0.32,
                    "error_types": ["concept"],
                    "recommendation": "Повторите тему «Квадратные уравнения».",
                }
            ],
            "plan_id": None,
            "critical_gaps": [
                {
                    "skill_id": 1,
                    "skill_code": "oge_quadratic_roots",
                    "title": "Квадратные уравнения",
                    "topic_id": topic_id,
                    "topic_title": "Квадратные уравнения",
                    "mastery": 0.3,
                    "confidence": 0.8,
                    "recommendation": "Разберите метод разложения на множители.",
                }
            ],
            "overall_level": "medium",
            "stop_reason": "max_questions",
        }
    async with maker() as s:
        session = DiagnosticSession(
            id=session_id,
            user_id=uuid.UUID(str(user_id)),
            exam_type="oge",
            subject_code="math",
            status=status,
            total_questions=10,
            answered_count=len(answers),
            correct_count=correct,
            time_limit_seconds=900,
            started_at=started,
            expires_at=started + timedelta(minutes=15),
            completed_at=completed,
            asked_task_ids=asked_ids,
            ability_estimate=0.25,
            readiness_percent=readiness_percent if status == "completed" else None,
            result=result,
            stop_reason="max_questions" if status == "completed" else None,
            confidence=0.82 if status == "completed" else None,
            created_at=started,
            updated_at=completed or started,
        )
        s.add(session)
        await s.flush()
        for position, item in enumerate(answers):
            answer_text = item.get("answer", "2;3")
            is_correct = item.get("is_correct", True)
            s.add(
                DiagnosticAnswer(
                    session_id=session_id,
                    user_id=uuid.UUID(str(user_id)),
                    task_id=answer_task_ids[position] if position < len(answer_task_ids) else uuid.UUID(str(task_id)),
                    position=position,
                    answer=answer_text,
                    normalized_answer=answer_text.strip().lower(),
                    is_correct=is_correct,
                    score=item.get("score", 1.0 if is_correct else 0.0),
                    error_type=item.get("error_type"),
                    response_time_ms=item.get("response_time_ms", 30000),
                    created_at=started + timedelta(seconds=30 * (position + 1)),
                )
            )
        await s.commit()
        return str(session_id)


async def _add_mistake(
    maker,
    user_id: str,
    task_id: str,
    topic_id: int,
    *,
    error_type: str = "concept",
    wrong_count: int = 2,
    last_wrong_at: datetime | None = None,
    resolved_at: datetime | None = None,
) -> str:
    when = last_wrong_at or utcnow()
    async with maker() as s:
        mistake = UserMistake(
            user_id=uuid.UUID(str(user_id)),
            task_id=uuid.UUID(str(task_id)),
            topic_id=topic_id,
            error_type=error_type,
            wrong_count=wrong_count,
            last_wrong_at=when,
            resolved_at=resolved_at,
            created_at=when,
            updated_at=when,
        )
        s.add(mistake)
        await s.commit()
        return str(mistake.id)


async def _add_knowledge(
    maker,
    user_id: str,
    topic_id: int,
    *,
    attempts: int = 3,
    correct: int = 0,
    mastery: float = 0.2,
    confidence: float = 0.6,
    status: str = "weak",
    last_attempt_at: datetime | None = None,
) -> None:
    async with maker() as s:
        s.add(
            KnowledgeMap(
                user_id=uuid.UUID(str(user_id)),
                topic_id=topic_id,
                attempts=attempts,
                correct=correct,
                mastery=mastery,
                confidence=confidence,
                status=status,
                last_attempt_at=last_attempt_at or utcnow(),
            )
        )
        await s.commit()


async def _add_profile(maker, user_id: str, *, diagnostic_completed: bool = True) -> None:
    async with maker() as s:
        s.add(
            UserProfile(
                user_id=uuid.UUID(str(user_id)),
                exam_type="oge",
                subject_code="math",
                target_score=20,
                exam_date=(utcnow() + timedelta(days=100)).date(),
                daily_minutes=45,
                onboarding_completed=True,
                diagnostic_completed=diagnostic_completed,
            )
        )
        await s.commit()


async def _add_plan(maker, user_id: str, topic_id: int) -> str:
    when = utcnow() - timedelta(days=2)
    async with maker() as s:
        plan = StudyPlan(
            user_id=uuid.UUID(str(user_id)),
            exam_type="oge",
            subject_code="math",
            target_score=20,
            exam_date=(utcnow() + timedelta(days=100)).date(),
            daily_minutes=45,
            status="active",
            version=1,
            rationale="План по слабым темам.",
            generated_at=when,
            created_at=when,
            updated_at=when,
        )
        s.add(plan)
        await s.flush()
        s.add(
            StudyPlanItem(
                plan_id=plan.id,
                position=1,
                topic_id=topic_id,
                kind="gap",
                title="Квадратные уравнения",
                description="Повторить разложение на множители.",
                priority=1,
                estimated_minutes=30,
                status="not_started",
                mastery_at_plan=0.2,
                created_at=when,
                updated_at=when,
            )
        )
        await s.commit()
        return str(plan.id)


async def _seed_family_plan(maker, parent_id: str) -> None:
    """FAMILY-подписка родителя (family_reports=true, max_children=5, history_days=365)."""
    from app.services.billing.plans import seed_plans

    async with maker() as s:
        await seed_plans(s, commit=True)
        plan = await s.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == "family"))
        assert plan is not None
        now = utcnow()
        s.add(
            Subscription(
                user_id=uuid.UUID(str(parent_id)),
                plan_id=plan.id,
                status="active",
                billing_period="monthly",
                provider="manual",
                current_period_start=now - timedelta(days=1),
                current_period_end=now + timedelta(days=29),
            )
        )
        await s.commit()


async def _count(maker, model, *conditions) -> int:
    async with maker() as s:
        return int(await s.scalar(select(func.count()).select_from(model).where(*conditions)) or 0)


# ===========================================================================
# 1. Регистрация и роли
# ===========================================================================
@pytest.mark.asyncio
async def test_register_parent_and_student_roles(client):
    parent_email = f"parent-{uuid.uuid4().hex[:8]}@example.com"
    res = await client.post(
        f"{API}/auth/register",
        json={
            "email": parent_email,
            "password": PASSWORD,
            "display_name": "Родитель Регистрация",
            "role": "parent",
        },
    )
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["user"]["role"] == "parent"
    assert data["user"]["profile"] is None
    parent_token = data["access_token"]

    # /users/me: роль parent, профиль null.
    me = await client.get(f"{API}/users/me", headers=_headers(parent_token))
    assert me.status_code == 200
    assert me.json()["role"] == "parent"
    assert me.json()["profile"] is None

    # login / refresh работают для родителя.
    login = await client.post(
        f"{API}/auth/login", json={"email": parent_email, "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    assert login.json()["user"]["role"] == "parent"
    refreshed = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": login.json()["refresh_token"]}
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["user"]["role"] == "parent"
    assert refreshed.json()["user"]["profile"] is None

    # default role = student.
    default_email = f"student-{uuid.uuid4().hex[:8]}@example.com"
    res = await client.post(
        f"{API}/auth/register",
        json={"email": default_email, "password": PASSWORD, "display_name": "Ученик По Умолчанию"},
    )
    assert res.status_code == 201, res.text
    assert res.json()["user"]["role"] == "student"

    # admin запрещён (Literal → 422 validation_error), пользователь не создан.
    admin_email = f"admin-{uuid.uuid4().hex[:8]}@example.com"
    res = await client.post(
        f"{API}/auth/register",
        json={"email": admin_email, "password": PASSWORD, "display_name": "Не Админ", "role": "admin"},
    )
    assert res.status_code == 422, res.text
    assert res.json()["error"]["code"] == "validation_error"
    login = await client.post(f"{API}/auth/login", json={"email": admin_email, "password": PASSWORD})
    assert login.status_code == 401


@pytest.mark.asyncio
async def test_parent_profile_forbidden_student_profile_allowed(client, maker):
    parent = await _register(client, "parent")
    res = await client.put(
        f"{API}/users/me/profile",
        headers=_headers(parent["token"]),
        json={
            "exam_type": "oge",
            "subject_code": "math",
            "target_score": 20,
            "exam_date": (utcnow() + timedelta(days=90)).date().isoformat(),
            "daily_minutes": 45,
        },
    )
    assert res.status_code == 403, res.text
    assert res.json()["error"]["code"] == "role_forbidden"
    # профиль не создан
    async with maker() as s:
        assert await s.get(UserProfile, uuid.UUID(parent["id"])) is None

    # PATCH display_name родителю по-прежнему доступен.
    patched = await client.patch(
        f"{API}/users/me", headers=_headers(parent["token"]), json={"display_name": "Новое Имя"}
    )
    assert patched.status_code == 200
    assert patched.json()["display_name"] == "Новое Имя"


# ===========================================================================
# 2. Привязка: запрос → pending → accept → active
# ===========================================================================
@pytest.mark.asyncio
async def test_link_request_lifecycle_pending_to_active(client, maker):
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    parent_id, student_id = uuid.UUID(parent["id"]), uuid.UUID(student["id"])

    res = await _link_request(client, parent, student, share_history=True)
    assert res.status_code == 201, res.text
    link = res.json()
    link_id = link["id"]
    assert link["status"] == "pending_student"
    assert link["share_history"] is True
    assert link["direction"] == "outgoing"
    assert link["my_role"] == "parent"
    assert link["counterpart"]["id"] == student["id"]
    assert link["counterpart_role"] == "student"
    assert link["permissions"]["view_tutor_history"] is True
    assert link["parent_consent_accepted_at"] is not None
    assert link["parent_consent_version"]
    assert link["accepted_at"] is None and link["student_consent_accepted_at"] is None
    assert [event["event"] for event in link["events"]] == ["requested"]

    # БД: группа и parent-membership созданы; ребёнок — ещё НЕТ; permissions нет.
    async with maker() as s:
        groups = (await s.scalars(select(FamilyGroup).where(FamilyGroup.owner_user_id == parent_id))).all()
        assert len(groups) == 1 and groups[0].name
        members = (await s.scalars(select(FamilyMember).where(FamilyMember.family_group_id == groups[0].id))).all()
        assert [(m.user_id, m.member_role) for m in members] == [(parent_id, "parent")]
        row = await s.scalar(select(ParentStudentLink).where(ParentStudentLink.id == uuid.UUID(link_id)))
        assert row is not None and row.status == "pending_student"
        assert row.family_group_id == groups[0].id
        perm = await s.scalar(select(ParentalPermission).where(ParentalPermission.link_id == row.id))
        assert perm is None
        child_member = await s.scalar(
            select(FamilyMember).where(FamilyMember.family_group_id == groups[0].id, FamilyMember.user_id == student_id)
        )
        assert child_member is None
        events = (await s.scalars(select(FamilyLinkEvent).where(FamilyLinkEvent.link_id == row.id))).all()
        assert [e.event for e in events] == ["requested"]
    # Уведомление ученику о запросе.
    notif = await client.get(f"{API}/notifications", headers=_headers(student["token"]))
    assert notif.status_code == 200
    assert notif.json()["unread_count"] == 1
    assert notif.json()["items"][0]["type"] == "family_link"
    assert notif.json()["items"][0]["data"]["link_id"] == link_id

    # Ученик видит входящую заявку.
    incoming = await client.get(f"{API}/family/link-requests", headers=_headers(student["token"]))
    assert incoming.status_code == 200
    assert incoming.json()["total"] == 1
    pending = incoming.json()["items"][0]
    assert pending["id"] == link_id and pending["direction"] == "incoming"
    assert pending["my_role"] == "student" and pending["counterpart"]["id"] == parent["id"]

    # Родитель видит pending в links и pending_requests.
    links = await client.get(f"{API}/family/links", headers=_headers(parent["token"]))
    assert links.status_code == 200
    assert links.json()["pending_count"] == 1 and links.json()["active_count"] == 0
    assert [item["id"] for item in links.json()["pending_requests"]] == [link_id]
    assert [item["id"] for item in links.json()["links"]] == [link_id]
    assert links.json()["items"] == links.json()["links"]
    # До подтверждения ребёнок не виден в children.
    children = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert children.status_code == 200
    assert children.json()["items"] == []
    assert children.json()["pending_requests_count"] == 1

    # Accept с share_history=true.
    res = await client.post(
        f"{API}/family/link-requests/{link_id}/respond",
        headers=_headers(student["token"]),
        json={"accept": True, "share_history": True},
    )
    assert res.status_code == 200, res.text
    accepted = res.json()
    assert accepted["status"] == "active"
    assert accepted["accepted_at"] is not None
    assert accepted["student_consent_accepted_at"] is not None
    assert accepted["student_consent_version"] == "v1"
    assert accepted["share_history"] is True
    assert accepted["permissions"]["view_tutor_history"] is True
    assert [event["event"] for event in accepted["events"]] == ["requested", "accepted"]

    # БД: permissions + child membership + событие accepted.
    async with maker() as s:
        row = await s.scalar(select(ParentStudentLink).where(ParentStudentLink.id == uuid.UUID(link_id)))
        assert row.status == "active" and row.accepted_at is not None
        link_perms = await s.scalar(select(ParentalPermission).where(ParentalPermission.link_id == row.id))
        assert link_perms is not None
        assert {name: getattr(link_perms, name) for name in (
            "view_progress", "view_diagnostics", "view_plan", "view_tutor_history",
            "view_statistics", "receive_notifications",
        )} == {name: True for name in (
            "view_progress", "view_diagnostics", "view_plan", "view_tutor_history",
            "view_statistics", "receive_notifications",
        )}
        member = await s.scalar(
            select(FamilyMember).where(FamilyMember.family_group_id == row.family_group_id, FamilyMember.user_id == student_id)
        )
        assert member is not None and member.member_role == "child"
        events = (await s.scalars(select(FamilyLinkEvent).where(FamilyLinkEvent.link_id == row.id).order_by(FamilyLinkEvent.created_at))).all()
        assert [e.event for e in events] == ["requested", "accepted"]

    # Родитель видит ребёнка; уведомление о подтверждении + счётчик по child_id.
    children = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert children.status_code == 200
    body = children.json()
    assert body["pending_requests_count"] == 0
    assert len(body["items"]) == 1 == len(body["children"])
    entry = body["items"][0]
    assert entry["link_id"] == link_id and entry["student"]["id"] == student["id"]
    assert entry["permissions"]["view_tutor_history"] is True
    assert entry["restricted"] is False
    assert entry["summary"] is not None and entry["summary"]["attempts_count"] == 0
    assert entry["readiness"] is not None

    parent_notifs = await client.get(f"{API}/notifications", headers=_headers(parent["token"]))
    types = [item["type"] for item in parent_notifs.json()["items"]]
    assert "family_link" in types
    accepted_notif = next(item for item in parent_notifs.json()["items"] if item["data"].get("event") == "accepted")
    assert accepted_notif["data"]["child_id"] == student["id"]
    assert entry["unread_notifications"] >= 1

    # Student links view.
    slinks = await client.get(f"{API}/family/links", headers=_headers(student["token"]))
    assert slinks.status_code == 200
    active = next(item for item in slinks.json()["links"] if item["id"] == link_id)
    assert active["status"] == "active" and active["direction"] == "incoming"
    assert slinks.json()["pending_requests"] == []


# ===========================================================================
# 3. Reject / ошибки respond / повторная заявка
# ===========================================================================
@pytest.mark.asyncio
async def test_reject_flow_and_respond_guards(client, maker):
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    other_student = await _register(client, "student")

    link = (await _link_request(client, parent, student)).json()
    link_id = link["id"]

    # Родитель не может отвечать за ученика.
    res = await client.post(
        f"{API}/family/link-requests/{link_id}/respond",
        headers=_headers(parent["token"]),
        json={"accept": True},
    )
    assert res.status_code == 403 and res.json()["error"]["code"] == "role_forbidden"
    # Чужой ученик — 404 (не раскрываем заявку).
    res = await client.post(
        f"{API}/family/link-requests/{link_id}/respond",
        headers=_headers(other_student["token"]),
        json={"accept": True},
    )
    assert res.status_code == 404 and res.json()["error"]["code"] == "link_request_not_found"
    # Несуществующая заявка.
    res = await client.post(
        f"{API}/family/link-requests/{uuid.uuid4()}/respond",
        headers=_headers(student["token"]),
        json={"accept": True},
    )
    assert res.status_code == 404

    # Reject.
    res = await client.post(
        f"{API}/family/link-requests/{link_id}/respond",
        headers=_headers(student["token"]),
        json={"accept": False},
    )
    assert res.status_code == 200, res.text
    rejected = res.json()
    assert rejected["status"] == "rejected" and rejected["rejected_at"] is not None
    assert rejected["student_consent_accepted_at"] is None
    async with maker() as s:
        row = await s.scalar(select(ParentStudentLink).where(ParentStudentLink.id == uuid.UUID(link_id)))
        assert row.status == "rejected"
        assert await s.scalar(select(ParentalPermission).where(ParentalPermission.link_id == row.id)) is None
        member = await s.scalar(
            select(FamilyMember).where(FamilyMember.family_group_id == row.family_group_id, FamilyMember.user_id == uuid.UUID(student["id"]))
        )
        assert member is None
        events = (await s.scalars(select(FamilyLinkEvent).where(FamilyLinkEvent.link_id == row.id).order_by(FamilyLinkEvent.created_at))).all()
        assert [e.event for e in events] == ["requested", "rejected"]

    # Повторный ответ → 409 link_not_pending.
    res = await client.post(
        f"{API}/family/link-requests/{link_id}/respond",
        headers=_headers(student["token"]),
        json={"accept": True},
    )
    assert res.status_code == 409 and res.json()["error"]["code"] == "link_not_pending"
    # Менять разрешения у неактивной (rejected) связи нельзя.
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(student["token"]),
        json={"view_tutor_history": False},
    )
    assert res.status_code == 409 and res.json()["error"]["code"] == "link_not_active"

    # Родитель не видит ребёнка; заявка больше не pending.
    children = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert children.json()["items"] == []
    requests = await client.get(f"{API}/family/link-requests", headers=_headers(student["token"]))
    assert requests.json()["items"] == []

    # После reject можно отправить новую заявку.
    res = await _link_request(client, parent, student)
    assert res.status_code == 201, res.text
    new_link = res.json()
    assert new_link["id"] != link_id and new_link["status"] == "pending_student"

    # Ученик может отменить pending через DELETE: статус revoked, 204.
    res = await client.delete(f"{API}/family/links/{new_link['id']}", headers=_headers(student["token"]))
    assert res.status_code == 204
    async with maker() as s:
        row = await s.scalar(select(ParentStudentLink).where(ParentStudentLink.id == uuid.UUID(new_link["id"])))
        assert row.status == "revoked" and row.revoked_by_user_id == uuid.UUID(student["id"])
    # Идемпотентный повторный DELETE.
    res = await client.delete(f"{API}/family/links/{new_link['id']}", headers=_headers(student["token"]))
    assert res.status_code == 204
    # Чужой не может удалить связь.
    res = await client.delete(f"{API}/family/links/{new_link['id']}", headers=_headers(other_student["token"]))
    assert res.status_code == 404 and res.json()["error"]["code"] == "link_not_found"


# ===========================================================================
# 4. Квоты, дубли, self, неизвестный email
# ===========================================================================
@pytest.mark.asyncio
async def test_quota_duplicate_self_unknown_target(client, maker):
    parent = await _register(client, "parent")
    student1 = await _register(client, "student")
    student2 = await _register(client, "student")
    other_parent = await _register(client, "parent")

    # self.
    res = await client.post(
        f"{API}/family/link-requests",
        headers=_headers(parent["token"]),
        json={"student_email": parent["email"]},
    )
    assert res.status_code == 422, res.text
    assert res.json()["error"]["code"] == "cannot_link_self"

    # неизвестный email.
    res = await client.post(
        f"{API}/family/link-requests",
        headers=_headers(parent["token"]),
        json={"student_email": f"nobody-{uuid.uuid4().hex[:8]}@example.com"},
    )
    assert res.status_code == 404 and res.json()["error"]["code"] == "student_not_found"

    # email родителя — тоже 404 student_not_found (не раскрываем роль).
    res = await client.post(
        f"{API}/family/link-requests",
        headers=_headers(parent["token"]),
        json={"student_email": other_parent["email"]},
    )
    assert res.status_code == 404 and res.json()["error"]["code"] == "student_not_found"

    # Первая заявка (pending) занимает FREE-квоту max_children=1.
    res = await _link_request(client, parent, student1)
    assert res.status_code == 201, res.text
    first_id = res.json()["id"]

    # Дубль pending → 409 (до проверки квоты).
    res = await _link_request(client, parent, student1)
    assert res.status_code == 409 and res.json()["error"]["code"] == "link_already_exists"

    # Вторая заявка → 402 quota_exceeded с понятным сообщением.
    res = await _link_request(client, parent, student2)
    assert res.status_code == 402, res.text
    err = res.json()["error"]
    assert err["code"] == "quota_exceeded"
    assert "Лимит" in err["message"] and "Family" in err["message"]
    details = err["details"]
    assert isinstance(details, dict)
    assert details["metric"] == "max_children" and details["limit"] == 1
    assert details["used"] == 1 and details["upgrade_required"] is True

    # Никакой второй связи не создано.
    async with maker() as s:
        rows = (await s.scalars(select(ParentStudentLink).where(ParentStudentLink.parent_user_id == uuid.UUID(parent["id"])))).all()
        assert [str(r.id) for r in rows] == [first_id]
        assert (await s.scalars(select(FamilyGroup).where(FamilyGroup.owner_user_id == uuid.UUID(parent["id"])))).all()

    # FAMILY-план снимает квоту (max_children=5) и дубль active → 409.
    await _seed_family_plan(maker, parent["id"])
    res = await _link_request(client, parent, student2)
    assert res.status_code == 201, res.text
    # Accept student1, затем повторная заявка к нему → 409 (already active).
    res = await client.post(
        f"{API}/family/link-requests/{first_id}/respond",
        headers=_headers(student1["token"]),
        json={"accept": True},
    )
    assert res.status_code == 200
    res = await _link_request(client, parent, student1)
    assert res.status_code == 409 and res.json()["error"]["code"] == "link_already_exists"
    assert "уже привязан" in res.json()["error"]["message"]

    # Родитель не может звать student-only эндпоинты.
    res = await client.get(f"{API}/family/link-requests", headers=_headers(parent["token"]))
    assert res.status_code == 403 and res.json()["error"]["code"] == "role_forbidden"


# ===========================================================================
# 5. Отзыв: немедленный эффект, удаление child из family_members, re-link
# ===========================================================================
@pytest.mark.asyncio
async def test_revoke_immediate_and_relink(client, maker):
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    parent_id, student_id = uuid.UUID(parent["id"]), uuid.UUID(student["id"])

    link = await _link_and_accept(client, parent, student)
    link_id = link["id"]

    # Student revoke.
    res = await client.delete(f"{API}/family/links/{link_id}", headers=_headers(student["token"]))
    assert res.status_code == 204
    async with maker() as s:
        row = await s.scalar(select(ParentStudentLink).where(ParentStudentLink.id == uuid.UUID(link_id)))
        assert row.status == "revoked" and row.revoked_at is not None
        assert row.revoked_by_user_id == student_id
        member = await s.scalar(
            select(FamilyMember).where(FamilyMember.family_group_id == row.family_group_id, FamilyMember.user_id == student_id)
        )
        assert member is None
        parent_member = await s.scalar(
            select(FamilyMember).where(FamilyMember.family_group_id == row.family_group_id, FamilyMember.user_id == parent_id)
        )
        assert parent_member is not None
        events = (await s.scalars(select(FamilyLinkEvent).where(FamilyLinkEvent.link_id == row.id).order_by(FamilyLinkEvent.created_at))).all()
        assert events[-1].event == "revoked"
        assert events[-1].details["by_role"] == "student"

    # Немедленно: parent children пуст, overview → 404 child_not_found.
    children = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert children.json()["items"] == []
    overview = await client.get(f"{API}/family/children/{student['id']}/overview", headers=_headers(parent["token"]))
    assert overview.status_code == 404 and overview.json()["error"]["code"] == "child_not_found"
    history = await client.get(f"{API}/family/children/{student['id']}/history", headers=_headers(parent["token"]))
    assert history.status_code == 404

    # Родитель получил уведомление об отзыве.
    pn = await client.get(f"{API}/notifications?unread_only=true", headers=_headers(parent["token"]))
    assert any(item["data"].get("event") == "revoked" for item in pn.json()["items"])

    # Повторная привязка после revoke возможна (новая заявка/новая запись).
    res = await _link_request(client, parent, student)
    assert res.status_code == 201, res.text
    new_link = res.json()
    assert new_link["id"] != link_id and new_link["status"] == "pending_student"
    res = await client.post(
        f"{API}/family/link-requests/{new_link['id']}/respond",
        headers=_headers(student["token"]),
        json={"accept": True},
    )
    assert res.status_code == 200
    active = res.json()
    assert active["status"] == "active" and active["id"] != link_id
    res = await client.get(f"{API}/family/children/{student['id']}/overview", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text

    # Parent revoke тоже работает и уведомляет ученика.
    res = await client.delete(f"{API}/family/links/{active['id']}", headers=_headers(parent["token"]))
    assert res.status_code == 204
    children = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert children.json()["items"] == []
    async with maker() as s:
        row = await s.scalar(select(ParentStudentLink).where(ParentStudentLink.id == uuid.UUID(active["id"])))
        assert row.status == "revoked" and row.revoked_by_user_id == parent_id
        member = await s.scalar(
            select(FamilyMember).where(FamilyMember.family_group_id == row.family_group_id, FamilyMember.user_id == student_id)
        )
        assert member is None
    sn = await client.get(f"{API}/notifications", headers=_headers(student["token"]))
    assert any(item["data"].get("event") == "revoked" for item in sn.json()["items"])


# ===========================================================================
# 6. Разрешения: только ученик, зеркало share_history, немедленный эффект
# ===========================================================================
@pytest.mark.asyncio
async def test_permissions_patch_mirror_and_immediate_effect(client, maker):
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    other_student = await _register(client, "student")
    link = await _link_and_accept(client, parent, student, share_history=True)
    link_id = link["id"]
    student_url = f"{API}/family/children/{student['id']}"

    # Родитель не может менять разрешения.
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(parent["token"]),
        json={"view_tutor_history": False},
    )
    assert res.status_code == 403 and res.json()["error"]["code"] == "role_forbidden"
    # Чужой ученик → 404.
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(other_student["token"]),
        json={"view_tutor_history": False},
    )
    assert res.status_code == 404 and res.json()["error"]["code"] == "link_not_found"
    # Пустое тело → 422; лишнее поле → 422.
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(student["token"]),
        json={},
    )
    assert res.status_code == 422 and res.json()["error"]["code"] == "validation_error"
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(student["token"]),
        json={"unknown_permission": True},
    )
    assert res.status_code == 422

    # Ученик закрывает историю: view_tutor_history=false, share_history зеркалится.
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(student["token"]),
        json={"view_tutor_history": False},
    )
    assert res.status_code == 200, res.text
    updated = res.json()
    assert updated["share_history"] is False
    assert updated["permissions"]["view_tutor_history"] is False
    assert updated["permissions"]["view_progress"] is True
    assert updated["events"][-1]["event"] == "permissions_changed"
    assert updated["events"][-1]["details"]["changed"] == {"view_tutor_history": False}

    # История ребёнка немедленно недоступна родителю (403 permission_denied), но прогресс — доступен.
    res = await client.get(f"{student_url}/history", headers=_headers(parent["token"]))
    assert res.status_code == 403 and res.json()["error"]["code"] == "permission_denied"
    res = await client.get(f"{student_url}/history/task_attempt/{uuid.uuid4()}", headers=_headers(parent["token"]))
    assert res.status_code == 403 and res.json()["error"]["code"] == "permission_denied"
    res = await client.get(f"{student_url}/progress", headers=_headers(parent["token"]))
    assert res.status_code == 200
    # Собственная история ученика по-прежнему работает.
    res = await client.get(f"{API}/history", headers=_headers(student["token"]))
    assert res.status_code == 200

    # Ученик снова открывает историю и выключает view_progress.
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(student["token"]),
        json={"view_tutor_history": True, "view_progress": False},
    )
    assert res.status_code == 200
    assert res.json()["permissions"]["view_tutor_history"] is True
    assert res.json()["share_history"] is True
    for path in ("overview", "progress", "mistakes", "report"):
        res = await client.get(f"{student_url}/{path}", headers=_headers(parent["token"]))
        assert res.status_code == 403, f"{path}: {res.status_code} {res.text}"
        assert res.json()["error"]["code"] == "permission_denied"
    # Список детей остаётся доступен, но сводка ограничена.
    children = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert children.status_code == 200
    entry = children.json()["items"][0]
    assert entry["restricted"] is True
    assert entry["summary"] is None and entry["readiness"] is None and entry["plan_progress"] is None
    assert entry["permissions"]["view_progress"] is False

    # Выключаем остальные разрешения — соответствующие разделы 403.
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(student["token"]),
        json={
            "view_progress": True,
            "view_diagnostics": False,
            "view_plan": False,
            "view_statistics": False,
            "receive_notifications": False,
        },
    )
    assert res.status_code == 200
    assert res.json()["permissions"]["view_statistics"] is False
    res = await client.get(f"{student_url}/diagnostics", headers=_headers(parent["token"]))
    assert res.status_code == 403
    res = await client.get(f"{student_url}/plan", headers=_headers(parent["token"]))
    assert res.status_code == 403
    # overview остаётся (view_progress=true), но секции скрыты.
    res = await client.get(f"{student_url}/overview", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    ov = res.json()
    assert ov["progress"] is not None and ov["summary"] is not None
    assert ov["plan"] is None
    assert ov["statistics"] is None
    assert ov["latest_diagnostic"] is None
    assert ov["permissions"]["view_plan"] is False

    # Ошибки в БД: одна строка permissions на link, зеркало share_history.
    async with maker() as s:
        row = await s.scalar(select(ParentStudentLink).where(ParentStudentLink.id == uuid.UUID(link_id)))
        perm = await s.scalar(select(ParentalPermission).where(ParentalPermission.link_id == row.id))
        assert perm is not None and perm.view_tutor_history is True and row.share_history is True
        assert perm.updated_by_user_id == uuid.UUID(student["id"])
        assert perm.receive_notifications is False


# ===========================================================================
# 7. Данные ребёнка: overview / progress / diagnostics / plan / report
# ===========================================================================
@pytest.mark.asyncio
async def test_parent_child_reads_rich_summary_overview_and_foreign_404(client, maker):
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    stranger_parent = await _register(client, "parent")
    other_student = await _register(client, "student")
    world = await _seed_task(maker)
    task_id, topic_id = world["task_id"], world["topic_id"]
    world2 = await _seed_task(
        maker, title=world["topic_title"], statement="Найдите вероятность события.", exam_number=2, reuse=world
    )
    now = utcnow()

    # Данные ученика: профиль, 3 попытки, слабая тема, диагностика, план, ошибка, тьютор.
    await _add_profile(maker, student["id"], diagnostic_completed=True)
    await _add_attempt(maker, student["id"], task_id, created_at=now - timedelta(days=1), is_correct=False, score=0.0, error_type="concept", answer="1;2")
    await _add_attempt(maker, student["id"], task_id, created_at=now - timedelta(days=2), is_correct=True, answer="2;3")
    await _add_attempt(maker, student["id"], task_id, created_at=now - timedelta(days=3), is_correct=True, answer="2;3")
    await _add_knowledge(maker, student["id"], topic_id, attempts=3, correct=2, mastery=0.22, confidence=0.6, status="weak")
    diag_id = await _add_diagnostic(
        maker, student["id"], task_id, topic_id,
        created_at=now - timedelta(days=2),
        answers=[{"answer": "2;3", "is_correct": True}, {"answer": "1;2", "is_correct": False, "error_type": "concept"}],
        task_ids=[task_id, world2["task_id"]],
    )
    await _add_plan(maker, student["id"], topic_id)
    await _add_mistake(maker, student["id"], task_id, topic_id, error_type="concept", wrong_count=1, last_wrong_at=now - timedelta(days=1))
    tutor_id = await _add_tutor(
        maker, student["id"], task_id, created_at=now - timedelta(days=1),
        messages=[{"role": "assistant", "kind": "welcome", "content": "Привет! Давай решим уравнение.", "model": "deepseek-chat", "provider": "deepseek", "prompt_version": "tutor-v1", "created_at": now - timedelta(days=1)}],
    )

    link = await _link_and_accept(client, parent, student)
    base = f"{API}/family/children/{student['id']}"

    # children summary
    res = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    entry = res.json()["items"][0]
    assert entry["student"]["id"] == student["id"]
    assert entry["summary"]["attempts_count"] == 3
    assert entry["summary"]["correct_attempts"] == 2
    assert entry["summary"]["tasks_solved"] == 1
    assert entry["weak_topics"] and entry["weak_topics"][0]["topic_id"] == topic_id
    assert entry["last_activity"] is not None and entry["last_activity"]["activity_type"] in {"task_attempt", "tutor_session", "diagnostic"}
    assert entry["plan_progress"]["total_items"] == 1 and entry["plan_progress"]["completed_items"] == 0
    assert entry["readiness"]["status"] in {"insufficient_data", "ready"}

    # overview
    res = await client.get(f"{base}/overview", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    ov = res.json()
    assert ov["student"]["id"] == student["id"]
    assert ov["profile"]["exam_type"] == "oge" and ov["goal"]["subject_code"] == "math"
    assert ov["summary"]["attempts_count"] == 3 and ov["summary"]["accuracy_percent"] == 66.7
    assert ov["readiness"]["status"] in {"insufficient_data", "ready"}
    assert ov["weak_topics"][0]["topic_id"] == topic_id and ov["weak_topics"][0]["status"] == "weak"
    assert ov["latest_diagnostic"]["id"] == diag_id
    assert ov["latest_diagnostic"]["readiness_percent"] == 42
    assert ov["latest_diagnostic"]["critical_gaps"][0]["skill_code"] == "oge_quadratic_roots"
    assert ov["plan"]["id"] and ov["plan"]["items"][0]["title"] == "Квадратные уравнения"
    assert ov["plan_progress"]["total_items"] == 1
    assert ov["mistakes"] and ov["mistakes"][0]["task_id"] == task_id
    assert ov["mistakes_count"] == 1 and ov["open_mistakes_count"] == 1
    assert ov["statistics"]["summary"]["attempts_count"] == 3
    assert ov["statistics"]["dynamics"] and sum(p["attempts"] for p in ov["statistics"]["dynamics"]) == 3
    assert ov["permissions"]["view_progress"] is True

    # progress (+skills key present)
    res = await client.get(f"{base}/progress?days=14", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    prog = res.json()
    assert prog["summary"]["attempts_count"] == 3
    assert prog["dynamics"] and all("date" in point for point in prog["dynamics"])
    assert prog["weak_topics"][0]["topic_id"] == topic_id
    assert "skills" in prog
    assert prog["student"]["id"] == student["id"]
    assert prog["permissions"]["view_progress"] is True

    # diagnostics list + detail (existing DiagnosticResult service)
    res = await client.get(f"{base}/diagnostics", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    diag_list = res.json()
    assert diag_list["total"] == 1 and diag_list["items"][0]["id"] == diag_id
    assert diag_list["items"][0]["readiness_percent"] == 42
    res = await client.get(f"{base}/diagnostics/{diag_id}", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    diag = res.json()
    assert diag["session_id"] == diag_id
    assert diag["readiness_percent"] == 42 and diag["answered_count"] == 2
    assert diag["summary"].startswith("Диагностика завершена")
    # Чужая сессия для этого ребёнка: диагностика другого ученика → 404.
    other_diag = await _add_diagnostic(
        maker, other_student["id"], task_id, topic_id, created_at=now - timedelta(days=1),
        answers=[{"answer": "2;3", "is_correct": True}],
    )
    res = await client.get(f"{base}/diagnostics/{other_diag}", headers=_headers(parent["token"]))
    assert res.status_code == 404 and res.json()["error"]["code"] == "diagnostic_not_found"

    # plan
    res = await client.get(f"{base}/plan", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    plan = res.json()
    assert plan["items"][0]["title"] == "Квадратные уравнения"
    assert plan["total_items"] == 1

    # history (минимум: tutor-сессия) + detail
    res = await client.get(f"{base}/history", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    hist = res.json()
    assert any(item["activity_type"] == "tutor_session" and item["id"] == tutor_id for item in hist["items"])
    assert hist["history_days"] == 7 and hist["history_limited"] is False
    res = await client.get(f"{base}/history/tutor_session/{tutor_id}", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    assert res.json()["messages"][0]["content"].startswith("Привет!")

    # mistakes via parent
    res = await client.get(f"{base}/mistakes", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    assert res.json()["total"] == 1 and res.json()["items"][0]["error_type"] == "concept"

    # report (FREE → basic)
    res = await client.get(f"{base}/report?days=30", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["extended"] is False and report["plan_code"] == "free"
    assert report["comparison"] is None and report["dynamics"] is None
    assert report["summary"]["attempts_count"] == 3
    assert report["readiness"]["status"] in {"insufficient_data", "ready"}
    assert report["weak_topics"][0]["topic_id"] == topic_id
    assert report["critical_gaps"][0]["skill_code"] == "oge_quadratic_roots"
    assert report["diagnostic_summary"]["id"] == diag_id
    assert len(report["activity_by_day"]) == 30
    assert sum(day["attempts"] for day in report["activity_by_day"]) == 3
    assert report["plan_progress"]["total_items"] == 1
    assert report["recommendations"] and all(isinstance(text, str) for text in report["recommendations"])

    # Чужой/непривязанный родитель: 404 на все разделы (не раскрываем существование).
    stranger_base = f"{API}/family/children/{student['id']}"
    for path in ("overview", "progress", "diagnostics", "plan", "history", "mistakes", "report"):
        res = await client.get(f"{stranger_base}/{path}", headers=_headers(stranger_parent["token"]))
        assert res.status_code == 404, f"{path}: {res.status_code} {res.text}"
        assert res.json()["error"]["code"] == "child_not_found"
    res = await client.get(f"{API}/family/children/00000000-0000-0000-0000-000000000000/overview", headers=_headers(parent["token"]))
    assert res.status_code == 404

    # Student-токен не может читать родительские разделы.
    for path in ("overview", "progress", "diagnostics", "plan", "report"):
        res = await client.get(f"{stranger_base}/{path}", headers=_headers(other_student["token"]))
        assert res.status_code == 403, f"{path}: {res.status_code}"
        assert res.json()["error"]["code"] == "role_forbidden"


@pytest.mark.asyncio
async def test_parent_role_cannot_create_student_data(client):
    parent = await _register(client, "parent")
    payload = {"answer": "2;3", "mode": "learning"}
    res = await client.post(
        f"{API}/tasks/00000000-0000-0000-0000-000000000000/attempts",
        headers=_headers(parent["token"]),
        json=payload,
    )
    assert res.status_code == 403, res.text
    assert res.json()["error"]["code"] == "role_forbidden"
    res = await client.post(
        f"{API}/diagnostics/start", headers=_headers(parent["token"]), json={}
    )
    assert res.status_code == 403, res.text
    assert res.json()["error"]["code"] == "role_forbidden"


# ===========================================================================
# 8. История: объединение, фильтры, поиск, пагинация, history_days
# ===========================================================================
async def _history_world(client, maker):
    """Родитель + ученик + согласованный набор истории (recent + old)."""
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    world = await _seed_task(maker)
    task_id, topic_id = world["task_id"], world["topic_id"]
    world2 = await _seed_task(
        maker, title=world["topic_title"], statement="Найдите вероятность события.", exam_number=2, reuse=world
    )
    now = utcnow()
    t_old, t_3, t_2, t_1 = now - timedelta(days=30), now - timedelta(days=3), now - timedelta(days=2), now - timedelta(days=1)
    ids: dict[str, Any] = {
        **world, "parent": parent, "student": student, "now": now,
        "t_old": t_old, "t_3": t_3, "t_2": t_2, "t_1": t_1,
    }

    # Tutor session recent (with messages + tutor-sourced attempt).
    session_messages = [
        {"role": "assistant", "kind": "welcome", "content": "Привет! Разберём уравнение x^2 - 5x + 6 = 0.", "created_at": t_2},
        {"role": "user", "kind": "text", "content": "Объясните, как разложить на множители", "created_at": t_2 + timedelta(seconds=20)},
        {
            "role": "assistant", "kind": "hint", "content": "Найди два числа, сумма которых 5, а произведение 6.",
            "hint": "Сумма корней равна 5, произведение — 6.", "explanation": None,
            "sources": [{"title": "ФИПИ. Кодификатор", "url": "https://fipi.ru/example", "excerpt": "...", "document_title": "Кодификатор"}],
            "evaluation": None,
            "model": "deepseek-chat", "provider": "deepseek", "prompt_version": "tutor-v1",
            "response_time_ms": 1200,
            "verification": {"is_correct": True, "confidence": 0.97, "method": "programmatic", "verification_method": "programmatic", "verification_level": 2},
            "created_at": t_2 + timedelta(seconds=40),
        },
        {
            "role": "assistant", "kind": "explanation",
            "content": "Корни уравнения — 2 и 3: (x - 2)(x - 3) = x^2 - 5x + 6.",
            "explanation": "Используем теорему Виета: x1 + x2 = 5, x1 * x2 = 6.",
            "status": "solved", "progress": 100,
            "sources": [{"title": "ФИПИ. Кодификатор", "url": "https://fipi.ru/example", "excerpt": "...", "document_title": "Кодификатор"}],
            "evaluation": {"is_correct": True, "error_type": None, "feedback": "Верно", "score": 1.0},
            "model": "deepseek-chat", "provider": "deepseek", "prompt_version": "tutor-v1",
            "response_time_ms": 800,
            "verification": {"is_correct": True, "confidence": 0.98, "method": "reference_answer", "verification_method": "reference_answer", "verification_level": 1},
            "created_at": t_2 + timedelta(seconds=60),
        },
    ]
    s_recent = await _add_tutor(
        maker, student["id"], task_id, created_at=t_2, messages=session_messages,
        attempts=2, hints_used=1, duration_ms=0, verification_status="confirmed",
    )
    s_old = await _add_tutor(
        maker, student["id"], task_id, created_at=t_old,
        messages=[{"role": "assistant", "kind": "text", "content": "Старое обсуждение интегралов", "created_at": t_old}],
    )

    # Attempts: recent correct, recent wrong, old, reverted, tutor-sourced duplicate.
    a_recent_correct = await _add_attempt(
        maker, student["id"], task_id, created_at=t_3, is_correct=True, answer="2;3",
        response_time_ms=55000, verification_method="programmatic", verification_confidence=0.97,
    )
    a_recent_wrong = await _add_attempt(
        maker, student["id"], task_id, created_at=t_2, is_correct=False, score=0.0,
        answer="1;2", error_type="concept", response_time_ms=40000, duration_ms=45000,
        verification_method="reference_answer", verification_confidence=0.95,
    )
    a_old = await _add_attempt(maker, student["id"], task_id, created_at=t_old, is_correct=True, answer="2;3")
    a_reverted = await _add_attempt(
        maker, student["id"], task_id, created_at=t_2, is_correct=True, answer="2;3", reverted_at=t_2,
    )
    a_tutor_dup = await _add_attempt(
        maker, student["id"], task_id, created_at=t_2, is_correct=True, answer="2;3",
        source="tutor", tutor_session_id=s_recent,
    )

    # Diagnostics: recent completed (2 answers) + old completed.
    d_recent = await _add_diagnostic(
        maker, student["id"], task_id, topic_id, created_at=t_1,
        answers=[{"answer": "2;3", "is_correct": True}, {"answer": "1;2", "is_correct": False, "error_type": "concept"}],
        task_ids=[task_id, world2["task_id"]],
        summary="Диагностика завершена: верных ответов 1 из 2.",
    )
    d_old = await _add_diagnostic(
        maker, student["id"], task_id, topic_id, created_at=t_old,
        answers=[{"answer": "2;3", "is_correct": True}],
    )
    ids.update(
        s_recent=s_recent, s_old=s_old, a_recent_correct=a_recent_correct,
        a_recent_wrong=a_recent_wrong, a_old=a_old, a_reverted=a_reverted,
        a_tutor_dup=a_tutor_dup, d_recent=d_recent, d_old=d_old,
    )
    return ids


def _history_ids(payload: dict[str, Any]) -> set[str]:
    return {item["id"] for item in payload["items"]}


@pytest.mark.asyncio
async def test_history_list_aggregation_filters_search_and_pagination(client, maker):
    w = await _history_world(client, maker)
    student = w["student"]
    h = _headers(student["token"])
    recent_ids = {w["a_recent_correct"], w["a_recent_wrong"], w["s_recent"], w["d_recent"]}

    # all: 4 recent; old hidden (history_limited), reverted & tutor-dup excluded.
    res = await client.get(f"{API}/history?limit=50", headers=h)
    assert res.status_code == 200, res.text
    data = res.json()
    assert _history_ids(data) == recent_ids
    assert data["total"] == 4 and data["has_more"] is False
    assert data["history_days"] == 7 and data["history_limited"] is True
    assert data["limit"] == 50 and data["offset"] == 0
    assert w["a_old"] not in _history_ids(data)
    assert w["a_reverted"] not in _history_ids(data)
    assert w["a_tutor_dup"] not in _history_ids(data)
    assert w["s_old"] not in _history_ids(data) and w["d_old"] not in _history_ids(data)
    # created_at desc
    created = [item["created_at"] for item in data["items"]]
    assert created == sorted(created, reverse=True)
    # типы/поля item
    by_id = {item["id"]: item for item in data["items"]}
    wrong = by_id[w["a_recent_wrong"]]
    assert wrong["activity_type"] == "task_attempt" and wrong["result"] == "incorrect"
    assert wrong["is_correct"] is False
    assert wrong["topic_title"] == w["topic_title"] and wrong["subject_code"] == "math"
    assert wrong["task_statement_preview"].startswith("Решите уравнение")
    tutor_item = by_id[w["s_recent"]]
    assert tutor_item["activity_type"] == "tutor_session" and tutor_item["result"] == "solved"
    assert tutor_item["is_correct"] is True and tutor_item["attempts_count"] == 2 and tutor_item["hints_used"] == 1
    assert tutor_item["duration_ms"] and tutor_item["duration_ms"] > 0
    diag_item = by_id[w["d_recent"]]
    assert diag_item["activity_type"] == "diagnostic" and diag_item["result"] == "completed"
    assert diag_item["answered_count"] == 2 and diag_item["correct_count"] == 1
    assert diag_item["readiness_percent"] == 42 and diag_item["summary"]

    # activity_type filters (aliases tutor/tutor_session).
    for query, expected in [
        ("activity_type=tutor", {w["s_recent"]}),
        ("activity_type=tutor_session", {w["s_recent"]}),
        ("activity_type=task_attempt", {w["a_recent_correct"], w["a_recent_wrong"]}),
        ("activity_type=diagnostic", {w["d_recent"]}),
    ]:
        res = await client.get(f"{API}/history?{query}&limit=50", headers=h)
        assert res.status_code == 200, res.text
        assert _history_ids(res.json()) == expected, query

    # subject/topic filters.
    res = await client.get(f"{API}/history?subject_code=math&limit=50", headers=h)
    assert _history_ids(res.json()) == recent_ids
    res = await client.get(f"{API}/history?subject_code=physics&limit=50", headers=h)
    assert res.json()["items"] == [] and res.json()["total"] == 0
    res = await client.get(f"{API}/history?topic_id={w['topic_id']}&limit=50", headers=h)
    assert _history_ids(res.json()) == recent_ids
    res = await client.get(f"{API}/history?topic_id=999999&limit=50", headers=h)
    assert res.json()["items"] == []

    # result filter.
    res = await client.get(f"{API}/history?result=correct&limit=50", headers=h)
    assert _history_ids(res.json()) == {w["a_recent_correct"], w["s_recent"]}
    res = await client.get(f"{API}/history?result=incorrect&limit=50", headers=h)
    assert _history_ids(res.json()) == {w["a_recent_wrong"]}
    res = await client.get(f"{API}/history?result=solved&limit=50", headers=h)
    assert _history_ids(res.json()) == {w["s_recent"]}
    res = await client.get(f"{API}/history?result=completed&limit=50", headers=h)
    assert _history_ids(res.json()) == {w["d_recent"]}
    res = await client.get(f"{API}/history?result=partial&limit=50", headers=h)
    assert res.json()["items"] == []

    # q: сообщение тьютора, ответ, условие задания, тема.
    res = await client.get(f"{API}/history?q=множители&limit=50", headers=h)
    assert _history_ids(res.json()) == {w["s_recent"]}
    res = await client.get(f"{API}/history?q=1%3B2&limit=50", headers=h)
    assert _history_ids(res.json()) == {w["a_recent_wrong"], w["d_recent"]}
    res = await client.get(f"{API}/history?q=уравнение&limit=50", headers=h)
    assert _history_ids(res.json()) == recent_ids
    res = await client.get(f"{API}/history?q=квадратные&limit=50", headers=h)
    assert _history_ids(res.json()) == recent_ids
    res = await client.get(f"{API}/history?q=нет-такого-слова&limit=50", headers=h)
    assert res.json()["items"] == []
    # q по старому сообщению: запись скрыта тарифом → пусто, но history_limited=true
    # (подходящая запись есть, просто она старше лимита тарифа).
    res = await client.get(f"{API}/history?q=интеграл&limit=50", headers=h)
    assert res.json()["items"] == [] and res.json()["history_limited"] is True
    # q + activity_type комбинируются.
    res = await client.get(f"{API}/history?q=множители&activity_type=task_attempt&limit=50", headers=h)
    assert res.json()["items"] == []

    # date_from / date_to (UTC, включительно).
    day_from = (w["t_2"] - timedelta(hours=1)).date()
    day_to = w["t_1"].date()
    res = await client.get(f"{API}/history?date_from={day_from}&date_to={day_to}&limit=50", headers=h)
    # a_recent_correct создан t_3 (3 дня назад) — вне окна; остальные recent внутри.
    assert _history_ids(res.json()) == {w["a_recent_wrong"], w["s_recent"], w["d_recent"]}
    day_only = w["t_1"].date()
    res = await client.get(f"{API}/history?date_from={day_only}&date_to={day_only}&limit=50", headers=h)
    assert _history_ids(res.json()) == {w["d_recent"]}
    # некорректный диапазон → 422.
    res = await client.get(f"{API}/history?date_from={day_to}&date_to={day_from}", headers=h)
    assert res.status_code == 422 and res.json()["error"]["code"] == "validation_error"

    # Пагинация.
    res = await client.get(f"{API}/history?limit=2&offset=0", headers=h)
    p1 = res.json()
    assert p1["total"] == 4 and len(p1["items"]) == 2 and p1["has_more"] is True
    res = await client.get(f"{API}/history?limit=2&offset=2", headers=h)
    p2 = res.json()
    assert len(p2["items"]) == 2 and p2["has_more"] is False
    assert {i["id"] for i in p1["items"]}.isdisjoint({i["id"] for i in p2["items"]})
    res = await client.get(f"{API}/history?limit=2&offset=10", headers=h)
    assert res.json()["items"] == [] and res.json()["total"] == 4

    # Валидация фильтров.
    res = await client.get(f"{API}/history?activity_type=bogus", headers=h)
    assert res.status_code == 422
    res = await client.get(f"{API}/history?result=bogus", headers=h)
    assert res.status_code == 422
    res = await client.get(f"{API}/history", headers={})
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_history_detail_tutor_attempt_diagnostic_and_errors(client, maker):
    w = await _history_world(client, maker)
    student = w["student"]
    h = _headers(student["token"])
    now = w["now"]

    # --- tutor_session detail ---
    res = await client.get(f"{API}/history/tutor_session/{w['s_recent']}", headers=h)
    assert res.status_code == 200, res.text
    d = res.json()
    assert d["activity_type"] == "tutor_session" and d["id"] == w["s_recent"]
    assert d["task_statement"] == w["task_statement"]
    assert d["task"]["id"] == w["task_id"] and d["task"]["topic_title"] == w["topic_title"]
    assert d["topic_id"] == w["topic_id"] and d["subject_code"] == "math"
    assert d["mode"] == "learning" and d["status"] == "solved" and d["result"] == "solved" and d["is_correct"] is True
    # хронология сообщений + все поля
    msgs = d["messages"]
    assert [m["role"] for m in msgs] == ["assistant", "user", "assistant", "assistant"]
    assert [m["kind"] for m in msgs] == ["welcome", "text", "hint", "explanation"]
    assert msgs[0]["content"].startswith("Привет!")
    assert msgs[2]["hint"] and msgs[2]["explanation"] is None
    assert msgs[2]["sources"][0]["url"] == "https://fipi.ru/example"
    assert msgs[2]["model"] == "deepseek-chat" and msgs[2]["provider"] == "deepseek" and msgs[2]["prompt_version"] == "tutor-v1"
    assert msgs[2]["response_time_ms"] == 1200
    assert msgs[2]["verification"]["method"] == "programmatic" and msgs[2]["verification"]["confidence"] == 0.97
    assert msgs[3]["evaluation"]["is_correct"] is True and msgs[3]["evaluation"]["feedback"] == "Верно"
    assert msgs[3]["verification"]["method"] == "reference_answer"
    assert all(m["created_at"] for m in msgs)
    # top-level model/prompt/provider — последние непустые.
    assert d["model"] == "deepseek-chat" and d["prompt_version"] == "tutor-v1" and d["provider"] == "deepseek"
    assert d["verification_status"] == "confirmed"
    assert d["verification"]["method"] == "reference_answer"
    # длительность: duration_ms=0 → fallback по timestamps/response_time.
    assert d["duration_ms"] is not None and d["duration_ms"] > 0
    # эталон/решение/источники/критерии.
    assert d["reference_answer"] == "2;3" and d["correct_answer"] == "2;3"
    assert "x^2 - 5x + 6 = (x - 2)(x - 3)" in d["solution"]
    assert "Виета" in d["concept_explanation"]
    assert len(d["hint_ladder"]) == 2
    assert d["criteria"]["max_score"] == 2
    assert d["sources"] and d["sources"][0]["url"] == "https://fipi.ru/example"
    assert d["task_source"]["kind"] == "exam_tutor_original"
    # попытки сессии (включая tutor-sourced) в хронологии.
    assert d["attempts_count"] == 2 and d["hints_used"] == 1
    assert len(d["attempts"]) == 1 and d["attempts"][0]["id"] == w["a_tutor_dup"]
    assert d["attempts"][0]["is_correct"] is True
    assert d["messages"][0]["created_at"] <= d["messages"][-1]["created_at"]

    # --- task_attempt detail ---
    res = await client.get(f"{API}/history/task_attempt/{w['a_recent_wrong']}", headers=h)
    assert res.status_code == 200, res.text
    a = res.json()
    assert a["activity_type"] == "task_attempt" and a["id"] == w["a_recent_wrong"]
    assert a["task_statement"] == w["task_statement"] and a["task"]["slug"]
    assert a["answer"] == "1;2" and a["is_correct"] is False and a["result"] == "incorrect"
    assert a["score"] == 0.0 and a["error_type"] == "concept" and a["feedback"] == "Проверено"
    assert a["correct_answer"] == "2;3" and a["reference_answer"] == "2;3"
    assert "x^2 - 5x + 6" in a["solution"] and a["concept_explanation"]
    assert a["criteria"]["max_score"] == 2 and len(a["hint_ladder"]) == 2
    assert a["verification_method"] == "reference_answer"
    assert a["verification_confidence"] == 0.95
    assert a["verification"]["method"] == "reference_answer" and a["verification"]["confidence"] == 0.95
    assert a["verification_result"] is None
    assert a["error_type"] == "concept"
    assert a["response_time_ms"] == 40000 and a["duration_ms"] == 45000
    assert a["sources"] and a["sources"][0]["kind"] == "exam_tutor_original"
    assert a["reverted_at"] is None

    # reverted/tutor-sourced detail доступны по id (история хранит их), но не в списке.
    res = await client.get(f"{API}/history/task_attempt/{w['a_reverted']}", headers=h)
    assert res.status_code == 200 and res.json()["reverted_at"] is not None
    res = await client.get(f"{API}/history/task_attempt/{w['a_tutor_dup']}", headers=h)
    assert res.status_code == 200 and res.json()["source"] == "tutor"

    # --- diagnostic detail ---
    res = await client.get(f"{API}/history/diagnostic/{w['d_recent']}", headers=h)
    assert res.status_code == 200, res.text
    g = res.json()
    assert g["activity_type"] == "diagnostic" and g["id"] == w["d_recent"]
    assert g["subject_code"] == "math" and g["exam_type"] == "oge"
    assert g["status"] == "completed" and g["result"] == "completed"
    assert g["summary"].startswith("Диагностика завершена")
    assert g["readiness_percent"] == 42 and g["readiness_level"] == "medium"
    assert g["answered_count"] == 2 and g["correct_count"] == 1
    assert g["total_questions"] == 10 and g["time_limit_seconds"] == 900
    assert g["stop_reason"] == "max_questions" and g["confidence"] == "medium"
    assert g["confidence_score"] == 0.82
    assert g["completed_at"] is not None and g["started_at"] is not None
    assert g["duration_ms"] is not None and g["duration_ms"] > 0
    assert g["diagnostic_result"]["readiness_percent"] == 42
    assert g["critical_gaps"][0]["skill_code"] == "oge_quadratic_roots"
    ans = g["answers"]
    assert len(ans) == 2
    assert ans[0]["position"] == 0 and ans[0]["task_statement"] == w["task_statement"]
    assert ans[0]["topic_id"] == w["topic_id"] and ans[0]["topic_title"] == w["topic_title"]
    assert ans[0]["user_answer"] == "2;3" and ans[0]["answer"] == "2;3"
    assert ans[0]["correct_answer"] == "2;3" and ans[0]["is_correct"] is True
    assert ans[1]["user_answer"] == "1;2" and ans[1]["is_correct"] is False and ans[1]["error_type"] == "concept"
    assert ans[1]["correct_answer"] == "2;3" and ans[1]["created_at"] and ans[0]["response_time_ms"] == 30000
    assert ans[0]["solution"]

    # --- старые записи: 402 history_expired (friendly) ---
    for kind, old_id in [
        ("tutor_session", w["s_old"]),
        ("task_attempt", w["a_old"]),
        ("diagnostic", w["d_old"]),
    ]:
        res = await client.get(f"{API}/history/{kind}/{old_id}", headers=h)
        assert res.status_code == 402, f"{kind}: {res.status_code} {res.text}"
        err = res.json()["error"]
        assert err["code"] == "history_expired"
        assert "7" in err["message"] and "подписк" in err["message"].lower()
        assert isinstance(err["details"], dict)
        assert err["details"]["history_days"] == 7 and err["details"]["upgrade_required"] is True

    # --- чужая запись → 404 (не раскрываем существование) ---
    other = await _register(client, "student")
    other_attempt = await _add_attempt(maker, other["id"], w["task_id"], created_at=now - timedelta(hours=1))
    res = await client.get(f"{API}/history/task_attempt/{other_attempt}", headers=h)
    assert res.status_code == 404 and res.json()["error"]["code"] == "history_item_not_found"
    res = await client.get(f"{API}/history/tutor_session/{w['s_recent']}", headers=_headers(other["token"]))
    assert res.status_code == 404
    res = await client.get(f"{API}/history/diagnostic/{w['d_recent']}", headers=_headers(other["token"]))
    assert res.status_code == 404
    res = await client.get(f"{API}/history/task_attempt/{uuid.uuid4()}", headers=h)
    assert res.status_code == 404
    # Неверный тип активности → 422.
    res = await client.get(f"{API}/history/bogus/{w['a_old']}", headers=h)
    assert res.status_code == 422


# ===========================================================================
# 9. Родительская история + FAMILY-план (history_days=365) + скрытие истории
# ===========================================================================
@pytest.mark.asyncio
async def test_parent_history_permissions_and_family_history_days(client, maker):
    w = await _history_world(client, maker)
    parent, student = w["parent"], w["student"]
    h_parent = _headers(parent["token"])
    h_student = _headers(student["token"])
    base = f"{API}/family/children/{student['id']}"

    await _link_and_accept(client, parent, student, share_history=True)

    # FREE: родитель видит только recent (как ребёнок), history_limited=true.
    res = await client.get(f"{base}/history?limit=50", headers=h_parent)
    assert res.status_code == 200, res.text
    free = res.json()
    assert free["history_days"] == 7 and free["history_limited"] is True
    assert free["total"] == 4
    assert w["s_old"] not in _history_ids(free)
    # parent detail recent OK, old → 402.
    res = await client.get(f"{base}/history/task_attempt/{w['a_recent_wrong']}", headers=h_parent)
    assert res.status_code == 200 and res.json()["id"] == w["a_recent_wrong"]
    res = await client.get(f"{base}/history/tutor_session/{w['s_old']}", headers=h_parent)
    assert res.status_code == 402 and res.json()["error"]["code"] == "history_expired"
    # student сам видит то же; чужая запись в parent-маршруте → 404.
    res = await client.get(f"{base}/history/tutor_session/{w['s_recent']}", headers=h_student)
    assert res.status_code == 403 and res.json()["error"]["code"] == "role_forbidden"
    other = await _register(client, "student")
    other_attempt = await _add_attempt(maker, other["id"], w["task_id"], created_at=w["now"] - timedelta(hours=1))
    res = await client.get(f"{base}/history/task_attempt/{other_attempt}", headers=h_parent)
    assert res.status_code == 404 and res.json()["error"]["code"] == "history_item_not_found"

    # FAMILY-план родителя → effective plan ребёнка family → history_days=365.
    await _seed_family_plan(maker, parent["id"])
    res = await client.get(f"{base}/history?limit=50", headers=h_parent)
    assert res.status_code == 200, res.text
    fam = res.json()
    assert fam["history_days"] == 365 and fam["history_limited"] is False
    assert fam["total"] == 7
    assert w["s_old"] in _history_ids(fam) and w["a_old"] in _history_ids(fam) and w["d_old"] in _history_ids(fam)
    # Ребёнок тоже получает преимущество семейного плана.
    res = await client.get(f"{API}/history?limit=50", headers=h_student)
    assert res.status_code == 200
    own = res.json()
    assert own["history_days"] == 365 and own["total"] == 7
    res = await client.get(f"{base}/history/tutor_session/{w['s_old']}", headers=h_parent)
    assert res.status_code == 200 and res.json()["id"] == w["s_old"]
    res = await client.get(f"{API}/history/tutor_session/{w['s_old']}", headers=h_student)
    assert res.status_code == 200 and res.json()["id"] == w["s_old"]

    # Ученик закрывает историю → родитель 403 permission_denied на list/detail.
    links = (await client.get(f"{API}/family/links", headers=h_student)).json()["links"]
    link_id = next(item["id"] for item in links if item["status"] == "active")
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=h_student,
        json={"view_tutor_history": False},
    )
    assert res.status_code == 200 and res.json()["share_history"] is False
    res = await client.get(f"{base}/history?limit=50", headers=h_parent)
    assert res.status_code == 403 and res.json()["error"]["code"] == "permission_denied"
    res = await client.get(f"{base}/history/task_attempt/{w['a_recent_wrong']}", headers=h_parent)
    assert res.status_code == 403 and res.json()["error"]["code"] == "permission_denied"
    # Собственная история ученика не задета.
    res = await client.get(f"{API}/history?limit=50", headers=h_student)
    assert res.status_code == 200 and res.json()["total"] == 7
    # Другие разделы родителя не задеты.
    res = await client.get(f"{base}/overview", headers=h_parent)
    assert res.status_code == 200


# ===========================================================================
# 10. Ошибки: список, фильтры, resolve, родитель
# ===========================================================================
@pytest.mark.asyncio
async def test_mistakes_list_resolve_and_parent_access(client, maker):
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    other = await _register(client, "student")
    world1 = await _seed_task(maker, title="Квадратные уравнения", statement="Решите уравнение x^2 - 5x + 6 = 0.")
    world2 = await _seed_task(maker, title="Вероятность", statement="Найдите вероятность события.", exam_number=2)
    now = utcnow()

    # Попытки для attempts_count: 3 активных (2 wrong + 1 correct) + 1 reverted.
    await _add_attempt(maker, student["id"], world1["task_id"], created_at=now - timedelta(days=2), is_correct=False, score=0.0, answer="1;2", error_type="concept")
    await _add_attempt(maker, student["id"], world1["task_id"], created_at=now - timedelta(days=1), is_correct=False, score=0.0, answer="1;2", error_type="concept")
    await _add_attempt(maker, student["id"], world1["task_id"], created_at=now - timedelta(hours=5), is_correct=True, answer="2;3")
    await _add_attempt(maker, student["id"], world1["task_id"], created_at=now - timedelta(hours=3), is_correct=True, answer="2;3", reverted_at=now - timedelta(hours=3))

    m_open = await _add_mistake(maker, student["id"], world1["task_id"], world1["topic_id"], error_type="concept", wrong_count=2, last_wrong_at=now - timedelta(days=1))
    m_resolved = await _add_mistake(
        maker, student["id"], world2["task_id"], world2["topic_id"], error_type="calculation", wrong_count=1,
        last_wrong_at=now - timedelta(days=5), resolved_at=now - timedelta(days=4),
    )
    h = _headers(student["token"])

    res = await client.get(f"{API}/mistakes", headers=h)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["total"] == 2 and data["open_count"] == 1 and data["resolved_count"] == 1
    assert [item["id"] for item in data["items"]] == [m_open, m_resolved]  # open first
    item = data["items"][0]
    assert item["task_id"] == world1["task_id"] and item["topic_id"] == world1["topic_id"]
    assert item["topic_title"] == "Квадратные уравнения"
    assert item["subject_code"] == "math"
    assert "Решите уравнение" in item["statement_preview"] and item["task_statement_preview"] == item["statement_preview"]
    assert item["error_type"] == "concept" and item["wrong_count"] == 2
    assert item["attempts_count"] == 3  # без reverted
    assert item["status"] == "open" and item["resolved_at"] is None
    assert item["last_attempt_at"] is not None
    last_attempt_dt = datetime.fromisoformat(item["last_attempt_at"])
    last_wrong_dt = datetime.fromisoformat(item["last_wrong_at"])
    assert last_attempt_dt >= last_wrong_dt
    rec = item["recommended_action"].lower()
    assert rec and ("теорию" in rec or "решение" in rec)
    resolved_item = data["items"][1]
    assert resolved_item["status"] == "resolved" and resolved_item["resolved_at"] is not None
    assert resolved_item["attempts_count"] == 1  # fallback на wrong_count (попыток нет)

    # status / subject / topic / q filters.
    res = await client.get(f"{API}/mistakes?status=open", headers=h)
    assert [i["id"] for i in res.json()["items"]] == [m_open]
    res = await client.get(f"{API}/mistakes?status=resolved", headers=h)
    assert [i["id"] for i in res.json()["items"]] == [m_resolved]
    res = await client.get(f"{API}/mistakes?status=all&topic_id={world2['topic_id']}", headers=h)
    assert [i["id"] for i in res.json()["items"]] == [m_resolved]
    res = await client.get(f"{API}/mistakes?q=вероятность", headers=h)
    assert [i["id"] for i in res.json()["items"]] == [m_resolved]
    res = await client.get(f"{API}/mistakes?status=bogus", headers=h)
    assert res.status_code == 422
    # limit/offset.
    res = await client.get(f"{API}/mistakes?limit=1&offset=0", headers=h)
    assert len(res.json()["items"]) == 1 and res.json()["has_more"] is True and res.json()["total"] == 2
    res = await client.get(f"{API}/mistakes?limit=1&offset=1", headers=h)
    assert [i["id"] for i in res.json()["items"]] == [m_resolved] and res.json()["has_more"] is False

    # resolve: своя ошибка; идемпотентно; чужая → 404.
    res = await client.post(f"{API}/mistakes/{m_open}/resolve", headers=h)
    assert res.status_code == 200, res.text
    resolved = res.json()
    assert resolved["id"] == m_open and resolved["status"] == "resolved" and resolved["resolved_at"] is not None
    first_resolved_at = resolved["resolved_at"]
    res = await client.post(f"{API}/mistakes/{m_open}/resolve", headers=h)
    assert res.status_code == 200 and res.json()["resolved_at"] == first_resolved_at
    res = await client.post(f"{API}/mistakes/{m_open}/resolve", headers=_headers(other["token"]))
    assert res.status_code == 404 and res.json()["error"]["code"] == "mistake_not_found"
    res = await client.post(f"{API}/mistakes/{uuid.uuid4()}/resolve", headers=h)
    assert res.status_code == 404
    res = await client.get(f"{API}/mistakes?status=open", headers=h)
    assert res.json()["items"] == []
    res = await client.get(f"{API}/mistakes", headers=h)
    assert res.json()["open_count"] == 0 and res.json()["resolved_count"] == 2

    # Родитель: view_progress → список; выключил → 403.
    await _link_and_accept(client, parent, student)
    base = f"{API}/family/children/{student['id']}"
    res = await client.get(f"{base}/mistakes", headers=_headers(parent["token"]))
    assert res.status_code == 200, res.text
    pm = res.json()
    assert pm["total"] == 2 and {i["id"] for i in pm["items"]} == {m_open, m_resolved}
    links = (await client.get(f"{API}/family/links", headers=h)).json()["links"]
    link_id = next(i["id"] for i in links if i["status"] == "active")
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions", headers=h, json={"view_progress": False}
    )
    assert res.status_code == 200
    res = await client.get(f"{base}/mistakes", headers=_headers(parent["token"]))
    assert res.status_code == 403 and res.json()["error"]["code"] == "permission_denied"
    # Чужой родитель → 404.
    stranger = await _register(client, "parent")
    res = await client.get(f"{base}/mistakes", headers=_headers(stranger["token"]))
    assert res.status_code == 404 and res.json()["error"]["code"] == "child_not_found"


# ===========================================================================
# 11. Уведомления: API + helper'ы
# ===========================================================================
@pytest.mark.asyncio
async def test_notifications_api_list_read_all_and_helpers(client, maker):
    student = await _register(client, "student")
    other = await _register(client, "student")
    student_id = uuid.UUID(student["id"])
    h = _headers(student["token"])

    # create_notification: 3 штуки с разным временем (для детерминированного порядка).
    async with maker() as s:
        base = utcnow() - timedelta(hours=3)
        n1 = await create_notification(s, student_id, "ticket_reply", "Ответ поддержки", "Мы ответили на обращение", {"ticket_id": "t1"})
        n2 = await create_notification(s, student_id, "diagnostic_completed", "Диагностика завершена", "Посмотрите результат", {"session_id": "d1"})
        n3 = await create_notification(s, student["id"], notification_type="tutor_solved", title="Задача решена", body="Сессия тьютора завершена", data={"session_id": "s1"})
        assert n1 is not None and n2 is not None and n3 is not None
        n1.created_at = base
        n2.created_at = base + timedelta(hours=1)
        n3.created_at = base + timedelta(hours=2)
        await s.commit()
        ids = [str(n1.id), str(n2.id), str(n3.id)]

    res = await client.get(f"{API}/notifications", headers=h)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["unread_count"] == 3 and len(data["items"]) == 3
    assert [item["id"] for item in data["items"]] == list(reversed(ids))
    first = data["items"][0]
    assert first["type"] == "tutor_solved" and first["title"] == "Задача решена"
    assert first["data"] == {"session_id": "s1"} and first["read_at"] is None and first["created_at"]
    assert set(first.keys()) >= {"id", "type", "title", "body", "data", "created_at", "read_at"}

    # limit не влияет на unread_count.
    res = await client.get(f"{API}/notifications?limit=1", headers=h)
    assert len(res.json()["items"]) == 1 and res.json()["unread_count"] == 3

    # Чужой не может прочитать/отметить уведомление.
    res = await client.post(f"{API}/notifications/{ids[2]}/read", headers=_headers(other["token"]))
    assert res.status_code == 404 and res.json()["error"]["code"] == "notification_not_found"
    res = await client.post(f"{API}/notifications/{uuid.uuid4()}/read", headers=h)
    assert res.status_code == 404

    # Прочитать одно.
    res = await client.post(f"{API}/notifications/{ids[2]}/read", headers=h)
    assert res.status_code == 200, res.text
    read = res.json()
    assert read["id"] == ids[2] and read["read_at"] is not None
    assert read["type"] == "tutor_solved"
    res = await client.get(f"{API}/notifications", headers=h)
    assert res.json()["unread_count"] == 2
    res = await client.get(f"{API}/notifications?unread_only=true", headers=h)
    assert [i["id"] for i in res.json()["items"]] == [ids[1], ids[0]] and res.json()["unread_count"] == 2
    # Повторное прочтение идемпотентно.
    res = await client.post(f"{API}/notifications/{ids[2]}/read", headers=h)
    assert res.status_code == 200 and res.json()["read_at"] == read["read_at"]

    # read-all.
    res = await client.post(f"{API}/notifications/read-all", headers=h)
    assert res.status_code == 200, res.text
    assert res.json() == {"updated": 2, "unread_count": 0}
    res = await client.post(f"{API}/notifications/read-all", headers=h)
    assert res.json()["updated"] == 0
    res = await client.get(f"{API}/notifications", headers=h)
    assert res.json()["unread_count"] == 0
    assert all(item["read_at"] is not None for item in res.json()["items"])

    # helper: неизвестный пользователь → None; неверный тип → ValueError; пустой title → ValueError.
    async with maker() as s:
        assert await create_notification(s, uuid.uuid4(), "ticket_reply", "X", "Y") is None
        with pytest.raises(ValueError):
            await create_notification(s, student_id, "bogus_type", "X", "Y")
        with pytest.raises(ValueError):
            await create_notification(s, student_id, "ticket_reply", "", "Y")
        await s.rollback()

    # notify_parents_of_child: только active + receive_notifications.
    parent = await _register(client, "parent")
    student2 = await _register(client, "student")
    await _link_and_accept(client, parent, student2)
    parent_id = uuid.UUID(parent["id"])
    child_id = uuid.UUID(student2["id"])

    # Сбросить непрочитанные родителя (family_link accepted) для чистоты счётчика.
    await client.post(f"{API}/notifications/read-all", headers=_headers(parent["token"]))
    async with maker() as s:
        created = await notify_parents_of_child(
            s, child_id, "tutor_solved", "Ребёнок решил задачу", "Сессия тьютора завершена", {"session_id": "abc"}
        )
        await s.commit()
        assert len(created) == 1
        assert created[0].user_id == parent_id
        assert created[0].type == "tutor_solved"
        assert created[0].data["child_id"] == str(child_id) and created[0].data["link_id"]
        assert created[0].data["session_id"] == "abc"

    res = await client.get(f"{API}/notifications?unread_only=true", headers=_headers(parent["token"]))
    assert res.json()["unread_count"] == 1 and res.json()["items"][0]["title"] == "Ребёнок решил задачу"
    # Счётчик unread по ребёнку в /family/children.
    res = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert res.json()["items"][0]["unread_notifications"] == 1
    # Ученик не получил родительское уведомление.
    res = await client.get(f"{API}/notifications", headers=_headers(student2["token"]))
    assert all(item["type"] != "tutor_solved" for item in res.json()["items"])

    # receive_notifications=false → родитель не уведомляется.
    links = (await client.get(f"{API}/family/links", headers=_headers(student2["token"]))).json()["links"]
    link_id = next(i["id"] for i in links if i["status"] == "active")
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(student2["token"]),
        json={"receive_notifications": False},
    )
    assert res.status_code == 200 and res.json()["permissions"]["receive_notifications"] is False
    async with maker() as s:
        created = await notify_parents_of_child(s, child_id, "diagnostic_completed", "Диагностика", "Готово")
        await s.commit()
        assert created == []
    res = await client.get(f"{API}/notifications?unread_only=true", headers=_headers(parent["token"]))
    assert res.json()["unread_count"] == 1  # не изменилось

    # receive_notifications=true, но связь отозвана → не уведомляется.
    res = await client.patch(
        f"{API}/family/links/{link_id}/permissions",
        headers=_headers(student2["token"]),
        json={"receive_notifications": True},
    )
    assert res.status_code == 200
    res = await client.delete(f"{API}/family/links/{link_id}", headers=_headers(student2["token"]))
    assert res.status_code == 204
    async with maker() as s:
        created = await notify_parents_of_child(s, child_id, "diagnostic_completed", "Диагностика", "Готово")
        await s.commit()
        assert created == []


# ===========================================================================
# 12. Отчёт: basic (FREE) и extended (FAMILY → family_reports)
# ===========================================================================
@pytest.mark.asyncio
async def test_report_basic_and_family_extended(client, maker):
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    world = await _seed_task(maker)
    task_id, topic_id = world["task_id"], world["topic_id"]
    world2 = await _seed_task(
        maker, title=world["topic_title"], statement="Найдите вероятность события.", exam_number=2, reuse=world
    )
    now = utcnow()

    await _add_profile(maker, student["id"], diagnostic_completed=True)
    # 2 попытки в текущем 30-дневном окне, 1 — в предыдущем (40 дней назад), 1 — ancient (100 дней).
    await _add_attempt(maker, student["id"], task_id, created_at=now - timedelta(days=1), is_correct=True, answer="2;3", response_time_ms=120000)
    await _add_attempt(maker, student["id"], task_id, created_at=now - timedelta(days=2), is_correct=False, score=0.0, answer="1;2", error_type="concept", response_time_ms=60000)
    await _add_attempt(maker, student["id"], task_id, created_at=now - timedelta(days=40), is_correct=True, answer="2;3", response_time_ms=30000)
    await _add_attempt(maker, student["id"], task_id, created_at=now - timedelta(days=100), is_correct=False, score=0.0, answer="0", error_type="calculation", response_time_ms=10000)
    await _add_knowledge(maker, student["id"], topic_id, attempts=4, correct=2, mastery=0.22, confidence=0.6, status="weak")
    diag_id = await _add_diagnostic(
        maker, student["id"], task_id, topic_id, created_at=now - timedelta(days=2),
        answers=[{"answer": "2;3", "is_correct": True}, {"answer": "1;2", "is_correct": False, "error_type": "concept"}],
        task_ids=[task_id, world2["task_id"]],
    )
    tutor_id = await _add_tutor(
        maker, student["id"], task_id, created_at=now - timedelta(days=1), status="solved",
        messages=[{"role": "assistant", "kind": "text", "content": "Готово", "created_at": now - timedelta(days=1)}],
    )
    await _add_plan(maker, student["id"], topic_id)

    await _link_and_accept(client, parent, student)
    base = f"{API}/family/children/{student['id']}/report"
    h_parent = _headers(parent["token"])

    # --- FREE: basic ---
    res = await client.get(f"{base}?days=30", headers=h_parent)
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["extended"] is False and report["plan_code"] == "free"
    assert report["comparison"] is None and report["dynamics"] is None and report["skills"] is None
    assert report["days"] == 30
    assert report["student"]["id"] == student["id"] and report["link_id"]
    assert report["summary"]["attempts_count"] == 4  # весь прогресс (all-time)
    assert report["summary"]["correct_attempts"] == 2
    assert report["readiness"]["status"] in {"insufficient_data", "ready"}
    assert report["weak_topics"] and report["weak_topics"][0]["topic_id"] == topic_id
    assert report["critical_gaps"] and report["critical_gaps"][0]["skill_code"] == "oge_quadratic_roots"
    assert report["diagnostic_summary"]["id"] == diag_id and report["diagnostic_summary"]["readiness_percent"] == 42
    assert report["plan_progress"]["total_items"] == 1
    days = report["activity_by_day"]
    assert len(days) == 30
    assert sum(d["attempts"] for d in days) == 2  # только текущее окно
    assert sum(d["correct"] for d in days) == 1
    assert sum(d["tutor_sessions"] for d in days) == 1
    assert sum(d["diagnostic_answers"] for d in days) == 2
    assert sum(d["study_minutes"] for d in days) == 3  # 120000 + 60000 ms
    assert any(d["tutor_sessions"] == 1 for d in days) and any(d["total_events"] == 2 for d in days)
    assert report["period_end"] == utcnow().astimezone(timezone.utc).date().isoformat()
    assert report["recommendations"]
    assert any("Квадратные уравнения" in text for text in report["recommendations"])
    assert any("Разберите метод разложения" in text for text in report["recommendations"])

    # days=7 → окно 7 дней, только 2 попытки (40- и 100-дневные вне).
    res = await client.get(f"{base}?days=7", headers=h_parent)
    assert res.status_code == 200
    r7 = res.json()
    assert r7["days"] == 7 and len(r7["activity_by_day"]) == 7
    assert sum(d["attempts"] for d in r7["activity_by_day"]) == 2
    # Некорректные days / доступ.
    res = await client.get(f"{base}?days=0", headers=h_parent)
    assert res.status_code == 422
    res = await client.get(f"{base}?days=30", headers=_headers(student["token"]))
    assert res.status_code == 403 and res.json()["error"]["code"] == "role_forbidden"

    # --- FAMILY: extended ---
    await _seed_family_plan(maker, parent["id"])
    res = await client.get(f"{base}?days=30", headers=h_parent)
    assert res.status_code == 200, res.text
    ext = res.json()
    assert ext["extended"] is True and ext["plan_code"] == "family"
    cmp = ext["comparison"]
    assert cmp is not None
    assert cmp["current"]["attempts"] == 2 and cmp["current"]["correct"] == 1
    assert cmp["current"]["tutor_sessions"] == 1 and cmp["current"]["diagnostics"] == 1
    assert cmp["previous"]["attempts"] == 1 and cmp["previous"]["correct"] == 1  # 40 дней назад
    assert cmp["deltas"]["attempts"] == 1.0
    assert cmp["deltas"]["correct"] == 0.0
    assert cmp["deltas"]["tutor_sessions"] == 1.0
    assert cmp["deltas"]["diagnostics"] == 1.0
    assert ext["dynamics"] is not None and len(ext["dynamics"]) >= 2
    assert sum(p["attempts"] for p in ext["dynamics"]) == 2
    # базовые поля не изменились
    assert ext["summary"]["attempts_count"] == 4
    assert len(ext["activity_by_day"]) == 30
    assert ext["diagnostic_summary"]["id"] == diag_id
    # skills: SkillMastery не наполнялся → null (не выдумываем).
    assert ext["skills"] is None

    # Чужой родитель → 404; student → 403.
    stranger = await _register(client, "parent")
    res = await client.get(f"{base}?days=30", headers=_headers(stranger["token"]))
    assert res.status_code == 404 and res.json()["error"]["code"] == "child_not_found"
    res = await client.get(f"{base}?days=30", headers=_headers(student["token"]))
    assert res.status_code == 403


# ===========================================================================
# 13. Мелочи: healthcheck моделей/схем для родителя без детей
# ===========================================================================
@pytest.mark.asyncio
async def test_empty_states_for_parent_and_student(client):
    parent = await _register(client, "parent")
    student = await _register(client, "student")

    res = await client.get(f"{API}/family/children", headers=_headers(parent["token"]))
    assert res.status_code == 200
    assert res.json()["items"] == [] and res.json()["children"] == [] and res.json()["pending_requests"] == []
    assert res.json()["unread_notifications_total"] == 0

    res = await client.get(f"{API}/family/links", headers=_headers(parent["token"]))
    assert res.status_code == 200 and res.json()["links"] == [] and res.json()["pending_requests"] == []

    res = await client.get(f"{API}/family/link-requests", headers=_headers(student["token"]))
    assert res.status_code == 200 and res.json()["items"] == [] and res.json()["total"] == 0

    res = await client.get(f"{API}/history", headers=_headers(student["token"]))
    assert res.status_code == 200
    assert res.json()["items"] == [] and res.json()["total"] == 0 and res.json()["history_limited"] is False

    res = await client.get(f"{API}/mistakes", headers=_headers(student["token"]))
    assert res.status_code == 200 and res.json()["items"] == [] and res.json()["total"] == 0

    res = await client.get(f"{API}/notifications", headers=_headers(parent["token"]))
    assert res.status_code == 200 and res.json() == {"items": [], "unread_count": 0}

    # Неавторизованный доступ.
    for path in (f"{API}/family/links", f"{API}/history", f"{API}/mistakes", f"{API}/notifications"):
        res = await client.get(path)
        assert res.status_code == 401


@pytest.mark.asyncio
async def test_child_without_data_report_plan_and_overview(client):
    """Ребёнок без профиля/попыток/диагностики: отчёт не выдумывает данные."""
    parent = await _register(client, "parent")
    student = await _register(client, "student")
    await _link_and_accept(client, parent, student)
    base = f"{API}/family/children/{student['id']}"
    h = _headers(parent["token"])

    # Плана ещё нет → 404 plan_not_found (как у GET /study-plan).
    res = await client.get(f"{base}/plan", headers=h)
    assert res.status_code == 404 and res.json()["error"]["code"] == "plan_not_found"
    # Диагностик нет → пустой список.
    res = await client.get(f"{base}/diagnostics", headers=h)
    assert res.status_code == 200 and res.json()["items"] == [] and res.json()["total"] == 0
    # История/ошибки пусты.
    res = await client.get(f"{base}/history", headers=h)
    assert res.status_code == 200 and res.json()["total"] == 0
    res = await client.get(f"{base}/mistakes", headers=h)
    assert res.status_code == 200 and res.json()["items"] == []

    res = await client.get(f"{base}/overview", headers=h)
    assert res.status_code == 200, res.text
    ov = res.json()
    assert ov["profile"] is None and ov["goal"] is None
    assert ov["summary"]["attempts_count"] == 0
    assert ov["latest_diagnostic"] is None and ov["plan"] is None
    assert ov["mistakes"] == [] and ov["mistakes_count"] == 0
    assert ov["readiness"]["status"] == "insufficient_data"
    assert ov["readiness"]["percent"] is None
    assert ov["progress"] is not None

    res = await client.get(f"{base}/report?days=30", headers=h)
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["extended"] is False
    assert report["summary"]["attempts_count"] == 0
    assert report["readiness"]["status"] == "insufficient_data"
    assert report["readiness"]["percent"] is None
    assert report["diagnostic_summary"] is None
    assert report["critical_gaps"] == [] and report["weak_topics"] == []
    assert len(report["activity_by_day"]) == 30
    assert all(day["total_events"] == 0 for day in report["activity_by_day"])
    assert report["plan_progress"]["total_items"] == 0
    assert report["comparison"] is None and report["dynamics"] is None
    # Рекомендации только из фактов: пройти диагностику/начать с задания.
    assert report["recommendations"]
    joined = " ".join(report["recommendations"]).lower()
    assert "диагностик" in joined
