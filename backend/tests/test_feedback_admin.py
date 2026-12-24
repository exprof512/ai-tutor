"""Интеграционные тесты поддержки, отзывов, AI-жалоб и админ-API.

Самодостаточные SQLite-фикстуры (без внешнего conftest): приложение
собирается через ``create_app``, ``get_db`` подменяется на тестовую фабрику,
роутеры подключаются только если lead ещё не подключил их в ``router.py``.
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.admin_web_router import router as admin_web_router
from app.api.v1 import admin as admin_api
from app.api.v1 import ai_reports as ai_reports_api
from app.api.v1 import feedback as feedback_api
from app.api.v1 import reviews as reviews_api
from app.api.v1 import support as support_api
from app.api.v1.admin import ADMIN_TOKEN_TTL_SECONDS, create_admin_token, decode_admin_token
from app.api.v1.deps import get_db
from app.core.config import Settings
from app.core.security import create_access_token, hash_password, utcnow, verify_password
from app.db.base import Base
from app.main import create_app
from app.models import (
    AdminAuditLog,
    AdminUser,
    AiErrorReport,
    AiQualityEvent,
    AppReview,
    Feedback,
    Notification,
    ParentStudentLink,
    ParentalPermission,
    Payment,
    SkillDependency,
    SkillNode,
    Subscription,
    SubscriptionPlan,
    SupportAttachment,
    SupportMessage,
    SupportTicket,
    Task,
    TaskAnswer,
    TaskAttempt,
    TaskSkillLink,
    TaskSource,
    Topic,
    TutorMessage,
    TutorSession,
    User,
    VerificationResult,
    VerificationRule,
)

pytestmark = pytest.mark.asyncio

PASSWORD = "AdminPassword123!"
TICKET_NUMBER_RE = re.compile(r"^ET-\d{4}-\d{6}$")


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------
class Ctx:
    def __init__(self, **kwargs: Any) -> None:
        self.__dict__.update(kwargs)


@pytest_asyncio.fixture()
async def ctx(monkeypatch):
    # Не используем pytest tmp_path: в песочнице DSH каталоги, созданные
    # mkdtemp/mkdir(mode=0o700) (как делает pytest basetemp), недоступны.
    # Создаём каталог сами с обычными правами внутри tests/_artifacts.
    run_root = Path(__file__).resolve().parent / "_artifacts" / f"fa_{uuid.uuid4().hex[:12]}"
    run_root.mkdir(parents=True, exist_ok=True)
    upload_dir = run_root / "uploads"
    upload_dir.mkdir(exist_ok=True)
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))
    # Никаких ADMIN_* из окружения, чтобы тесты seed_admin были детерминированы.
    for key in ("ADMIN_EMAIL", "ADMIN_PASSWORD", "ADMIN_NAME"):
        monkeypatch.delenv(key, raising=False)

    db_path = run_root / "test_feedback_admin.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_fk(dbapi_connection, _record):  # pragma: no cover - выполняется в драйвере
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    settings = Settings(
        app_env="test",
        rate_limit_enabled=False,
        max_body_bytes=9 * 1024 * 1024,
        log_level="WARNING",
    )
    # Rate limiter-middleware читает get_settings() в своём модуле; отключаем его
    # только для тестов, не трогая глобальный кэш настроек.
    monkeypatch.setattr("app.core.rate_limit.get_settings", lambda: settings)

    app = create_app(settings)

    async def _override_get_db():
        async with factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_get_db

    # Подключаем свои роутеры, если lead ещё не сделал это в router.py.
    existing_paths = {getattr(route, "path", "") for route in app.routes}
    for router in (
        feedback_api.router,
        reviews_api.router,
        support_api.router,
        ai_reports_api.router,
        admin_api.router,
    ):
        sample = "/api/v1" + router.prefix
        if not any(p == sample or p.startswith(sample + "/") for p in existing_paths):
            app.include_router(router, prefix="/api/v1")
    if "/admin/" not in existing_paths:
        app.include_router(admin_web_router)

    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    context = Ctx(
        app=app,
        client=client,
        factory=factory,
        engine=engine,
        upload_dir=upload_dir,
        settings=settings,
    )
    try:
        yield context
    finally:
        await client.aclose()
        await engine.dispose()
        shutil.rmtree(run_root, ignore_errors=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def make_user(
    ctx: Ctx, email: str, *, role: str = "student", name: str | None = None
) -> tuple[uuid.UUID, dict[str, str]]:
    async with ctx.factory() as session:
        user = User(
            email=email,
            password_hash="not-used-in-tests",
            display_name=name or email.split("@")[0],
            role=role,
            is_active=True,
        )
        session.add(user)
        await session.commit()
        user_id = user.id
    token, _jti, _exp = create_access_token(user_id, role)
    return user_id, {"Authorization": f"Bearer {token}"}


async def make_admin_row(
    ctx: Ctx,
    email: str = "admin@example.test",
    *,
    password: str | None = None,
    role: str = "superadmin",
    is_active: bool = True,
    name: str = "Администратор",
) -> AdminUser:
    async with ctx.factory() as session:
        admin = AdminUser(
            email=email,
            password_hash=hash_password(password) if password else "not-used-in-tests",
            display_name=name,
            role=role,
            is_active=is_active,
        )
        session.add(admin)
        await session.commit()
        return admin


def admin_headers(admin_id: uuid.UUID, role: str = "superadmin") -> dict[str, str]:
    token, _exp = create_admin_token(SimpleNamespace(id=admin_id, role=role))
    return {"Authorization": f"Bearer {token}"}


async def admin_login_headers(ctx: Ctx, email: str, password: str) -> dict[str, str]:
    response = await ctx.client.post(
        "/api/v1/admin/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def create_task(
    ctx: Ctx,
    *,
    slug: str = "oge-practice-01",
    statement: str = "Сколько рублей заплатит семья за 2 часа?",
    correct_answer: str = "570",
    is_verified: bool = True,
) -> uuid.UUID:
    async with ctx.factory() as session:
        topic = await session.scalar(select(Topic).where(Topic.code == "oge_practice"))
        if topic is None:
            topic = Topic(
                code="oge_practice",
                exam_type="oge",
                subject_code="math",
                title="Практика",
                description="",
                order_index=0,
            )
            session.add(topic)
            await session.flush()
        task = Task(
            slug=slug,
            exam_type="oge",
            subject_code="math",
            topic_id=topic.id,
            exam_number=1,
            difficulty=2,
            task_type="short_answer",
            answer_format="integer",
            statement=statement,
            choices=None,
            unit=None,
            has_formula="$" in statement,
            is_verified=is_verified,
        )
        session.add(task)
        await session.flush()
        session.add(
            TaskAnswer(
                task_id=task.id,
                correct_answer=correct_answer,
                tolerance=None,
                solution="350+100+120=570.",
                concept_explanation="Считаем стоимость по частям.",
                hint_ladder=["h1", "h2", "h3"],
                criteria=None,
            )
        )
        session.add(TaskSource(task_id=task.id, kind="exam_tutor_original", label="ExamTutor"))
        await session.commit()
        return task.id


async def create_tutor_session(
    ctx: Ctx,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    *,
    assistant_content: str = "Ответ тьютора: похоже, вы ошиблись в вычислениях.",
    user_content: str = "СЕКРЕТНЫЙ_ОТВЕТ_УЧЕНИКА_42",
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    now = utcnow()
    async with ctx.factory() as session:
        session_row = TutorSession(
            user_id=user_id,
            task_id=task_id,
            mode="learning",
            status="active",
            attempts=1,
            hints_used=0,
            help_level=0,
            progress=25,
            current_step=2,
            hint_index=0,
            explain_count=0,
        )
        session.add(session_row)
        await session.flush()
        user_msg = TutorMessage(
            session_id=session_row.id,
            role="user",
            kind="text",
            content=user_content,
            created_at=now - timedelta(minutes=2),
        )
        assistant_msg = TutorMessage(
            session_id=session_row.id,
            role="assistant",
            kind="text",
            content=assistant_content,
            provider="deepseek",
            model="deepseek-flash",
            prompt_version="tutor-v2",
            sources=[{"title": "ФИПИ", "url": "https://fipi.ru/oge/demo"}],
            status="in_progress",
            progress=25,
            created_at=now - timedelta(minutes=1),
        )
        session.add_all([user_msg, assistant_msg])
        await session.commit()
        return session_row.id, user_msg.id, assistant_msg.id


async def create_ticket_via_api(
    ctx: Ctx, headers: dict[str, str], **overrides: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "category": "technical",
        "subject": "Не работает загрузка задания",
        "message": "При открытии задания появляется ошибка 500, помогите пожалуйста.",
    }
    body.update(overrides)
    response = await ctx.client.post("/api/v1/support/tickets", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def png_bytes(size: int = 128) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"0" * max(0, size - 8)


async def db_scalar(ctx: Ctx, stmt: Any) -> Any:
    async with ctx.factory() as session:
        return await session.scalar(stmt)


async def db_scalars(ctx: Ctx, stmt: Any) -> list[Any]:
    async with ctx.factory() as session:
        return list((await session.scalars(stmt)).all())


async def db_execute(ctx: Ctx, stmt: Any) -> list[Any]:
    async with ctx.factory() as session:
        return list((await session.execute(stmt)).all())


async def notifications_for(ctx: Ctx, user_id: uuid.UUID) -> list[Notification]:
    return await db_scalars(
        ctx,
        select(Notification)
        .where(Notification.user_id == user_id)
        .order_by(Notification.created_at.asc(), Notification.id.asc()),
    )


async def audit_actions(ctx: Ctx) -> list[str]:
    return await db_scalars(ctx, select(AdminAuditLog.action))


async def link_parent(
    ctx: Ctx, parent_id: uuid.UUID, student_id: uuid.UUID, *, receive: bool = True
) -> uuid.UUID:
    async with ctx.factory() as session:
        link = ParentStudentLink(
            parent_user_id=parent_id,
            student_user_id=student_id,
            status="active",
            accepted_at=utcnow(),
            student_consent_accepted_at=utcnow(),
            student_consent_version="v1",
            share_history=True,
        )
        session.add(link)
        await session.flush()
        session.add(
            ParentalPermission(
                link_id=link.id,
                receive_notifications=receive,
                view_progress=True,
                view_diagnostics=True,
                view_plan=True,
                view_tutor_history=True,
                view_statistics=True,
            )
        )
        await session.commit()
        return link.id


# ===========================================================================
# 1. Admin auth / token separation
# ===========================================================================
async def test_admin_auth_and_token_separation(ctx):
    admin = await make_admin_row(ctx, password=PASSWORD)

    # Неверный пароль → 401 invalid_credentials.
    bad = await ctx.client.post(
        "/api/v1/admin/auth/login", json={"email": admin.email, "password": "wrong-password-1"}
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "invalid_credentials"

    # Успешный вход.
    login = await ctx.client.post(
        "/api/v1/admin/auth/login", json={"email": admin.email.upper(), "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    data = login.json()
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == ADMIN_TOKEN_TTL_SECONDS == 8 * 3600
    assert data["admin"]["email"] == admin.email
    assert data["admin"]["role"] == "superadmin"
    assert "password" not in json.dumps(data).lower()
    token = data["access_token"]
    claims = decode_admin_token(token)
    assert claims.admin_id == admin.id
    assert claims.type == "admin_access"
    assert claims.scope == "admin"

    headers = {"Authorization": f"Bearer {token}"}
    me = await ctx.client.get("/api/v1/admin/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["id"] == str(admin.id)

    # last_login_at обновился; вход зааудирован.
    fresh = await db_scalar(ctx, select(AdminUser).where(AdminUser.id == admin.id))
    assert fresh.last_login_at is not None
    assert "admin.login" in await audit_actions(ctx)

    # Обычный пользовательский токен НЕ проходит admin-зависимость.
    user_id, user_headers = await make_user(ctx, "student@example.test")
    denied = await ctx.client.get("/api/v1/admin/me", headers=user_headers)
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "admin_unauthorized"
    denied_list = await ctx.client.get("/api/v1/admin/tickets", headers=user_headers)
    assert denied_list.status_code == 401
    assert denied_list.json()["error"]["code"] == "admin_unauthorized"

    # Admin-токен НЕ проходит обычную user-зависимость.
    wrong = await ctx.client.get("/api/v1/feedback/mine", headers=headers)
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "unauthorized"
    wrong_ticket = await ctx.client.get("/api/v1/support/tickets", headers=headers)
    assert wrong_ticket.status_code == 401

    # Без токена — 401 admin_unauthorized.
    anon = await ctx.client.get("/api/v1/admin/me")
    assert anon.status_code == 401
    assert anon.json()["error"]["code"] == "admin_unauthorized"

    # Деактивированный администратор не проходит.
    async with ctx.factory() as session:
        row = await session.get(AdminUser, admin.id)
        row.is_active = False
        await session.commit()
    inactive = await ctx.client.get("/api/v1/admin/me", headers=headers)
    assert inactive.status_code == 401
    assert inactive.json()["error"]["code"] == "admin_unauthorized"

    # Неверный пароль не раскрывает, существует ли email.
    unknown = await ctx.client.post(
        "/api/v1/admin/auth/login",
        json={"email": "nobody@example.test", "password": "whatever-password"},
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"]["code"] == "invalid_credentials"


# ===========================================================================
# 2. Feedback / reviews / caps / ownership
# ===========================================================================
async def test_feedback_and_reviews(ctx, monkeypatch):
    user_a, headers_a = await make_user(ctx, "a@example.test")
    user_b, headers_b = await make_user(ctx, "b@example.test")

    # --- feedback ---
    response = await ctx.client.post(
        "/api/v1/feedback",
        json={"category": "suggestion", "message": "Добавьте больше задач по геометрии.", "rating": 5},
        headers=headers_a,
    )
    assert response.status_code == 201, response.text
    fb = response.json()
    assert fb["category"] == "suggestion" and fb["status"] == "new" and fb["rating"] == 5
    assert "admin_note" not in fb

    mine = await ctx.client.get("/api/v1/feedback/mine", headers=headers_a)
    assert mine.status_code == 200
    assert mine.json()["total"] == 1 and mine.json()["items"][0]["id"] == fb["id"]
    other = await ctx.client.get("/api/v1/feedback/mine", headers=headers_b)
    assert other.json()["total"] == 0

    short = await ctx.client.post(
        "/api/v1/feedback", json={"category": "bug", "message": "abc"}, headers=headers_a
    )
    assert short.status_code == 422
    assert short.json()["error"]["code"] == "validation_error"
    bad_rating = await ctx.client.post(
        "/api/v1/feedback",
        json={"category": "bug", "message": "Достаточно длинное сообщение", "rating": 6},
        headers=headers_a,
    )
    assert bad_rating.status_code == 422
    bad_category = await ctx.client.post(
        "/api/v1/feedback",
        json={"category": "nope", "message": "Достаточно длинное сообщение"},
        headers=headers_a,
    )
    assert bad_category.status_code == 422
    extra_field = await ctx.client.post(
        "/api/v1/feedback",
        json={"category": "bug", "message": "Достаточно длинное сообщение", "admin_note": "hack"},
        headers=headers_a,
    )
    assert extra_field.status_code == 422

    # --- reviews ---
    review = await ctx.client.post(
        "/api/v1/reviews", json={"rating": 5, "text": "Отличное приложение!"}, headers=headers_a
    )
    assert review.status_code == 201, review.text
    rv = review.json()
    assert rv["rating"] == 5 and rv["status"] == "published" and rv["text"] == "Отличное приложение!"

    my_reviews = await ctx.client.get("/api/v1/reviews/mine", headers=headers_a)
    assert my_reviews.json()["total"] == 1
    assert (await ctx.client.get("/api/v1/reviews/mine", headers=headers_b)).json()["total"] == 0

    for bad_rating in (0, 6):
        bad = await ctx.client.post(
            "/api/v1/reviews", json={"rating": bad_rating}, headers=headers_a
        )
        assert bad.status_code == 422

    # Чужой отзыв → 404; свой → 204; повторно → 404.
    foreign_delete = await ctx.client.delete(f"/api/v1/reviews/{rv['id']}", headers=headers_b)
    assert foreign_delete.status_code == 404
    assert foreign_delete.json()["error"]["code"] == "review_not_found"
    own_delete = await ctx.client.delete(f"/api/v1/reviews/{rv['id']}", headers=headers_a)
    assert own_delete.status_code == 204
    again = await ctx.client.delete(f"/api/v1/reviews/{rv['id']}", headers=headers_a)
    assert again.status_code == 404
    assert (await ctx.client.get("/api/v1/reviews/mine", headers=headers_a)).json()["total"] == 0

    # --- дневные лимиты feedback ---
    user_c, headers_c = await make_user(ctx, "c@example.test")
    monkeypatch.setattr("app.services.feedback.FEEDBACK_DAILY_LIMIT", 2)
    for index in range(2):
        ok = await ctx.client.post(
            "/api/v1/feedback",
            json={"category": "other", "message": f"Сообщение обратной связи номер {index}"},
            headers=headers_c,
        )
        assert ok.status_code == 201, ok.text
    limited = await ctx.client.post(
        "/api/v1/feedback",
        json={"category": "other", "message": "Третье сообщение сверх дневного лимита"},
        headers=headers_c,
    )
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"
    assert int(limited.headers["Retry-After"]) >= 1
    assert "лимит" in limited.json()["error"]["message"].lower()

    # --- дневной лимит отзывов ---
    monkeypatch.setattr("app.services.feedback.REVIEW_DAILY_LIMIT", 1)
    first = await ctx.client.post("/api/v1/reviews", json={"rating": 4}, headers=headers_c)
    assert first.status_code == 201
    second = await ctx.client.post("/api/v1/reviews", json={"rating": 4}, headers=headers_c)
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "rate_limited"
    assert "Retry-After" in second.headers


# ===========================================================================
# 3. Attachments: magic bytes, size, ownership, admin access, traversal
# ===========================================================================
async def test_attachment_upload_download_and_access(ctx):
    user_a, headers_a = await make_user(ctx, "att-a@example.test")
    _user_b, headers_b = await make_user(ctx, "att-b@example.test")
    admin = await make_admin_row(ctx)
    admin_h = admin_headers(admin.id)

    content = png_bytes(256)
    upload = await ctx.client.post(
        "/api/v1/support/attachments",
        files={"file": ("screen.png", content, "image/png")},
        headers=headers_a,
    )
    assert upload.status_code == 201, upload.text
    meta = upload.json()
    assert meta["filename"] == "screen.png"
    assert meta["content_type"] == "image/png"
    assert meta["size_bytes"] == len(content)
    assert set(meta) >= {"id", "filename", "content_type", "size_bytes", "created_at"}

    # Файл лежит вне webroot под случайным именем; имя из запроса не используется как путь.
    files = [p for p in ctx.upload_dir.iterdir() if p.is_file()]
    assert len(files) == 1
    assert files[0].name != "screen.png"
    assert re.fullmatch(r"[0-9a-f]{32}\.png", files[0].name)
    assert files[0].read_bytes() == content

    # Владелец скачивает.
    own = await ctx.client.get(f"/api/v1/support/attachments/{meta['id']}", headers=headers_a)
    assert own.status_code == 200
    assert own.content == content
    assert own.headers["content-type"].startswith("image/png")
    assert "screen.png" in own.headers.get("content-disposition", "")
    assert own.headers.get("x-content-type-options") == "nosniff"

    # Администратор скачивает (admin-токен поддерживается на user-роуте).
    by_admin = await ctx.client.get(
        f"/api/v1/support/attachments/{meta['id']}", headers=admin_h
    )
    assert by_admin.status_code == 200
    assert by_admin.content == content

    # Чужой пользователь → 404 (не раскрываем существование); без токена → 401.
    foreign = await ctx.client.get(
        f"/api/v1/support/attachments/{meta['id']}", headers=headers_b
    )
    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "attachment_not_found"
    anon = await ctx.client.get(f"/api/v1/support/attachments/{meta['id']}")
    assert anon.status_code == 401

    # Подделка magic bytes → 415.
    bad = await ctx.client.post(
        "/api/v1/support/attachments",
        files={"file": ("shell.png", b"this is not a png at all", "image/png")},
        headers=headers_a,
    )
    assert bad.status_code == 415
    assert bad.json()["error"]["code"] == "unsupported_file_type"

    # PDF допускается.
    pdf = await ctx.client.post(
        "/api/v1/support/attachments",
        files={"file": ("receipt.pdf", b"%PDF-1.4\n%fake\n", "application/pdf")},
        headers=headers_a,
    )
    assert pdf.status_code == 201
    assert pdf.json()["content_type"] == "application/pdf"

    # > 5 МБ → 413 file_too_large (endpoint проверяет размер).
    big = png_bytes(5 * 1024 * 1024 + 10)
    too_big = await ctx.client.post(
        "/api/v1/support/attachments",
        files={"file": ("big.png", big, "image/png")},
        headers=headers_a,
    )
    assert too_big.status_code == 413, too_big.text
    assert too_big.json()["error"]["code"] == "file_too_large"

    # Path traversal в имени файла: сохраняется только безопасное имя.
    traversal = await ctx.client.post(
        "/api/v1/support/attachments",
        files={"file": ("../../evil.png", png_bytes(64), "image/png")},
        headers=headers_a,
    )
    assert traversal.status_code == 201
    assert traversal.json()["filename"] == "evil.png"
    assert all(p.resolve().is_relative_to(ctx.upload_dir.resolve()) for p in ctx.upload_dir.iterdir())

    # Чужое вложение нельзя приложить к своему feedback.
    foreign_attach = await ctx.client.post(
        "/api/v1/feedback",
        json={
            "category": "bug",
            "message": "Пытаюсь приложить чужой файл к обратной связи.",
            "attachment_id": meta["id"],
        },
        headers=headers_b,
    )
    assert foreign_attach.status_code == 404
    assert foreign_attach.json()["error"]["code"] == "attachment_not_found"

    # Своё — можно; в ответе есть attachment_id, но нет admin_note.
    own_fb = await ctx.client.post(
        "/api/v1/feedback",
        json={
            "category": "bug",
            "message": "Прикладываю скриншот ошибки к обратной связи.",
            "attachment_id": meta["id"],
        },
        headers=headers_a,
    )
    assert own_fb.status_code == 201
    assert own_fb.json()["attachment_id"] == meta["id"]

    # Загрузка без авторизации.
    anon_upload = await ctx.client.post(
        "/api/v1/support/attachments",
        files={"file": ("x.png", png_bytes(32), "image/png")},
    )
    assert anon_upload.status_code == 401


# ===========================================================================
# 4. Tickets lifecycle / ownership / duplicate / statuses
# ===========================================================================
async def test_ticket_lifecycle_ownership_and_duplicate(ctx):
    user_a, headers_a = await make_user(ctx, "ticket-a@example.test")
    user_b, headers_b = await make_user(ctx, "ticket-b@example.test")
    task_id = await create_task(ctx)
    session_id, _user_msg, _assistant_msg = await create_tutor_session(ctx, user_a, task_id)
    _other_session, _um, _am = await create_tutor_session(ctx, user_b, task_id)

    ticket = await create_ticket_via_api(
        ctx,
        headers_a,
        category="task_question",
        subject="Вопрос по задаче про тариф",
        message="Не сходится ответ в задании: у меня получилось 560, а не 570.",
        task_id=str(task_id),
        tutor_session_id=str(session_id),
    )
    assert TICKET_NUMBER_RE.match(ticket["ticket_number"])
    assert ticket["status"] == "new" and ticket["priority"] == "normal"
    assert ticket["category"] == "task_question"
    assert ticket["task_id"] == str(task_id)
    assert ticket["tutor_session_id"] == str(session_id)
    assert ticket["messages_count"] == 1
    assert len(ticket["messages"]) == 1
    first = ticket["messages"][0]
    assert first["author_role"] == "user"
    assert first["is_internal_note"] is False
    assert first["body"].startswith("Не сходится ответ")
    assert ticket["last_message_preview"]

    # Список: только свои.
    mine = await ctx.client.get("/api/v1/support/tickets", headers=headers_a)
    assert mine.status_code == 200
    assert mine.json()["total"] == 1
    assert mine.json()["items"][0]["ticket_number"] == ticket["ticket_number"]
    assert (await ctx.client.get("/api/v1/support/tickets", headers=headers_b)).json()["total"] == 0

    # Чужой тикет: detail/reply/close → 404.
    for method, path, body in (
        ("get", f"/api/v1/support/tickets/{ticket['id']}", None),
        ("post", f"/api/v1/support/tickets/{ticket['id']}/messages", {"message": "Чужой ответ"}),
        ("post", f"/api/v1/support/tickets/{ticket['id']}/close", None),
    ):
        response = await getattr(ctx.client, method)(path, headers=headers_b, **({"json": body} if body else {}))
        assert response.status_code == 404, response.text
        assert response.json()["error"]["code"] == "ticket_not_found"

    # Дубликат (та же категория + текст в пределах 5 минут) → 409.
    duplicate = await ctx.client.post(
        "/api/v1/support/tickets",
        json={
            "category": "task_question",
            "subject": "Вопрос по задаче про тариф (повтор)",
            "message": "Не сходится ответ в задании: у меня получилось 560, а не 570.",
        },
        headers=headers_a,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_ticket"
    details = duplicate.json()["error"]["details"]
    assert any(d.get("message") == ticket["id"] for d in details)

    # Другая категория с тем же текстом не считается дубликатом.
    other_category = await create_ticket_via_api(
        ctx,
        headers_a,
        category="technical",
        subject="Другая категория",
        message="Не сходится ответ в задании: у меня получилось 560, а не 570.",
    )
    assert other_category["id"] != ticket["id"]

    # Валидация.
    short_subject = await ctx.client.post(
        "/api/v1/support/tickets",
        json={"category": "other", "subject": "ab", "message": "Достаточно длинное сообщение"},
        headers=headers_a,
    )
    assert short_subject.status_code == 422
    short_message = await ctx.client.post(
        "/api/v1/support/tickets",
        json={"category": "other", "subject": "Нормальная тема", "message": "short"},
        headers=headers_a,
    )
    assert short_message.status_code == 422
    too_many = await ctx.client.post(
        "/api/v1/support/tickets",
        json={
            "category": "other",
            "subject": "Слишком много вложений",
            "message": "Достаточно длинное сообщение для проверки.",
            "attachment_ids": [str(uuid.uuid4()) for _ in range(4)],
        },
        headers=headers_a,
    )
    assert too_many.status_code == 422

    # Чужая сессия / несуществующее задание / чужое вложение → 404.
    foreign_session = await ctx.client.post(
        "/api/v1/support/tickets",
        json={
            "category": "technical",
            "subject": "Чужая сессия",
            "message": "Проверяем, что чужая сессия не принимается.",
            "tutor_session_id": str(_other_session),
        },
        headers=headers_a,
    )
    assert foreign_session.status_code == 404
    assert foreign_session.json()["error"]["code"] == "tutor_session_not_found"
    missing_task = await ctx.client.post(
        "/api/v1/support/tickets",
        json={
            "category": "technical",
            "subject": "Несуществующее задание",
            "message": "Проверяем, что несуществующее задание не принимается.",
            "task_id": str(uuid.uuid4()),
        },
        headers=headers_a,
    )
    assert missing_task.status_code == 404
    assert missing_task.json()["error"]["code"] == "task_not_found"

    upload = await ctx.client.post(
        "/api/v1/support/attachments",
        files={"file": ("ticket.png", png_bytes(64), "image/png")},
        headers=headers_a,
    )
    assert upload.status_code == 201
    attach_id = upload.json()["id"]
    foreign_attach = await ctx.client.post(
        "/api/v1/support/tickets",
        json={
            "category": "technical",
            "subject": "Чужое вложение",
            "message": "Проверяем, что чужое вложение не принимается.",
            "attachment_ids": [attach_id],
        },
        headers=headers_b,
    )
    assert foreign_attach.status_code == 404

    # Тикет с вложением.
    with_attach = await create_ticket_via_api(
        ctx,
        headers_a,
        category="bug",
        subject="Ошибка со скриншотом",
        message="На экране ошибка, прикладываю скриншот для наглядности.",
        attachment_ids=[attach_id],
    )
    assert with_attach["has_attachments"] is True
    assert len(with_attach["attachments"]) == 1
    assert with_attach["attachments"][0]["id"] == attach_id
    assert with_attach["messages"][0]["attachments"][0]["filename"] == "ticket.png"

    # Ответ пользователя → in_progress, last_message_at обновлён.
    reply = await ctx.client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        json={"message": "Дополняю: ошибка воспроизводится в режиме практики."},
        headers=headers_a,
    )
    assert reply.status_code == 201, reply.text
    reply_data = reply.json()
    assert reply_data["author_role"] == "user"
    assert reply_data["ticket_status"] == "in_progress"
    detail = await ctx.client.get(f"/api/v1/support/tickets/{ticket['id']}", headers=headers_a)
    assert detail.json()["status"] == "in_progress"
    assert len(detail.json()["messages"]) == 2
    assert detail.json()["last_message_at"] >= detail.json()["created_at"]

    # Фильтры списка.
    by_status = await ctx.client.get(
        "/api/v1/support/tickets", params={"status": "in_progress"}, headers=headers_a
    )
    assert [item["id"] for item in by_status.json()["items"]] == [ticket["id"]]
    by_category = await ctx.client.get(
        "/api/v1/support/tickets", params={"category": "bug"}, headers=headers_a
    )
    assert by_category.json()["total"] == 1
    assert by_category.json()["items"][0]["id"] == with_attach["id"]

    # Закрытие: status closed, closed_at; повтор идемпотентен; ответ → 409.
    closed = await ctx.client.post(f"/api/v1/support/tickets/{ticket['id']}/close", headers=headers_a)
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"
    assert closed.json()["closed_at"] is not None
    closed_again = await ctx.client.post(
        f"/api/v1/support/tickets/{ticket['id']}/close", headers=headers_a
    )
    assert closed_again.status_code == 200
    assert closed_again.json()["status"] == "closed"
    after_close = await ctx.client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        json={"message": "Пытаюсь ответить в закрытое обращение."},
        headers=headers_a,
    )
    assert after_close.status_code == 409
    assert after_close.json()["error"]["code"] == "ticket_closed"

    # Мета.
    meta = await ctx.client.get("/api/v1/support/meta")
    assert meta.status_code == 200
    body = meta.json()
    assert {item["value"] for item in body["ticket_categories"]} >= {"ai_answer", "bug"}
    assert "payment" not in {item["value"] for item in body["ticket_categories"]}
    assert "ticket_statuses" in body and body["limits"]["attachments_per_message"] == 3
    assert body["attachment"]["max_size_bytes"] == 5 * 1024 * 1024


# ===========================================================================
# 5. AI report: auto ticket + context snapshot + links + quality event
# ===========================================================================
async def test_ai_report_auto_context_links_and_quality_event(ctx, monkeypatch):
    user_a, headers_a = await make_user(ctx, "ai-a@example.test")
    user_b, headers_b = await make_user(ctx, "ai-b@example.test")
    task_id = await create_task(ctx, slug="oge-ai-01", statement="Найдите корни уравнения x²−5x+6=0.")
    session_id, user_msg_id, assistant_msg_id = await create_tutor_session(ctx, user_a, task_id)
    other_session, _oum, other_assistant = await create_tutor_session(ctx, user_b, task_id)

    # Чужая сессия/сообщение → 404; сообщение пользователя (не assistant) → 404.
    foreign = await ctx.client.post(
        "/api/v1/ai-reports",
        json={"tutor_session_id": str(other_session), "tutor_message_id": str(other_assistant)},
        headers=headers_a,
    )
    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "tutor_session_not_found"
    not_assistant = await ctx.client.post(
        "/api/v1/ai-reports",
        json={"tutor_session_id": str(session_id), "tutor_message_id": str(user_msg_id)},
        headers=headers_a,
    )
    assert not_assistant.status_code == 404
    assert not_assistant.json()["error"]["code"] == "tutor_message_not_found"
    wrong_session = await ctx.client.post(
        "/api/v1/ai-reports",
        json={"tutor_session_id": str(other_session), "tutor_message_id": str(assistant_msg_id)},
        headers=headers_b,
    )
    assert wrong_session.status_code == 404

    description = "Тьютор дал неверный ответ и не заметил ошибку в вычислениях."
    created = await ctx.client.post(
        "/api/v1/ai-reports",
        json={
            "tutor_session_id": str(session_id),
            "tutor_message_id": str(assistant_msg_id),
            "description": description,
        },
        headers=headers_a,
    )
    assert created.status_code == 201, created.text
    data = created.json()
    assert set(data) == {"report", "ticket_id", "ticket_number"}
    report = data["report"]
    assert report["tutor_session_id"] == str(session_id)
    assert report["tutor_message_id"] == str(assistant_msg_id)
    assert report["task_id"] == str(task_id)
    assert report["description"] == description
    assert report["message_text"] == "Ответ тьютора: похоже, вы ошиблись в вычислениях."
    assert report["model"] == "deepseek-flash" and report["provider"] == "deepseek"
    assert report["prompt_version"] == "tutor-v2"
    assert report["context_version"] == "v1"
    assert report["message_created_at"] is not None
    assert report["sources"] == [{"title": "ФИПИ", "url": "https://fipi.ru/oge/demo"}]
    assert report["status"] == "new"
    assert report["ticket_id"] == data["ticket_id"]
    assert "admin_note" not in report
    assert TICKET_NUMBER_RE.match(data["ticket_number"])

    # Авто-тикет: категория ai_answer, тема, связи в обе стороны.
    ticket = await db_scalar(ctx, select(SupportTicket).where(SupportTicket.id == uuid.UUID(data["ticket_id"])))
    assert ticket.category == "ai_answer"
    assert ticket.subject == "Жалоба на ответ ИИ"
    assert ticket.status == "new"
    assert ticket.user_id == user_a
    assert ticket.task_id == task_id and ticket.tutor_session_id == session_id
    assert ticket.ai_error_report_id == uuid.UUID(report["id"])
    report_row = await db_scalar(ctx, select(AiErrorReport).where(AiErrorReport.id == uuid.UUID(report["id"])))
    assert report_row.ticket_id == ticket.id

    # Первое сообщение тикета: описание + безопасный контекст, без истории/ПДн.
    messages = await db_scalars(
        ctx,
        select(SupportMessage).where(SupportMessage.ticket_id == ticket.id).order_by(SupportMessage.created_at.asc()),
    )
    assert len(messages) == 1
    body = messages[0].body
    assert description in body
    assert "Ответ тьютора: похоже, вы ошиблись в вычислениях." in body
    assert "deepseek-flash" in body and "tutor-v2" in body and "fipi.ru" in body
    assert "Найдите корни уравнения" in body
    assert "СЕКРЕТНЫЙ_ОТВЕТ_УЧЕНИКА_42" not in body
    assert messages[0].author_role == "user" and messages[0].is_internal_note is False

    # Quality event: event_type=other + details.source=ai_error_report.
    events = await db_scalars(ctx, select(AiQualityEvent).where(AiQualityEvent.tutor_message_id == assistant_msg_id))
    assert len(events) == 1
    event = events[0]
    assert event.event_type == "other"
    assert event.details["source"] == "ai_error_report"
    assert event.details["report_id"] == report["id"]
    assert event.details["ticket_id"] == data["ticket_id"]
    assert event.severity == "medium" and event.status == "open"
    assert event.user_id == user_a and event.task_id == task_id
    assert event.model == "deepseek-flash" and event.prompt_version == "tutor-v2"

    # /ai-reports/mine: только свои; admin_note не отдаётся.
    mine = await ctx.client.get("/api/v1/ai-reports/mine", headers=headers_a)
    assert mine.status_code == 200
    assert mine.json()["total"] == 1
    assert mine.json()["items"][0]["id"] == report["id"]
    assert "admin_note" not in mine.json()["items"][0]
    assert (await ctx.client.get("/api/v1/ai-reports/mine", headers=headers_b)).json()["total"] == 0

    # Пользователь видит авто-тикет и безопасный AI-контекст в детали.
    detail = await ctx.client.get(f"/api/v1/support/tickets/{ticket.id}", headers=headers_a)
    assert detail.status_code == 200
    assert detail.json()["category"] == "ai_answer"
    assert detail.json()["subject"] == "Жалоба на ответ ИИ"
    assert detail.json()["ai_report"] is not None
    assert detail.json()["ai_report"]["id"] == report["id"]
    assert "admin_note" not in detail.json()["ai_report"]
    assert detail.json()["last_message_preview"].startswith("Обращение создано автоматически")
    # Чужой пользователь тикет не видит.
    assert (await ctx.client.get(f"/api/v1/support/tickets/{ticket.id}", headers=headers_b)).status_code == 404

    # Админ видит жалобу, тикет, контекст; PATCH статуса и заметки.
    admin = await make_admin_row(ctx)
    ah = admin_headers(admin.id)
    admin_list = await ctx.client.get("/api/v1/admin/ai-reports", headers=ah)
    assert admin_list.status_code == 200
    assert admin_list.json()["total"] == 1
    item = admin_list.json()["items"][0]
    assert item["ticket_number"] == data["ticket_number"]
    assert item["user"]["email"] == "ai-a@example.test"
    admin_detail = await ctx.client.get(f"/api/v1/admin/ai-reports/{report['id']}", headers=ah)
    assert admin_detail.status_code == 200
    ad = admin_detail.json()
    assert ad["ticket"]["ticket_number"] == data["ticket_number"]
    assert ad["task"]["slug"] == "oge-ai-01"
    patched = await ctx.client.patch(
        f"/api/v1/admin/ai-reports/{report['id']}",
        json={"status": "reviewed", "admin_note": "Проверили, ответ ошибочный."},
        headers=ah,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "reviewed"
    assert patched.json()["admin_note"] == "Проверили, ответ ошибочный."
    # admin_note не утекает пользователю.
    user_ticket = await ctx.client.get(f"/api/v1/support/tickets/{ticket.id}", headers=headers_a)
    assert "admin_note" not in user_ticket.json()["ai_report"]
    assert "Проверили, ответ ошибочный." not in user_ticket.text

    # Лимит AI-жалоб 5/день (здесь — 1 для нового пользователя).
    user_c, headers_c = await make_user(ctx, "ai-c@example.test")
    c_session, _cum, c_assistant = await create_tutor_session(ctx, user_c, task_id)
    monkeypatch.setattr("app.services.feedback.AI_REPORT_DAILY_LIMIT", 1)
    first = await ctx.client.post(
        "/api/v1/ai-reports",
        json={"tutor_session_id": str(c_session), "tutor_message_id": str(c_assistant)},
        headers=headers_c,
    )
    assert first.status_code == 201, first.text
    second = await ctx.client.post(
        "/api/v1/ai-reports",
        json={"tutor_session_id": str(c_session), "tutor_message_id": str(c_assistant)},
        headers=headers_c,
    )
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "rate_limited"

    # AI-жалоба расходует и общий дневной лимит обращений.
    user_d, headers_d = await make_user(ctx, "ai-d@example.test")
    d_session, _dum, d_assistant = await create_tutor_session(ctx, user_d, task_id)
    monkeypatch.setattr("app.services.feedback.TICKET_DAILY_LIMIT", 1)
    report_d = await ctx.client.post(
        "/api/v1/ai-reports",
        json={"tutor_session_id": str(d_session), "tutor_message_id": str(d_assistant)},
        headers=headers_d,
    )
    assert report_d.status_code == 201, report_d.text
    ticket_over = await ctx.client.post(
        "/api/v1/support/tickets",
        json={
            "category": "other",
            "subject": "Превышение лимита",
            "message": "Ещё одно обращение сверх дневного лимита — должно быть отклонено.",
        },
        headers=headers_d,
    )
    assert ticket_over.status_code == 429


# ===========================================================================
# 6. Admin tickets: reply / internal note / notifications / audit
# ===========================================================================
async def test_admin_ticket_reply_internal_notifications_and_audit(ctx):
    student_id, student_h = await make_user(ctx, "student-t@example.test", name="Ученик")
    parent_id, _parent_h = await make_user(ctx, "parent-t@example.test", role="parent", name="Родитель")
    await link_parent(ctx, parent_id, student_id)
    admin = await make_admin_row(ctx, name="Иван Поддержка")
    ah = admin_headers(admin.id)

    ticket = await create_ticket_via_api(
        ctx,
        student_h,
        category="technical",
        subject="Не открывается раздел прогресса",
        message="При переходе в прогресс страница остаётся пустой, перезагрузка не помогает.",
    )
    tid = ticket["id"]

    # Внутренняя заметка: статус НЕ меняется (даже если передан status), уведомлений нет.
    internal = await ctx.client.post(
        f"/api/v1/admin/tickets/{tid}/messages",
        json={
            "message": "Внутренняя заметка: проверить логи за 23 декабря.",
            "status": "resolved",
            "is_internal_note": True,
        },
        headers=ah,
    )
    assert internal.status_code == 200, internal.text
    assert internal.json()["status"] == "new"
    internal_msg = internal.json()["messages"][-1]
    assert internal_msg["is_internal_note"] is True
    assert internal_msg["author_role"] == "admin"
    assert internal_msg["author_admin_id"] == str(admin.id)
    assert internal_msg["author_name"] == "Иван Поддержка"
    assert len(internal.json()["messages"]) == 2
    assert await notifications_for(ctx, student_id) == []
    assert await notifications_for(ctx, parent_id) == []

    # Пользователь не видит internal note.
    user_detail = await ctx.client.get(f"/api/v1/support/tickets/{tid}", headers=student_h)
    assert user_detail.status_code == 200
    assert len(user_detail.json()["messages"]) == 1
    assert "Внутренняя заметка" not in user_detail.text

    # Обычный ответ: статус по умолчанию waiting_user; уведомление ученику и родителю.
    reply = await ctx.client.post(
        f"/api/v1/admin/tickets/{tid}/messages",
        json={"message": "Здравствуйте! Мы проверили проблему — она исправлена, обновите приложение."},
        headers=ah,
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "waiting_user"
    assert len(reply.json()["messages"]) == 3
    assert reply.json()["messages"][-1]["author_role"] == "admin"
    assert reply.json()["messages"][-1]["is_internal_note"] is False

    student_notes = await notifications_for(ctx, student_id)
    parent_notes = await notifications_for(ctx, parent_id)
    assert len(student_notes) == 1 and len(parent_notes) == 1
    note = student_notes[0]
    assert note.type == "ticket_reply"
    assert ticket["ticket_number"] in note.title
    assert "исправлена" in note.body
    assert note.data["ticket_id"] == tid and note.data["status"] == "waiting_user"
    assert parent_notes[0].data["child_id"] == str(student_id)

    # Пользователь видит ответ и статус waiting_user; может ответить → in_progress.
    user_detail = await ctx.client.get(f"/api/v1/support/tickets/{tid}", headers=student_h)
    assert user_detail.json()["status"] == "waiting_user"
    assert len(user_detail.json()["messages"]) == 2
    assert user_detail.json()["messages"][-1]["author_role"] == "admin"
    user_reply = await ctx.client.post(
        f"/api/v1/support/tickets/{tid}/messages",
        json={"message": "Спасибо, всё работает! Вопрос решён."},
        headers=student_h,
    )
    assert user_reply.status_code == 201
    assert user_reply.json()["ticket_status"] == "in_progress"

    # PATCH → resolved: уведомление о решении; priority high.
    resolved = await ctx.client.patch(
        f"/api/v1/admin/tickets/{tid}",
        json={"status": "resolved", "priority": "high"},
        headers=ah,
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["priority"] == "high"
    student_notes = await notifications_for(ctx, student_id)
    parent_notes = await notifications_for(ctx, parent_id)
    assert len(student_notes) == 2 and len(parent_notes) == 2
    assert "решено" in student_notes[-1].title
    assert student_notes[-1].data["event"] == "status_resolved"

    # in_progress не шлёт уведомлений; closed ставит closed_at; возврат из closed снимает.
    in_progress = await ctx.client.patch(
        f"/api/v1/admin/tickets/{tid}", json={"status": "in_progress"}, headers=ah
    )
    assert in_progress.status_code == 200
    assert len(await notifications_for(ctx, student_id)) == 2
    closed = await ctx.client.patch(f"/api/v1/admin/tickets/{tid}", json={"status": "closed"}, headers=ah)
    assert closed.status_code == 200
    assert closed.json()["closed_at"] is not None
    reopened = await ctx.client.patch(f"/api/v1/admin/tickets/{tid}", json={"status": "new"}, headers=ah)
    assert reopened.status_code == 200
    assert reopened.json()["closed_at"] is None

    # Валидация.
    assert (
        await ctx.client.patch(f"/api/v1/admin/tickets/{tid}", json={"status": "bogus"}, headers=ah)
    ).status_code == 422
    assert (
        await ctx.client.patch(
            f"/api/v1/admin/tickets/{tid}", json={"status": "new", "priority": "urgent"}, headers=ah
        )
    ).status_code == 422
    assert (
        await ctx.client.post(
            f"/api/v1/admin/tickets/{uuid.uuid4()}/messages", json={"message": "Нет такого"}, headers=ah
        )
    ).status_code == 404

    # Список админа: пользователь, счётчики, превью; поиск по email/номеру/тексту.
    listing = await ctx.client.get("/api/v1/admin/tickets", headers=ah)
    assert listing.status_code == 200
    data = listing.json()
    assert data["total"] == 1
    item = data["items"][0]
    assert item["user"]["email"] == "student-t@example.test"
    assert item["user"]["role"] == "student"
    assert item["messages_count"] == 4  # initial + internal + admin reply + user reply
    assert item["has_attachments"] is False
    found = await ctx.client.get(
        "/api/v1/admin/tickets", params={"q": "student-t@example.test"}, headers=ah
    )
    assert found.json()["total"] == 1
    found_number = await ctx.client.get(
        "/api/v1/admin/tickets", params={"q": ticket["ticket_number"]}, headers=ah
    )
    assert found_number.json()["total"] == 1
    not_found = await ctx.client.get(
        "/api/v1/admin/tickets", params={"q": "no-such-query-xyz"}, headers=ah
    )
    assert not_found.json()["total"] == 0
    by_status = await ctx.client.get("/api/v1/admin/tickets", params={"status": "closed"}, headers=ah)
    assert by_status.json()["total"] == 0
    by_status_new = await ctx.client.get("/api/v1/admin/tickets", params={"status": "new"}, headers=ah)
    assert by_status_new.json()["total"] == 1

    # Аудит: все мутации записаны.
    actions = await audit_actions(ctx)
    for expected in (
        "ticket.internal_note",
        "ticket.reply",
        "ticket.update",
    ):
        assert expected in actions, actions
    logs = await ctx.client.get("/api/v1/admin/audit-logs", headers=ah)
    assert logs.status_code == 200
    assert logs.json()["total"] >= 4
    log_item = logs.json()["items"][0]
    assert log_item["admin_email"] == "admin@example.test"
    assert log_item["entity_type"] == "support_ticket"
    assert log_item["ip_address"]  # IP из запроса
    assert logs.json()["items"][0]["created_at"]
    # Пагинация/фильтр.
    only_replies = await ctx.client.get(
        "/api/v1/admin/audit-logs", params={"action": "ticket.reply"}, headers=ah
    )
    assert only_replies.json()["total"] == 1
    page = await ctx.client.get("/api/v1/admin/audit-logs", params={"limit": 2}, headers=ah)
    assert len(page.json()["items"]) == 2 and page.json()["total"] >= 5


# ===========================================================================
# 7. Moderation + CSV exports
# ===========================================================================
async def test_admin_moderation_and_csv_exports(ctx):
    user_id, headers = await make_user(ctx, "mod@example.test", name="Модерация")
    admin = await make_admin_row(ctx)
    ah = admin_headers(admin.id)
    task_id = await create_task(ctx, slug="oge-mod-01")
    session_id, _um, assistant = await create_tutor_session(ctx, user_id, task_id)

    fb = (
        await ctx.client.post(
            "/api/v1/feedback",
            json={"category": "bug", "message": "Кнопка назад иногда не работает.", "rating": 3},
            headers=headers,
        )
    ).json()
    rv = (
        await ctx.client.post(
            "/api/v1/reviews", json={"rating": 5, "text": "Удобно готовиться к ОГЭ!"}, headers=headers
        )
    ).json()
    ai = (
        await ctx.client.post(
            "/api/v1/ai-reports",
            json={
                "tutor_session_id": str(session_id),
                "tutor_message_id": str(assistant),
                "description": "Ответ кажется странным.",
            },
            headers=headers,
        )
    ).json()
    ticket_id = ai["ticket_id"]
    quality_event = await db_scalar(
        ctx, select(AiQualityEvent).where(AiQualityEvent.tutor_message_id == assistant)
    )

    # Списки с фильтрами.
    reviews = await ctx.client.get(
        "/api/v1/admin/reviews", params={"status": "published", "rating": 5}, headers=ah
    )
    assert reviews.status_code == 200 and reviews.json()["total"] == 1
    assert reviews.json()["items"][0]["user"]["email"] == "mod@example.test"
    feedback_list = await ctx.client.get(
        "/api/v1/admin/feedback", params={"category": "bug", "status": "new"}, headers=ah
    )
    assert feedback_list.status_code == 200 and feedback_list.json()["total"] == 1
    ai_list = await ctx.client.get(
        "/api/v1/admin/ai-reports", params={"status": "new", "q": "странным"}, headers=ah
    )
    assert ai_list.status_code == 200 and ai_list.json()["total"] == 1
    qe_list = await ctx.client.get(
        "/api/v1/admin/quality-events", params={"event_type": "other", "status": "open"}, headers=ah
    )
    assert qe_list.status_code == 200 and qe_list.json()["total"] == 1

    # PATCH reviews → hidden + note.
    patched = await ctx.client.patch(
        f"/api/v1/admin/reviews/{rv['id']}",
        json={"status": "hidden", "moderation_note": "Нарушает правила."},
        headers=ah,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "hidden"
    assert patched.json()["moderation_note"] == "Нарушает правила."
    assert (await ctx.client.get("/api/v1/reviews/mine", headers=headers)).json()["items"][0]["status"] == "hidden"
    # Несуществующий отзыв.
    assert (
        await ctx.client.patch(
            f"/api/v1/admin/reviews/{uuid.uuid4()}", json={"status": "published"}, headers=ah
        )
    ).status_code == 404

    # PATCH feedback → reviewed + admin_note; пользователю заметка не отдаётся.
    fb_patch = await ctx.client.patch(
        f"/api/v1/admin/feedback/{fb['id']}",
        json={"status": "reviewed", "admin_note": "Передали разработчикам."},
        headers=ah,
    )
    assert fb_patch.status_code == 200, fb_patch.text
    assert fb_patch.json()["status"] == "reviewed"
    assert fb_patch.json()["admin_note"] == "Передали разработчикам."
    user_fb = await ctx.client.get("/api/v1/feedback/mine", headers=headers)
    assert user_fb.json()["items"][0]["status"] == "reviewed"
    assert "admin_note" not in user_fb.json()["items"][0]
    assert "Передали разработчикам." not in user_fb.text

    # PATCH ai report.
    ai_patch = await ctx.client.patch(
        f"/api/v1/admin/ai-reports/{ai['report']['id']}",
        json={"status": "resolved", "admin_note": "Исправлено в промпте."},
        headers=ah,
    )
    assert ai_patch.status_code == 200, ai_patch.text
    assert ai_patch.json()["status"] == "resolved"
    assert ai_patch.json()["admin_note"] == "Исправлено в промпте."

    # PATCH quality event → resolved ставит resolved_at.
    qe_patch = await ctx.client.patch(
        f"/api/v1/admin/quality-events/{quality_event.id}", json={"status": "resolved"}, headers=ah
    )
    assert qe_patch.status_code == 200, qe_patch.text
    assert qe_patch.json()["status"] == "resolved"
    assert qe_patch.json()["resolved_at"] is not None
    to_review = await ctx.client.patch(
        f"/api/v1/admin/quality-events/{quality_event.id}", json={"status": "reviewed"}, headers=ah
    )
    assert to_review.json()["resolved_at"] is None
    assert (
        await ctx.client.patch(
            f"/api/v1/admin/quality-events/{uuid.uuid4()}", json={"status": "reviewed"}, headers=ah
        )
    ).status_code == 404
    assert (
        await ctx.client.patch(
            f"/api/v1/admin/quality-events/{quality_event.id}", json={"status": "open"}, headers=ah
        )
    ).status_code == 422

    # --- CSV экспорты ---
    async def fetch_csv(path: str, **params: Any) -> tuple[str, httpx.Response]:
        response = await ctx.client.get(path, params=params, headers=ah)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment" in response.headers.get("content-disposition", "")
        assert ".csv" in response.headers.get("content-disposition", "")
        raw = response.content
        assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
        return raw.decode("utf-8-sig"), response

    tickets_csv, _ = await fetch_csv("/api/v1/admin/tickets/export")
    assert tickets_csv.splitlines()[0].startswith("ticket_number;")
    assert ai["ticket_number"] in tickets_csv
    assert "mod@example.test" in tickets_csv
    reviews_csv, _ = await fetch_csv("/api/v1/admin/reviews/export", status="hidden")
    assert reviews_csv.splitlines()[0].startswith("id;")
    assert "Удобно готовиться" in reviews_csv
    feedback_csv, _ = await fetch_csv("/api/v1/admin/feedback/export")
    assert "Кнопка назад" in feedback_csv
    ai_csv, _ = await fetch_csv("/api/v1/admin/ai-reports/export")
    assert ai["ticket_number"] in ai_csv and "странным" in ai_csv
    qe_csv, _ = await fetch_csv("/api/v1/admin/quality-events/export")
    assert "ai_error_report" in qe_csv

    users_csv, _ = await fetch_csv(
        "/api/v1/admin/analytics/export", dataset="users"
    )
    assert users_csv.splitlines()[0].startswith("user_id;")
    assert "mod@example.test" in users_csv
    payments_csv, _ = await fetch_csv(
        "/api/v1/admin/analytics/export", dataset="payments"
    )
    assert payments_csv.splitlines()[0].startswith("payment_id;")
    tickets_export, _ = await fetch_csv(
        "/api/v1/admin/analytics/export", dataset="tickets", q="mod@example.test"
    )
    assert ai["ticket_number"] in tickets_export
    economics_csv, _ = await fetch_csv(
        "/api/v1/admin/analytics/export", dataset="economics", days=7
    )
    assert len(economics_csv.strip()) > 0

    # Фильтр экспорта тикетов по q.
    filtered_csv, _ = await fetch_csv(
        "/api/v1/admin/tickets/export", q="no-such-user-xyz"
    )
    assert ai["ticket_number"] not in filtered_csv
    # Неизвестный dataset → 422.
    bad_dataset = await ctx.client.get(
        "/api/v1/admin/analytics/export", params={"dataset": "secrets"}, headers=ah
    )
    assert bad_dataset.status_code == 422

    # CSV formula injection: сообщение, начинающееся с "=", экранируется апострофом.
    await ctx.client.post(
        "/api/v1/feedback",
        json={"category": "other", "message": "=HYPERLINK(\"http://evil.example\") — проверка"},
        headers=headers,
    )
    inj_csv, _ = await fetch_csv("/api/v1/admin/feedback/export", q="HYPERLINK")
    assert "'=HYPERLINK" in inj_csv

    # Аудит модерации.
    actions = await audit_actions(ctx)
    for expected in ("review.moderate", "feedback.update", "ai_report.update", "quality_event.update"):
        assert expected in actions, actions


# ===========================================================================
# 8. Plans / subscriptions / refund / reconcile / analytics
# ===========================================================================
async def make_plan(ctx: Ctx, code: str = "pro", **overrides: Any) -> SubscriptionPlan:
    defaults: dict[str, Any] = {
        "id": uuid.uuid4(),
        "code": code,
        "name": code.upper(),
        "description": "Тестовый тариф",
        "sort_order": 1,
        "is_active": True,
        "currency": "RUB",
        "price_monthly_cents": 49900,
        "price_yearly_cents": 399000,
        "trial_days": 7,
        "features": {"full_ai_tutor": True, "advanced_analytics": True, "priority_support": True, "family_reports": False, "all_subjects": True},
        "limits": {"ai_messages_per_day": 300, "ai_messages_per_month": 6000, "diagnostics_per_month": 20, "catalog_attempts_per_day": 200, "max_children": 1, "history_days": 180, "max_subjects": 10, "ai_cost_per_day_usd": 1.0},
        "region_prices": {
            "RU": {"currency": "RUB", "monthly_cents": None, "yearly_cents": None},
            "KZ": {"currency": "KZT", "monthly_cents": None, "yearly_cents": None},
        },
        "is_placeholder_pricing": True,
    }
    defaults.update(overrides)
    async with ctx.factory() as session:
        plan = SubscriptionPlan(**defaults)
        session.add(plan)
        await session.commit()
        return plan


async def make_subscription(
    ctx: Ctx,
    user_id: uuid.UUID,
    plan_id: uuid.UUID,
    *,
    status: str = "active",
    amount_cents: int = 49900,
    with_payment: bool = True,
    period_end_delta_days: int = 25,
) -> tuple[uuid.UUID, uuid.UUID | None]:
    now = utcnow()
    async with ctx.factory() as session:
        sub = Subscription(
            user_id=user_id,
            plan_id=plan_id,
            status=status,
            billing_period="monthly",
            provider="mock",
            provider_subscription_id=f"mock_sub_{uuid.uuid4().hex[:12]}",
            current_period_start=now - timedelta(days=5),
            current_period_end=now + timedelta(days=period_end_delta_days),
            auto_renew=True,
            cancel_at_period_end=False,
            last_payment_status="succeeded",
        )
        session.add(sub)
        await session.flush()
        payment_id: uuid.UUID | None = None
        if with_payment:
            payment = Payment(
                user_id=user_id,
                subscription_id=sub.id,
                provider="mock",
                provider_payment_id=f"mock_pay_{uuid.uuid4().hex[:16]}",
                amount_cents=amount_cents,
                currency="RUB",
                status="succeeded",
                period_start=sub.current_period_start,
                period_end=sub.current_period_end,
                receipt={"provider": "mock", "sandbox": True},
            )
            session.add(payment)
            await session.flush()
            payment_id = payment.id
        await session.commit()
        return sub.id, payment_id


async def test_plans_subscriptions_refund_reconcile_analytics(ctx):
    user_id, _headers = await make_user(ctx, "billing@example.test")
    admin = await make_admin_row(ctx)
    ah = admin_headers(admin.id)
    plan = await make_plan(ctx, "pro")

    # --- GET /plans ---
    plans = await ctx.client.get("/api/v1/admin/plans", headers=ah)
    assert plans.status_code == 200, plans.text
    assert plans.json()["total"] == 1
    assert plans.json()["items"][0]["code"] == "pro"

    # --- PATCH /plans/{code} ---
    patch_body = {
        "name": "PRO Plus",
        "price_monthly_cents": 59900,
        "trial_days": 14,
        "features": {"full_ai_tutor": True, "advanced_analytics": True, "priority_support": True, "family_reports": False, "all_subjects": True},
        "limits": {"ai_messages_per_day": 400, "ai_messages_per_month": 8000, "diagnostics_per_month": 20, "catalog_attempts_per_day": 200, "max_children": 1, "history_days": 180, "max_subjects": 10, "ai_cost_per_day_usd": 1.5},
        "region_prices": {"RU": {"currency": "RUB", "monthly_cents": 59900, "yearly_cents": None}},
        "google_play_product_monthly": "pro_monthly_ru",
        "is_placeholder_pricing": False,
        "currency": "rub",
    }
    patched = await ctx.client.patch("/api/v1/admin/plans/pro", json=patch_body, headers=ah)
    assert patched.status_code == 200, patched.text
    out = patched.json()
    assert out["code"] == "pro"
    assert out["name"] == "PRO Plus"
    assert out["price_monthly_cents"] == 59900
    assert out["trial_days"] == 14
    assert out["limits"]["ai_cost_per_day_usd"] == 1.5
    assert out["limits"]["ai_messages_per_day"] == 400
    assert out["region_prices"]["RU"]["monthly_cents"] == 59900
    assert out["region_prices"]["RU"]["yearly_cents"] is None
    assert out["google_play_product_monthly"] == "pro_monthly_ru"
    assert out["currency"] == "RUB"
    assert out["is_placeholder_pricing"] is False

    db_plan = await db_scalar(ctx, select(SubscriptionPlan).where(SubscriptionPlan.code == "pro"))
    assert db_plan.updated_at is not None
    assert db_plan.price_monthly_cents == 59900 and db_plan.trial_days == 14

    plan_audit = await db_scalars(ctx, select(AdminAuditLog).where(AdminAuditLog.action == "plan.update"))
    assert len(plan_audit) == 1
    details = plan_audit[0].details
    assert details["code"] == "pro"
    assert "price_monthly_cents" in details["changes"]
    assert details["changes"]["price_monthly_cents"]["old"] == 49900
    assert details["changes"]["price_monthly_cents"]["new"] == 59900

    # Валидация PATCH.
    for body, expected_code in (
        ({"price_monthly_cents": -1}, 422),
        ({"trial_days": 400}, 422),
        ({"code": "family"}, 422),
        ({"limits": {"ai_messages_per_day": -5}}, 422),
        ({"features": {"x": "yes"}}, 422),
        ({"region_prices": {"RU": {"currency": "RUB", "monthly_cents": -10}}}, 422),
        ({"region_prices": {"r": {"currency": "RUB"}}}, 422),
        ({}, 422),
    ):
        bad = await ctx.client.patch("/api/v1/admin/plans/pro", json=body, headers=ah)
        assert bad.status_code == expected_code, (body, bad.text)
    unknown = await ctx.client.patch(
        "/api/v1/admin/plans/nope", json={"name": "X"}, headers=ah
    )
    assert unknown.status_code == 404

    # --- подписки: список ---
    sub_id, payment_id = await make_subscription(ctx, user_id, plan.id)
    listing = await ctx.client.get(
        "/api/v1/admin/subscriptions", params={"user_id": str(user_id)}, headers=ah
    )
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    sub_item = listing.json()["items"][0]
    assert sub_item["id"] == str(sub_id)
    assert sub_item["plan_code"] == "pro"
    assert sub_item["user"]["email"] == "billing@example.test"
    assert sub_item["status"] == "active"
    assert listing.json()["items"][0]["current_period_end"]
    assert (
        await ctx.client.get("/api/v1/admin/subscriptions", params={"status": "canceled"}, headers=ah)
    ).json()["total"] == 0
    assert (
        await ctx.client.get("/api/v1/admin/subscriptions", params={"status": "bogus"}, headers=ah)
    ).status_code == 422

    # --- analytics overview / economics ---
    overview = await ctx.client.get("/api/v1/admin/analytics/overview", headers=ah)
    assert overview.status_code == 200, overview.text
    ov = overview.json()
    for key in (
        "users",
        "students",
        "parents",
        "active_7d",
        "paid_subscribers",
        "paying_share",
        "open_tickets",
        "avg_rating",
        "ai_reports_open",
        "quality_events_open",
        "subscriptions_by_plan",
    ):
        assert key in ov, (key, list(ov))
    assert ov["users"] >= 1 and ov["paid_subscribers"] >= 1
    economics = await ctx.client.get("/api/v1/admin/analytics/economics", params={"days": 7}, headers=ah)
    assert economics.status_code == 200, economics.text
    assert isinstance(economics.json(), dict) and economics.json()
    assert (await ctx.client.get("/api/v1/admin/analytics/economics", params={"days": 0}, headers=ah)).status_code == 422

    # --- refund ---
    refund = await ctx.client.post(
        f"/api/v1/admin/subscriptions/{sub_id}/refund",
        json={"reason": "Запрос пользователя", "amount_cents": 49900},
        headers=ah,
    )
    assert refund.status_code == 200, refund.text
    rd = refund.json()
    assert rd["refunded"] is True
    assert rd["payment"]["status"] == "refunded"
    assert rd["subscription"]["status"] in {"canceled", "expired"}
    db_payment = await db_scalar(ctx, select(Payment).where(Payment.id == payment_id))
    assert db_payment.status == "refunded"
    db_sub = await db_scalar(ctx, select(Subscription).where(Subscription.id == sub_id))
    assert db_sub.status in {"canceled", "expired"}

    # Повторный возврат: успешного платежа больше нет → 409.
    again = await ctx.client.post(
        f"/api/v1/admin/subscriptions/{sub_id}/refund", json={}, headers=ah
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "no_refundable_payment"

    # Частичный возврат нового платежа → 422 partial_refund_not_supported.
    sub2, _payment2 = await make_subscription(ctx, user_id, plan.id, amount_cents=49900)
    partial = await ctx.client.post(
        f"/api/v1/admin/subscriptions/{sub2}/refund", json={"amount_cents": 100}, headers=ah
    )
    assert partial.status_code == 422, partial.text
    assert partial.json()["error"]["code"] == "partial_refund_not_supported"

    # --- cancel (в конце периода), затем immediate на другой подписке ---
    sub3, _payment3 = await make_subscription(ctx, user_id, plan.id)
    cancel_later = await ctx.client.post(
        f"/api/v1/admin/subscriptions/{sub3}/cancel",
        json={"immediate": False, "reason": "Пользователь попросил"},
        headers=ah,
    )
    assert cancel_later.status_code == 200, cancel_later.text
    assert cancel_later.json()["subscription"]["status"] in {"active", "trialing"}
    assert cancel_later.json()["subscription"]["cancel_at_period_end"] is True
    db_sub3 = await db_scalar(ctx, select(Subscription).where(Subscription.id == sub3))
    assert db_sub3.cancel_at_period_end is True and db_sub3.auto_renew is False

    sub4, _payment4 = await make_subscription(ctx, user_id, plan.id)
    cancel_now = await ctx.client.post(
        f"/api/v1/admin/subscriptions/{sub4}/cancel", json={"immediate": True}, headers=ah
    )
    assert cancel_now.status_code == 200, cancel_now.text
    assert cancel_now.json()["subscription"]["status"] == "canceled"
    assert cancel_now.json()["subscription"]["ended_at"] is not None
    assert (
        await ctx.client.post(
            f"/api/v1/admin/subscriptions/{uuid.uuid4()}/cancel", json={}, headers=ah
        )
    ).status_code == 404

    # --- reconcile: истёкшая manual-подписка становится expired; summary + audit ---
    old_plan_id = (await make_plan(ctx, "family")).id
    async with ctx.factory() as session:
        expired_sub = Subscription(
            user_id=user_id,
            plan_id=old_plan_id,
            status="active",
            billing_period="monthly",
            provider="manual",
            current_period_start=utcnow() - timedelta(days=40),
            current_period_end=utcnow() - timedelta(days=5),
            auto_renew=False,
        )
        session.add(expired_sub)
        await session.commit()
        expired_sub_id = expired_sub.id
    reconcile = await ctx.client.post("/api/v1/admin/billing/reconcile", headers=ah)
    assert reconcile.status_code == 200, reconcile.text
    summary = reconcile.json()
    assert isinstance(summary, dict)
    assert any(k in summary for k in ("checked", "expired", "renewed", "expired_count"))
    db_expired = await db_scalar(ctx, select(Subscription).where(Subscription.id == expired_sub_id))
    assert db_expired.status == "expired"
    assert "billing.reconcile" in await audit_actions(ctx)

    # Аудит refund/cancel.
    actions = await audit_actions(ctx)
    for expected in ("subscription.refund", "subscription.cancel", "plan.update", "billing.reconcile"):
        assert expected in actions, actions


# ===========================================================================
# 9. Materials: tasks/rules/skills + manual verification review
# ===========================================================================
async def test_materials_rules_skills_and_manual_verification_review(ctx):
    user_id, _headers = await make_user(ctx, "verif@example.test")
    admin = await make_admin_row(ctx)
    ah = admin_headers(admin.id)
    task_id = await create_task(ctx, slug="oge-quadratic-roots", statement="Решите x²−5x+6=0.", correct_answer="2;3")

    # Навык + зависимость + связь с заданием.
    async with ctx.factory() as session:
        skill = SkillNode(
            code="oge_quadratic_roots_tasks",
            subject_code="math",
            exam_type="oge",
            title="Квадратные уравнения",
            description="Решение квадратных уравнений.",
            difficulty=2,
            kind="skill",
            order_index=1,
            is_active=True,
        )
        prereq = SkillNode(
            code="oge_linear_equations",
            subject_code="math",
            exam_type="oge",
            title="Линейные уравнения",
            description="",
            difficulty=1,
            kind="skill",
            order_index=0,
            is_active=True,
        )
        session.add_all([skill, prereq])
        await session.flush()
        session.add(SkillDependency(skill_id=skill.id, prerequisite_id=prereq.id, strength="required"))
        session.add(TaskSkillLink(task_id=task_id, skill_id=skill.id, weight=1.0, is_primary=True))
        rule = VerificationRule(
            code="oge-quadratic-roots:equation",
            task_id=task_id,
            subject_code="math",
            rule_type="equation_roots",
            expression="x**2 - 5*x + 6",
            variable="x",
            expected=["2", "3"],
            config={"requires_all_roots": True},
            description="Корни уравнения x²−5x+6=0.",
            source="authored",
            is_active=True,
        )
        session.add(rule)
        await session.commit()
        skill_id, rule_id = skill.id, rule.id

    # --- tasks list / filters / search ---
    listing = await ctx.client.get("/api/v1/admin/materials/tasks", headers=ah)
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    item = listing.json()["items"][0]
    assert item["slug"] == "oge-quadratic-roots" and item["is_verified"] is True
    assert item["rules_count"] == 1 and item["skills_count"] == 1
    found = await ctx.client.get(
        "/api/v1/admin/materials/tasks", params={"q": "x²−5x+6=0"}, headers=ah
    )
    assert found.json()["total"] == 1
    found_answer = await ctx.client.get(
        "/api/v1/admin/materials/tasks", params={"q": "2;3"}, headers=ah
    )
    assert found_answer.json()["total"] == 1
    empty = await ctx.client.get(
        "/api/v1/admin/materials/tasks", params={"q": "нет-такого-текста-xyz"}, headers=ah
    )
    assert empty.json()["total"] == 0
    unverified = await ctx.client.get(
        "/api/v1/admin/materials/tasks", params={"is_verified": "false"}, headers=ah
    )
    assert unverified.json()["total"] == 0
    wrong_exam = await ctx.client.get(
        "/api/v1/admin/materials/tasks", params={"exam_type": "ege"}, headers=ah
    )
    assert wrong_exam.json()["total"] == 0

    # --- task detail ---
    detail = await ctx.client.get(f"/api/v1/admin/materials/tasks/{task_id}", headers=ah)
    assert detail.status_code == 200, detail.text
    d = detail.json()
    assert d["answer"]["correct_answer"] == "2;3"
    assert d["answer"]["solution"] and d["answer"]["hint_ladder"] == ["h1", "h2", "h3"]
    assert d["source"]["kind"] == "exam_tutor_original"
    assert d["topic"]["code"] == "oge_practice"
    assert len(d["verification_rules"]) == 1 and d["verification_rules"][0]["code"] == "oge-quadratic-roots:equation"
    assert d["skills"][0]["code"] == "oge_quadratic_roots_tasks"
    assert d["usage"] == {"attempts": 0, "tutor_sessions": 0, "verification_results": 0}
    assert (await ctx.client.get(f"/api/v1/admin/materials/tasks/{uuid.uuid4()}", headers=ah)).status_code == 404

    # --- PATCH task ---
    new_hints = ["Перенесите 6 вправо.", "Найдите дискриминант.", "Найдите корни по формуле."]
    patch = await ctx.client.patch(
        f"/api/v1/admin/materials/tasks/{task_id}",
        json={
            "statement": "Решите уравнение $x^2-5x+6=0$. В ответе укажите корни.",
            "solution": "D=25−24=1; x=(5±1)/2; x1=2, x2=3.",
            "concept_explanation": "Квадратное уравнение решается через дискриминант.",
            "hint_ladder": new_hints,
            "correct_answer": "2;3",
            "is_verified": False,
            "criteria": {"max_score": 2, "levels": [{"score": 2, "text": "Оба корня верны."}]},
        },
        headers=ah,
    )
    assert patch.status_code == 200, patch.text
    updated = patch.json()
    assert updated["statement"].endswith("В ответе укажите корни.")
    assert updated["answer"]["solution"].startswith("D=25−24=1")
    assert updated["answer"]["hint_ladder"] == new_hints
    assert updated["answer"]["criteria"]["max_score"] == 2
    assert updated["is_verified"] is False
    assert updated["has_formula"] is True
    db_task = await db_scalar(ctx, select(Task).where(Task.id == task_id))
    assert db_task.is_verified is False and db_task.statement.endswith("В ответе укажите корни.")
    db_answer = await db_scalar(ctx, select(TaskAnswer).where(TaskAnswer.task_id == task_id))
    assert db_answer.correct_answer == "2;3" and db_answer.hint_ladder == new_hints

    task_audit = await db_scalars(ctx, select(AdminAuditLog).where(AdminAuditLog.action == "material.task_update"))
    assert len(task_audit) == 1
    assert "statement" in task_audit[0].details["changes"]
    assert task_audit[0].entity_id == str(task_id)

    # Валидация PATCH: запрещённые/некорректные поля.
    for body in (
        {"hint_ladder": []},
        {"hint_ladder": ["ok", "   "]},
        {"statement": "   "},
        {"is_verified": None},
        {"slug": "hacked"},
        {"exam_type": "ege"},
        {"correct_answer": "x" * 300},
        {},
    ):
        bad = await ctx.client.patch(f"/api/v1/admin/materials/tasks/{task_id}", json=body, headers=ah)
        assert bad.status_code == 422, (body, bad.text)

    # --- rules list / patch ---
    rules = await ctx.client.get("/api/v1/admin/materials/verification-rules", headers=ah)
    assert rules.status_code == 200, rules.text
    assert rules.json()["total"] == 1
    rule_item = rules.json()["items"][0]
    assert rule_item["code"] == "oge-quadratic-roots:equation"
    assert rule_item["task_slug"] == "oge-quadratic-roots"
    assert rule_item["expected"] == ["2", "3"]
    assert (
        await ctx.client.get(
            "/api/v1/admin/materials/verification-rules", params={"task_id": str(task_id), "is_active": "true"}, headers=ah
        )
    ).json()["total"] == 1

    rule_patch = await ctx.client.patch(
        f"/api/v1/admin/materials/verification-rules/{rule_id}",
        json={
            "is_active": False,
            "expression": "x**2 - 5*x + 6",
            "config": {"requires_all_roots": True, "tolerance": 1e-6},
            "description": "Обновлённое описание правила.",
        },
        headers=ah,
    )
    assert rule_patch.status_code == 200, rule_patch.text
    rp = rule_patch.json()
    assert rp["is_active"] is False
    assert rp["config"]["tolerance"] == 1e-6
    assert rp["description"] == "Обновлённое описание правила."
    assert rp["code"] == "oge-quadratic-roots:equation"
    rule_audit = await db_scalars(
        ctx, select(AdminAuditLog).where(AdminAuditLog.action == "verification_rule.update")
    )
    assert len(rule_audit) == 1 and "is_active" in rule_audit[0].details["changes"]

    for body in (
        {"code": "hacked"},
        {"task_id": str(uuid.uuid4())},
        {"rule_type": "evil"},
        {"source": "evil"},
        {"is_active": None},
        {},
    ):
        bad = await ctx.client.patch(
            f"/api/v1/admin/materials/verification-rules/{rule_id}", json=body, headers=ah
        )
        assert bad.status_code == 422, (body, bad.text)
    assert (
        await ctx.client.patch(
            f"/api/v1/admin/materials/verification-rules/{uuid.uuid4()}", json={"is_active": True}, headers=ah
        )
    ).status_code == 404

    # --- skills read-only ---
    skills = await ctx.client.get("/api/v1/admin/materials/skills", headers=ah)
    assert skills.status_code == 200, skills.text
    assert skills.json()["total"] == 2
    by_code = {s["code"]: s for s in skills.json()["items"]}
    skill_item = by_code["oge_quadratic_roots_tasks"]
    assert skill_item["prerequisites"][0]["code"] == "oge_linear_equations"
    assert skill_item["prerequisites"][0]["strength"] == "required"
    assert skill_item["tasks"][0]["slug"] == "oge-quadratic-roots"
    assert skill_item["tasks"][0]["is_primary"] is True
    assert (
        await ctx.client.patch(f"/api/v1/admin/materials/skills/{skill_id}", json={"title": "X"}, headers=ah)
    ).status_code in {404, 405}

    # --- CSV заданий ---
    csv = await ctx.client.get("/api/v1/admin/materials/tasks/export", headers=ah)
    assert csv.status_code == 200
    assert csv.content.startswith(b"\xef\xbb\xbf")
    text = csv.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("id;")
    assert "oge-quadratic-roots" in text

    # --- verification result + manual review ---
    async with ctx.factory() as session:
        result = VerificationResult(
            user_id=user_id,
            task_id=task_id,
            answer_text="2;3",
            is_correct=False,
            confidence=0.55,
            verification_method="ai_review",
            verification_level=4,
            reference_answer="2;3",
            explanation="AI evaluator посчитал ответ неверным.",
            warnings=[{"code": "conflict"}],
            dimensions={
                "answer_correctness": {"is_correct": False, "confidence": 0.55, "method": "ai_review", "label": "Оценено ИИ"},
                "explanation_quality": {"status": "not_assessed", "confidence": None, "method": "reference_answer", "note": ""},
                "criteria_compliance": {"status": "not_applicable", "criteria": None, "note": ""},
            },
            requires_manual_review=True,
            status="needs_review",
        )
        session.add(result)
        await session.commit()
        result_id = result.id

    vlist = await ctx.client.get(
        "/api/v1/admin/verification/results", params={"needs_review": "true"}, headers=ah
    )
    assert vlist.status_code == 200, vlist.text
    assert vlist.json()["total"] == 1
    vi = vlist.json()["items"][0]
    assert vi["answer_text"] == "2;3" and vi["requires_manual_review"] is True
    assert vi["user"]["email"] == "verif@example.test"
    assert vi["task_slug"] == "oge-quadratic-roots"
    assert vi["dimensions"]["answer_correctness"]["method"] == "ai_review"

    review = await ctx.client.post(
        f"/api/v1/admin/verification/results/{result_id}/review",
        json={"is_correct": True, "note": "Эталон 2;3 подтверждён, оба корня верны."},
        headers=ah,
    )
    assert review.status_code == 200, review.text
    reviewed = review.json()
    assert reviewed["is_correct"] is True
    assert reviewed["verification_method"] == "manual_review"
    assert reviewed["verification_level"] == 5
    assert reviewed["confidence"] == 1.0
    assert reviewed["status"] in {"overridden", "confirmed"}
    assert reviewed["requires_manual_review"] is False
    assert reviewed["reviewed_by_admin_id"] == str(admin.id)
    assert reviewed["reviewed_at"] is not None
    assert reviewed["review_note"] == "Эталон 2;3 подтверждён, оба корня верны."
    assert reviewed["dimensions"]["answer_correctness"]["is_correct"] is True
    assert reviewed["dimensions"]["answer_correctness"]["method"] == "manual_review"
    assert reviewed["dimensions"]["answer_correctness"]["confidence"] == 1.0
    # Остальные измерения сохранены.
    assert reviewed["dimensions"]["criteria_compliance"]["status"] == "not_applicable"

    db_result = await db_scalar(ctx, select(VerificationResult).where(VerificationResult.id == result_id))
    assert db_result.verification_method == "manual_review" and db_result.confidence == 1.0
    assert db_result.reviewed_by_admin_id == admin.id

    manual_events = await db_scalars(
        ctx, select(AiQualityEvent).where(AiQualityEvent.event_type == "manual_review")
    )
    assert len(manual_events) == 1
    assert manual_events[0].details.get("result_id") == str(result_id) or manual_events[0].details.get("source") in {"admin_manual_review", "manual_review"}
    assert manual_events[0].status == "open"

    review_audit = await db_scalars(
        ctx, select(AdminAuditLog).where(AdminAuditLog.action == "verification.manual_review")
    )
    assert len(review_audit) == 1
    assert review_audit[0].entity_id == str(result_id)
    assert review_audit[0].details["is_correct"] is True

    # После ревью needs_review=true больше не возвращает результат.
    after = await ctx.client.get(
        "/api/v1/admin/verification/results", params={"needs_review": "true"}, headers=ah
    )
    assert after.json()["total"] == 0
    by_new_status = await ctx.client.get(
        "/api/v1/admin/verification/results", params={"status": "overridden"}, headers=ah
    )
    assert by_new_status.json()["total"] == 1
    assert (
        await ctx.client.post(
            f"/api/v1/admin/verification/results/{uuid.uuid4()}/review",
            json={"is_correct": False},
            headers=ah,
        )
    ).status_code == 404
    assert (
        await ctx.client.post(
            f"/api/v1/admin/verification/results/{result_id}/review",
            json={"is_correct": "maybe"},
            headers=ah,
        )
    ).status_code == 422


# ===========================================================================
# 10. seed_admin (idempotent, env, validation)
# ===========================================================================
async def test_seed_admin_idempotent_and_validated(ctx, monkeypatch):
    from scripts import seed_admin as seed_module

    # Без ADMIN_* — не создаёт и возвращает None. Пустые env-переменные
    # перекрывают возможные ADMIN_* в локальном .env (он gitignored).
    monkeypatch.setenv("ADMIN_EMAIL", "")
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    async with ctx.factory() as session:
        result = await seed_module.seed_admin(session)
    assert result is None
    assert await db_scalar(ctx, select(func.count()).select_from(AdminUser)) == 0

    monkeypatch.setenv("ADMIN_EMAIL", "Root@Example.Test")
    monkeypatch.setenv("ADMIN_PASSWORD", "VeryStrongPassword123!")
    monkeypatch.setenv("ADMIN_NAME", "Главный админ")

    async with ctx.factory() as session:
        first = await seed_module.seed_admin(session)
        assert first is not None
        assert first.email == "root@example.test"
        assert first.role == "superadmin"
        assert first.display_name == "Главный админ"
        assert verify_password("VeryStrongPassword123!", first.password_hash)
        first_id = first.id
        await session.commit()

    # Повторный запуск не дублирует; пароль/имя обновляются из env.
    monkeypatch.setenv("ADMIN_NAME", "Новое имя")
    monkeypatch.setenv("ADMIN_PASSWORD", "AnotherStrongPassword456!")
    async with ctx.factory() as session:
        second = await seed_module.seed_admin(session)
        assert second is not None and second.id == first_id
        await session.commit()
    count = await db_scalar(ctx, select(func.count()).select_from(AdminUser))
    assert count == 1
    admin = await db_scalar(ctx, select(AdminUser).where(AdminUser.id == first_id))
    assert admin.display_name == "Новое имя"
    assert verify_password("AnotherStrongPassword456!", admin.password_hash)

    # Короткий пароль → ValueError, admin не создаётся.
    monkeypatch.setenv("ADMIN_EMAIL", "weak@example.test")
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    async with ctx.factory() as session:
        with pytest.raises(ValueError):
            await seed_module.seed_admin(session)
    assert (
        await db_scalar(ctx, select(func.count()).select_from(AdminUser)) == 1
    )

    # Некорректный email → ValueError.
    monkeypatch.setenv("ADMIN_EMAIL", "not-an-email")
    monkeypatch.setenv("ADMIN_PASSWORD", "VeryStrongPassword123!")
    async with ctx.factory() as session:
        with pytest.raises(ValueError):
            await seed_module.seed_admin(session)


# ===========================================================================
# 11. RBAC: роли support / analyst / content_manager / superadmin
# ===========================================================================
async def test_admin_rbac_roles_and_denial_audit(ctx):
    user_id, user_h = await make_user(ctx, "rbac@example.test")
    task_id = await create_task(ctx, slug="oge-rbac-01", statement="Условие задания для проверки RBAC.")
    plan = await make_plan(ctx, "pro", name="Pro RBAC")
    ticket = await create_ticket_via_api(
        ctx,
        user_h,
        category="other",
        subject="Обращение для RBAC",
        message="Проверяем разграничение прав администраторов по ролям.",
    )
    review = (
        await ctx.client.post(
            "/api/v1/reviews", json={"rating": 4, "text": "Отзыв для проверки RBAC."}, headers=user_h
        )
    ).json()
    fb = (
        await ctx.client.post(
            "/api/v1/feedback",
            json={"category": "other", "message": "Фидбек для проверки RBAC-доступа."},
            headers=user_h,
        )
    ).json()
    async with ctx.factory() as session:
        result = VerificationResult(
            user_id=user_id,
            task_id=task_id,
            answer_text="2;3",
            is_correct=False,
            confidence=0.5,
            verification_method="ai_review",
            verification_level=4,
            reference_answer="2;3",
            explanation="",
            dimensions={
                "answer_correctness": {"is_correct": False, "confidence": 0.5, "method": "ai_review", "label": "Оценено ИИ"},
                "explanation_quality": {"status": "not_assessed"},
                "criteria_compliance": {"status": "not_applicable"},
            },
            requires_manual_review=True,
            status="needs_review",
        )
        session.add(result)
        await session.commit()
        result_id = result.id

    support = await make_admin_row(ctx, "support-rbac@example.test", role="support")
    analyst = await make_admin_row(ctx, "analyst-rbac@example.test", role="analyst")
    content = await make_admin_row(ctx, "content-rbac@example.test", role="content_manager")
    superadmin = await make_admin_row(ctx, "root-rbac@example.test", role="superadmin")
    sh = admin_headers(support.id, "support")
    anh = admin_headers(analyst.id, "analyst")
    ch = admin_headers(content.id, "content_manager")
    suh = admin_headers(superadmin.id, "superadmin")

    # /admin/me доступен любой активной роли.
    for headers, expected_email, expected_role in (
        (sh, "support-rbac@example.test", "support"),
        (anh, "analyst-rbac@example.test", "analyst"),
        (ch, "content-rbac@example.test", "content_manager"),
        (suh, "root-rbac@example.test", "superadmin"),
    ):
        me = await ctx.client.get("/api/v1/admin/me", headers=headers)
        assert me.status_code == 200, me.text
        assert me.json()["email"] == expected_email
        assert me.json()["role"] == expected_role

    async def expect_forbidden(client, method, path, headers, body=None):
        response = await getattr(client, method)(
            path, headers=headers, **({"json": body} if body is not None else {})
        )
        assert response.status_code == 403, (method, path, response.status_code, response.text[:300])
        assert response.json()["error"]["code"] == "admin_forbidden"
        return response

    tpath = f"/api/v1/admin/tickets/{ticket['id']}"
    rpath = f"/api/v1/admin/reviews/{review['id']}"
    fpath = f"/api/v1/admin/feedback/{fb['id']}"
    vpath = f"/api/v1/admin/verification/results/{result_id}/review"

    # --- support: свои разделы ---
    assert (await ctx.client.get("/api/v1/admin/tickets", headers=sh)).status_code == 200
    reply = await ctx.client.post(tpath + "/messages", json={"message": "Ответ поддержки в рамках RBAC."}, headers=sh)
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "waiting_user"
    assert (await ctx.client.patch(rpath, json={"status": "hidden", "moderation_note": "RBAC"}, headers=sh)).status_code == 200
    assert (await ctx.client.patch(fpath, json={"status": "reviewed"}, headers=sh)).status_code == 200
    assert (await ctx.client.get("/api/v1/admin/ai-reports", headers=sh)).status_code == 200
    assert (await ctx.client.get("/api/v1/admin/quality-events", headers=sh)).status_code == 200
    # support не имеет доступа к аналитике, тарифам, подпискам, материалам, верификации и аудиту.
    await expect_forbidden(ctx.client, "get", "/api/v1/admin/analytics/overview", sh)
    await expect_forbidden(ctx.client, "get", "/api/v1/admin/analytics/economics", sh)
    await expect_forbidden(ctx.client, "get", "/api/v1/admin/plans", sh)
    await expect_forbidden(ctx.client, "patch", "/api/v1/admin/plans/pro", sh, {"name": "Hacked by support"})
    await expect_forbidden(ctx.client, "get", "/api/v1/admin/subscriptions", sh)
    await expect_forbidden(ctx.client, "post", f"/api/v1/admin/subscriptions/{uuid.uuid4()}/cancel", sh, {})
    await expect_forbidden(ctx.client, "post", "/api/v1/admin/billing/reconcile", sh, {})
    await expect_forbidden(ctx.client, "get", "/api/v1/admin/materials/tasks", sh)
    await expect_forbidden(ctx.client, "get", "/api/v1/admin/verification/results", sh)
    await expect_forbidden(ctx.client, "post", vpath, sh, {"is_correct": True, "note": "нельзя"})
    await expect_forbidden(ctx.client, "get", "/api/v1/admin/audit-logs", sh)

    # --- analyst: только чтение аналитики/экспорта, подписок, аудита ---
    assert (await ctx.client.get("/api/v1/admin/analytics/overview", headers=anh)).status_code == 200
    assert (await ctx.client.get("/api/v1/admin/analytics/economics", params={"days": 7}, headers=anh)).status_code == 200
    users_csv = await ctx.client.get("/api/v1/admin/analytics/export", params={"dataset": "users"}, headers=anh)
    assert users_csv.status_code == 200 and "rbac@example.test" in users_csv.text
    assert (await ctx.client.get("/api/v1/admin/subscriptions", headers=anh)).status_code == 200
    assert (await ctx.client.get("/api/v1/admin/audit-logs", headers=anh)).status_code == 200
    # analyst не читает операционные разделы и не мутирует.
    for path in (
        "/api/v1/admin/tickets",
        "/api/v1/admin/reviews",
        "/api/v1/admin/feedback",
        "/api/v1/admin/ai-reports",
        "/api/v1/admin/quality-events",
        "/api/v1/admin/plans",
        "/api/v1/admin/materials/tasks",
        "/api/v1/admin/materials/verification-rules",
        "/api/v1/admin/materials/skills",
        "/api/v1/admin/verification/results",
    ):
        await expect_forbidden(ctx.client, "get", path, anh)
    await expect_forbidden(ctx.client, "patch", tpath, anh, {"status": "closed"})
    await expect_forbidden(ctx.client, "post", tpath + "/messages", anh, {"message": "Нельзя"})
    await expect_forbidden(ctx.client, "patch", rpath, anh, {"status": "published"})
    await expect_forbidden(ctx.client, "patch", fpath, anh, {"status": "archived"})
    await expect_forbidden(ctx.client, "patch", "/api/v1/admin/plans/pro", anh, {"name": "Hacked by analyst"})
    await expect_forbidden(ctx.client, "post", f"/api/v1/admin/subscriptions/{uuid.uuid4()}/cancel", anh, {})
    await expect_forbidden(ctx.client, "post", "/api/v1/admin/billing/reconcile", anh, {})
    await expect_forbidden(ctx.client, "post", vpath, anh, {"is_correct": True, "note": "нельзя"})
    # Отказ не применил мутацию.
    ticket_row = await db_scalar(ctx, select(SupportTicket).where(SupportTicket.id == uuid.UUID(ticket["id"])))
    assert ticket_row.status == "waiting_user"
    plan_row = await db_scalar(ctx, select(SubscriptionPlan).where(SubscriptionPlan.code == "pro"))
    assert plan_row.name == "Pro RBAC"

    # --- content_manager: материалы + ручная верификация ---
    assert (await ctx.client.get("/api/v1/admin/materials/tasks", headers=ch)).status_code == 200
    assert (await ctx.client.get(f"/api/v1/admin/materials/tasks/{task_id}", headers=ch)).status_code == 200
    assert (await ctx.client.get("/api/v1/admin/materials/verification-rules", headers=ch)).status_code == 200
    assert (await ctx.client.get("/api/v1/admin/materials/skills", headers=ch)).status_code == 200
    patch_task = await ctx.client.patch(
        f"/api/v1/admin/materials/tasks/{task_id}", json={"is_verified": False}, headers=ch
    )
    assert patch_task.status_code == 200, patch_task.text
    assert patch_task.json()["is_verified"] is False
    assert (await ctx.client.get("/api/v1/admin/verification/results", headers=ch)).status_code == 200
    review_result = await ctx.client.post(
        vpath, json={"is_correct": True, "note": "Эксперт подтвердил ответ."}, headers=ch
    )
    assert review_result.status_code == 200, review_result.text
    assert review_result.json()["verification_method"] == "manual_review"
    # content_manager не имеет доступа к поддержке, биллингу, аналитике и аудиту.
    for path in (
        "/api/v1/admin/tickets",
        "/api/v1/admin/reviews",
        "/api/v1/admin/feedback",
        "/api/v1/admin/ai-reports",
        "/api/v1/admin/quality-events",
        "/api/v1/admin/analytics/overview",
        "/api/v1/admin/plans",
        "/api/v1/admin/subscriptions",
        "/api/v1/admin/audit-logs",
    ):
        await expect_forbidden(ctx.client, "get", path, ch)
    await expect_forbidden(ctx.client, "patch", tpath, ch, {"status": "closed"})
    await expect_forbidden(ctx.client, "patch", rpath, ch, {"status": "hidden"})
    await expect_forbidden(ctx.client, "patch", fpath, ch, {"status": "archived"})
    await expect_forbidden(ctx.client, "post", "/api/v1/admin/billing/reconcile", ch, {})
    # Отказ не применил мутацию: фидбек остался reviewed (его менял support).
    fb_row = await db_scalar(ctx, select(Feedback).where(Feedback.id == uuid.UUID(fb["id"])))
    assert fb_row.status == "reviewed"

    # --- superadmin: все разделы (чтение) ---
    for path in (
        "/api/v1/admin/tickets",
        "/api/v1/admin/reviews",
        "/api/v1/admin/feedback",
        "/api/v1/admin/ai-reports",
        "/api/v1/admin/quality-events",
        "/api/v1/admin/analytics/overview",
        "/api/v1/admin/analytics/economics",
        "/api/v1/admin/plans",
        "/api/v1/admin/subscriptions",
        "/api/v1/admin/materials/tasks",
        "/api/v1/admin/materials/verification-rules",
        "/api/v1/admin/materials/skills",
        "/api/v1/admin/verification/results",
        "/api/v1/admin/audit-logs",
    ):
        response = await ctx.client.get(path, headers=suh)
        assert response.status_code == 200, (path, response.status_code, response.text[:200])

    # --- отказы зааудированы ---
    denied = await db_scalars(
        ctx, select(AdminAuditLog).where(AdminAuditLog.action == "admin.access_denied")
    )
    assert len(denied) >= 20
    denied_roles = {row.details.get("role") for row in denied if row.details}
    assert {"support", "analyst", "content_manager"}.issubset(denied_roles)
    assert all(row.entity_type == "admin_endpoint" for row in denied)
    assert any(row.details.get("method") == "PATCH" for row in denied if row.details)
    # Через API аудит-лог виден analyst (и superadmin), но не support.
    audit_api = await ctx.client.get(
        "/api/v1/admin/audit-logs", params={"action": "admin.access_denied", "limit": 200}, headers=anh
    )
    assert audit_api.status_code == 200
    assert audit_api.json()["total"] >= 20
    assert any(item["details"].get("role") == "analyst" for item in audit_api.json()["items"])
    # Записи об отказах не содержат токенов/паролей.
    assert "Bearer " not in audit_api.text and "password" not in audit_api.text.lower()


# ===========================================================================
# 12. Admin SPA served at /admin (no external assets, CSP, redirect)
# ===========================================================================
async def test_admin_spa_is_served(ctx):
    root = await ctx.client.get("/admin", follow_redirects=False)
    assert root.status_code in {307, 308}
    assert root.headers["location"].endswith("/admin/")

    page = await ctx.client.get("/admin/")
    assert page.status_code == 200, page.text
    assert "text/html" in page.headers["content-type"]
    html = page.text
    assert "ЭкзамТьютор" in html and "admin" in html.lower()
    assert "/admin/assets/app.js" in html and "/admin/assets/styles.css" in html
    # Никаких внешних CDN/скриптов.
    assert "https://" not in html and "http://" not in html
    assert "onclick=" not in html.lower()
    csp = page.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "'unsafe-inline'" not in csp

    js = await ctx.client.get("/admin/assets/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert "/api/v1/admin" in js.text or "/api/v1/admin" in js.text
    assert len(js.text) > 2000
    css = await ctx.client.get("/admin/assets/styles.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert len(css.text) > 1000

    # Path traversal и неизвестные ассеты → 404.
    for bad in (
        "/admin/assets/../app/main.py",
        "/admin/assets/%2e%2e/app/main.py",
        "/admin/assets/..%2fapp%2fmain.py",
        "/admin/assets/nope.js",
    ):
        response = await ctx.client.get(bad)
        assert response.status_code == 404, (bad, response.status_code)
