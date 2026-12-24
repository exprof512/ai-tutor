"""Схема Extension v2: таблицы, CHECK/UNIQUE-ограничения, роли, миграция, seed-хук.

Тесты самодостаточны: используют in-memory SQLite (aiosqlite) и временную БД
для проверки Alembic-миграции. Живая БД (PostgreSQL/порт 57445) не затрагивается.
"""

from __future__ import annotations

import sqlite3
import shutil
import sys
import uuid
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.db import seed as seed_module
from app.db.base import Base, utcnow
from app.db.seed import SeedReport, _seed_optional_extensions
from app.models import (
    AiUsageLog,
    AppReview,
    BillingEvent,
    DiagnosticQuestionHistory,
    DiagnosticSession,
    FamilyLinkEvent,
    Feedback,
    ParentStudentLink,
    ParentalPermission,
    Payment,
    QuestionCalibration,
    SkillDependency,
    SkillMastery,
    SkillMasteryHistory,
    SkillNode,
    Subscription,
    SubscriptionPlan,
    Task,
    TaskSkillLink,
    Topic,
    TutorMessage,
    TutorSession,
    User,
)
from app.models.extension import __all__ as EXTENSION_ALL

BACKEND_DIR = Path(__file__).resolve().parents[1]

# 30 новых таблиц Extension v2 (docs/EXTENSION_SPEC.md §2).
NEW_TABLES = {
    "admin_audit_logs",
    "admin_users",
    "ai_error_reports",
    "ai_quality_events",
    "app_reviews",
    "billing_events",
    "diagnostic_question_history",
    "family_groups",
    "family_link_events",
    "family_members",
    "feedback",
    "notifications",
    "parent_student_links",
    "parental_permissions",
    "payments",
    "question_calibrations",
    "skill_dependencies",
    "skill_mastery",
    "skill_mastery_history",
    "skill_nodes",
    "subscription_plans",
    "subscriptions",
    "support_attachments",
    "support_messages",
    "support_tickets",
    "task_skill_links",
    "usage_counters",
    "user_entitlements",
    "verification_results",
    "verification_rules",
}

EXTENSION_COLUMNS = {
    "tutor_sessions": {"duration_ms", "last_activity_at", "verification_status"},
    "tutor_messages": {
        "provider",
        "model",
        "prompt_version",
        "prompt_tokens",
        "completion_tokens",
        "cost_usd",
        "response_time_ms",
        "verification",
    },
        "task_attempts": {"verification_method", "verification_confidence", "duration_ms", "reasoning"},
    "diagnostic_sessions": {"stop_reason", "confidence"},
}


@pytest_asyncio.fixture
async def engine():
    """In-memory SQLite со всеми таблицами (StaticPool — одно соединение)."""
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


def _maker(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


async def _add_user(session, *, role: str = "student", email: str | None = None) -> User:
    user = User(
        email=email or f"{uuid.uuid4().hex[:12]}@test.local",
        password_hash="not-a-real-hash",
        display_name="Test User",
        role=role,
    )
    session.add(user)
    await session.flush()
    return user


async def _expect_integrity_error(engine, *objects) -> None:
    """Вставить объекты в отдельной сессии и ожидать IntegrityError на commit."""
    async with _maker(engine)() as session:
        for obj in objects:
            session.add(obj)
        with pytest.raises(IntegrityError):
            await session.commit()


def _new_task(topic_id: int) -> Task:
    return Task(
        id=uuid.uuid4(),
        slug=f"test-task-{uuid.uuid4().hex[:12]}",
        exam_type="oge",
        subject_code="math",
        topic_id=topic_id,
        exam_number=1,
        difficulty=2,
        task_type="short_answer",
        answer_format="integer",
        statement="Сколько будет 1 + 1?",
    )


# ---------------------------------------------------------------------------
# Метаданные / таблицы / колонки
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_metadata_contains_all_extension_tables_and_columns(engine):
    async with engine.connect() as conn:
        tables = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
        extra_columns = {}
        for table, expected in EXTENSION_COLUMNS.items():
            columns = await conn.run_sync(
                lambda c, t=table: {col["name"] for col in inspect(c).get_columns(t)}
            )
            extra_columns[table] = expected - columns
        user_checks = await conn.run_sync(lambda c: inspect(c).get_check_constraints("users"))

    assert all(not missing for missing in extra_columns.values()), extra_columns
    assert NEW_TABLES <= tables
    # Все модели из Base.metadata реально созданы (52 таблицы: 22 MVP + 30 новых).
    assert set(Base.metadata.tables) <= tables
    assert len(Base.metadata.tables) == 52
    assert len(EXTENSION_ALL) == 30
    assert any("'parent'" in check["sqltext"] for check in user_checks)
    assert all(
        check["sqltext"] != "role IN ('student', 'admin')" for check in user_checks
    )


# ---------------------------------------------------------------------------
# Роли пользователей
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_user_role_check_allows_parent_and_admin(engine):
    async with _maker(engine)() as session:
        parent = await _add_user(session, role="parent")
        admin = await _add_user(session, role="admin")
        student = await _add_user(session, role="student")
        await session.commit()
        assert (parent.role, admin.role, student.role) == ("parent", "admin", "student")

    async with _maker(engine)() as session:
        roles = set((await session.scalars(select(User.role))).all())
        assert roles == {"parent", "admin", "student"}

    for invalid_role in ("teacher", "superadmin", "child"):
        await _expect_integrity_error(
            engine,
            User(
                email=f"{uuid.uuid4().hex[:10]}@test.local",
                password_hash="x",
                display_name="Bad role",
                role=invalid_role,
            ),
        )


# ---------------------------------------------------------------------------
# Семья
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_parent_student_link_constraints_and_relink(engine):
    maker = _maker(engine)
    async with maker() as session:
        parent = await _add_user(session, role="parent")
        other_parent = await _add_user(session, role="parent")
        student = await _add_user(session, role="student")
        link = ParentStudentLink(
            parent_user_id=parent.id,
            student_user_id=student.id,
            status="active",
            accepted_at=utcnow(),
            student_consent_accepted_at=utcnow(),
            student_consent_version="2026-12-23",
        )
        session.add(link)
        await session.flush()
        session.add(ParentalPermission(link_id=link.id))
        session.add(
            FamilyLinkEvent(link_id=link.id, actor_user_id=student.id, event="accepted", details={"v": 1})
        )
        await session.commit()
        link_id = link.id
        parent_id = parent.id
        other_parent_id = other_parent.id
        student_id = student.id

    # Активная/ожидающая пара (parent, student) уникальна (частичный индекс).
    await _expect_integrity_error(
        engine,
        ParentStudentLink(parent_user_id=parent_id, student_user_id=student_id),
    )
    await _expect_integrity_error(
        engine,
        ParentStudentLink(
            parent_user_id=parent_id, student_user_id=student_id, status="pending_student"
        ),
    )
    # Нельзя связать пользователя с самим собой (CHECK).
    await _expect_integrity_error(
        engine,
        ParentStudentLink(parent_user_id=parent_id, student_user_id=parent_id),
    )
    # Недопустимый статус.
    await _expect_integrity_error(
        engine,
        ParentStudentLink(
            parent_user_id=other_parent_id, student_user_id=student_id, status="archived"
        ),
    )

    async with maker() as session:
        link = await session.get(ParentStudentLink, link_id)
        assert link is not None
        assert link.share_history is True
        assert link.parent_consent_version == "v1"
        assert link.parent_consent_accepted_at is not None
        permissions = await session.scalar(
            select(ParentalPermission).where(ParentalPermission.link_id == link_id)
        )
        assert permissions is not None
        assert permissions.view_progress and permissions.view_diagnostics
        assert permissions.view_plan and permissions.view_tutor_history
        assert permissions.view_statistics and permissions.receive_notifications

        # Другой родитель может ожидать привязки к тому же ученику.
        session.add(
            ParentStudentLink(parent_user_id=other_parent_id, student_user_id=student_id)
        )
        # Отзыв освобождает пару для новой заявки.
        link.status = "revoked"
        link.revoked_at = utcnow()
        link.revoked_by_user_id = student_id
        await session.commit()

    async with maker() as session:
        relink = ParentStudentLink(parent_user_id=parent_id, student_user_id=student_id)
        session.add(relink)
        await session.commit()
        assert relink.status == "pending_student"
        assert relink.id != link_id

        # Первая связь (revoked) и новая заявка сосуществуют.
        count = await session.scalar(
            select(func.count())
            .select_from(ParentStudentLink)
            .where(
                ParentStudentLink.parent_user_id == parent_id,
                ParentStudentLink.student_user_id == student_id,
            )
        )
        assert count == 2


# ---------------------------------------------------------------------------
# Обратная связь / отзывы
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_feedback_and_review_rating_constraints(engine):
    maker = _maker(engine)
    async with maker() as session:
        user = await _add_user(session)
        user_id = user.id
        feedback = Feedback(user_id=user_id, category="bug", message="Не работает кнопка", rating=5)
        review = AppReview(user_id=user_id, rating=1)
        session.add_all([feedback, review])
        await session.commit()
        assert feedback.status == "new"
        assert review.status == "published"
        assert feedback.rating == 5

    invalid_objects = [
        Feedback(user_id=user_id, category="other", message="x", rating=6),
        Feedback(user_id=user_id, category="other", message="x", rating=0),
        Feedback(user_id=user_id, category="unknown", message="x"),
        AppReview(user_id=user_id, rating=0),
        AppReview(user_id=user_id, rating=6),
    ]
    for obj in invalid_objects:
        await _expect_integrity_error(engine, obj)


# ---------------------------------------------------------------------------
# Биллинг
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_billing_defaults_and_partial_uniques(engine):
    maker = _maker(engine)
    async with maker() as session:
        user = await _add_user(session)
        user_id = user.id
        free = SubscriptionPlan(
            code="free",
            name="FREE",
            features={"full_ai_tutor": False},
            limits={"ai_messages_per_day": 15},
        )
        session.add(free)
        await session.flush()
        plan_id = free.id

        subscription = Subscription(
            user_id=user_id,
            plan_id=plan_id,
            status="active",
            billing_period="monthly",
            provider="mock",
            current_period_start=utcnow(),
            current_period_end=utcnow(),
        )
        session.add(subscription)
        await session.flush()
        subscription_id = subscription.id

        payment = Payment(
            user_id=user_id,
            subscription_id=subscription_id,
            provider="mock",
            provider_payment_id="mock-pay-1",
            amount_cents=19900,
            currency="RUB",
        )
        session.add(payment)
        session.add(
            BillingEvent(provider="mock", event_type="payment.succeeded", provider_event_id="evt-1")
        )
        # NULL provider_payment_id / provider_event_id не конфликтуют друг с другом.
        session.add_all(
            [
                Payment(user_id=user_id, provider="manual", amount_cents=0, currency="RUB"),
                Payment(user_id=user_id, provider="manual", amount_cents=0, currency="RUB"),
                BillingEvent(provider="mock", event_type="noop"),
                BillingEvent(provider="mock", event_type="noop"),
            ]
        )
        await session.commit()

        assert free.trial_days == 0
        assert free.currency == "RUB"
        assert free.is_placeholder_pricing is True
        assert free.sort_order == 0
        assert payment.status == "pending"
        assert subscription.cancel_at_period_end is False
        assert subscription.auto_renew is True

    # Недопустимый код тарифа и дубль code.
    await _expect_integrity_error(
        engine, SubscriptionPlan(code="enterprise", name="Enterprise", features={}, limits={})
    )
    await _expect_integrity_error(engine, SubscriptionPlan(code="free", name="FREE dup"))
    # (provider, provider_payment_id) уникален только для не-NULL значений.
    await _expect_integrity_error(
        engine,
        Payment(
            user_id=user_id,
            provider="mock",
            provider_payment_id="mock-pay-1",
            amount_cents=1,
            currency="RUB",
        ),
    )
    # Идемпотентность webhook: (provider, provider_event_id) уникален.
    await _expect_integrity_error(
        engine, BillingEvent(provider="mock", event_type="dup", provider_event_id="evt-1")
    )
    # provider_event_id NULL допускает несколько записей.
    async with maker() as session:
        session.add_all(
            [
                BillingEvent(provider="google_play", event_type="noop"),
                BillingEvent(provider="google_play", event_type="noop"),
            ]
        )
        await session.commit()


# ---------------------------------------------------------------------------
# Skill graph, диагностика, расширенные поля тьютора
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_skill_graph_diagnostic_and_tutor_extensions(engine):
    maker = _maker(engine)
    async with maker() as session:
        user = await _add_user(session)
        user_id = user.id
        topic = Topic(
            code=f"test_topic_{uuid.uuid4().hex[:8]}",
            exam_type="oge",
            subject_code="math",
            title="Тестовая тема",
            description="",
            order_index=0,
        )
        session.add(topic)
        await session.flush()

        domain = SkillNode(code="test_domain", title="Домен", kind="domain")
        skill_a = SkillNode(
            code="test_skill_a", title="Навык A", exam_type="oge", topic_id=topic.id
        )
        skill_b = SkillNode(
            code="test_skill_b", title="Навык B", exam_type="oge", topic_id=topic.id
        )
        session.add_all([domain, skill_a, skill_b])
        await session.flush()
        session.add(SkillDependency(skill_id=skill_b.id, prerequisite_id=skill_a.id))

        task = _new_task(topic.id)
        session.add(task)
        await session.flush()
        session.add(TaskSkillLink(task_id=task.id, skill_id=skill_a.id))
        calibration = QuestionCalibration(task_id=task.id)
        session.add(calibration)
        mastery = SkillMastery(user_id=user_id, skill_id=skill_a.id)
        session.add(mastery)
        session.add(
            SkillMasteryHistory(
                user_id=user_id, skill_id=skill_a.id, mastery=0.6, confidence=0.5, source="diagnostic"
            )
        )

        diagnostic = DiagnosticSession(
            user_id=user_id,
            exam_type="oge",
            subject_code="math",
            time_limit_seconds=900,
            expires_at=utcnow(),
            stop_reason="confidence",
            confidence=0.82,
        )
        session.add(diagnostic)
        await session.flush()
        session.add(
            DiagnosticQuestionHistory(
                session_id=diagnostic.id,
                task_id=task.id,
                skill_id=skill_a.id,
                order_index=0,
                selection_strategy="adaptive",
            )
        )

        tutor_session = TutorSession(user_id=user_id, task_id=task.id)
        session.add(tutor_session)
        await session.flush()
        message = TutorMessage(
            session_id=tutor_session.id,
            role="assistant",
            kind="text",
            content="Проверенный ответ",
            provider="deepseek",
            model="deepseek-chat",
            prompt_version="tutor-v1",
            prompt_tokens=100,
            completion_tokens=50,
            cost_usd=Decimal("0.000123"),
            response_time_ms=800,
            verification={"is_correct": True, "confidence": 0.95, "verification_method": "programmatic"},
        )
        session.add(message)
        await session.commit()

        skill_a_id = skill_a.id
        skill_b_id = skill_b.id
        task_id = task.id
        diagnostic_id = diagnostic.id
        message_id = message.id

        assert domain.exam_type is None
        assert domain.difficulty == 2 and domain.kind == "domain"
        assert skill_a.kind == "skill" and skill_a.difficulty == 2
        assert calibration.difficulty_b == 0.0
        assert calibration.discrimination_a == 1.0
        assert calibration.calibration_version == "elo-v1"
        assert mastery.mastery == 0.5 and mastery.confidence == 0.0
        assert diagnostic.stop_reason == "confidence" and diagnostic.confidence == 0.82
        assert message.cost_usd == Decimal("0.000123")
        assert tutor_session.duration_ms == 0

    async with maker() as session:
        stored_message = await session.get(TutorMessage, message_id)
        assert stored_message is not None
        assert stored_message.verification == {
            "is_correct": True,
            "confidence": 0.95,
            "verification_method": "programmatic",
        }
        assert stored_message.model == "deepseek-chat"
        assert stored_message.cost_usd == Decimal("0.000123")
        stored_session = await session.get(TutorSession, stored_message.session_id)
        assert stored_session is not None and stored_session.duration_ms == 0

    # CHECK skill_id != prerequisite_id и UNIQUE(skill_id, prerequisite_id).
    await _expect_integrity_error(
        engine, SkillDependency(skill_id=skill_a_id, prerequisite_id=skill_a_id)
    )
    await _expect_integrity_error(
        engine, SkillDependency(skill_id=skill_b_id, prerequisite_id=skill_a_id)
    )
    await _expect_integrity_error(engine, TaskSkillLink(task_id=task_id, skill_id=skill_a_id))
    # UNIQUE(user_id, skill_id) и диапазон mastery 0..1.
    await _expect_integrity_error(engine, SkillMastery(user_id=user_id, skill_id=skill_a_id))
    await _expect_integrity_error(
        engine, SkillMastery(user_id=user_id, skill_id=skill_b_id, mastery=1.5)
    )
    # UNIQUE(session_id, task_id).
    await _expect_integrity_error(
        engine,
        DiagnosticQuestionHistory(
            session_id=diagnostic_id,
            task_id=task_id,
            order_index=1,
            selection_strategy="adaptive",
        ),
    )

    async with maker() as session:
        row = await session.get(DiagnosticSession, diagnostic_id)
        row.stop_reason = "not_a_reason"
        with pytest.raises(IntegrityError):
            await session.commit()
    async with maker() as session:
        row = await session.get(DiagnosticSession, diagnostic_id)
        row.stop_reason = "confidence"
        row.confidence = 1.5
        with pytest.raises(IntegrityError):
            await session.commit()


# ---------------------------------------------------------------------------
# AiUsageLog.cost_usd — synonym на estimated_cost_usd (без изменения схемы)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_ai_usage_cost_usd_synonym(engine):
    async with _maker(engine)() as session:
        log = AiUsageLog(
            role="tutor",
            provider="deepseek",
            model="deepseek-chat",
            cost_usd=Decimal("0.001234"),
            latency_ms=120,
        )
        session.add(log)
        await session.commit()
        assert log.cost_usd == Decimal("0.001234")
        assert log.estimated_cost_usd == Decimal("0.001234")

        total = await session.scalar(select(func.coalesce(func.sum(AiUsageLog.cost_usd), 0)))
        assert float(total) == pytest.approx(0.001234)


# ---------------------------------------------------------------------------
# seed_all: изолированный вызов необязательных Extension-сидеров
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_seed_optional_extensions_isolated(engine, monkeypatch):
    ok_module = ModuleType("scripts._seed_ok_probe")
    bad_module = ModuleType("scripts._seed_bad_probe")

    async def seed_ok(db):
        db.add(SubscriptionPlan(code="pro", name="PRO", features={"full_ai_tutor": True}, limits={}))
        await db.flush()
        return {"plans": 1}

    async def seed_bad(db):
        db.add(SubscriptionPlan(code="family", name="FAMILY", features={"family_reports": True}, limits={}))
        await db.flush()
        raise RuntimeError("boom")

    ok_module.seed_ok = seed_ok  # type: ignore[attr-defined]
    bad_module.seed_bad = seed_bad  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, ok_module.__name__, ok_module)
    monkeypatch.setitem(sys.modules, bad_module.__name__, bad_module)
    monkeypatch.setattr(
        seed_module,
        "OPTIONAL_EXTENSION_SEEDERS",
        (
            (ok_module.__name__, ("seed_ok",)),
            (bad_module.__name__, ("seed_bad",)),
            ("scripts._seed_missing_probe", ("seed_missing",)),
        ),
    )

    report = SeedReport()
    async with _maker(engine)() as session:
        await _seed_optional_extensions(session, report)
        await session.commit()
        codes = set((await session.scalars(select(SubscriptionPlan.code))).all())

    # Успешный сидер применён; упавший откатился до savepoint; отсутствующий — warning.
    assert codes == {"pro"}
    assert report.extensions[ok_module.__name__] == {"plans": 1}
    assert bad_module.__name__ not in report.extensions
    assert any("_seed_bad_probe" in warning for warning in report.warnings)
    assert any("_seed_missing_probe" in warning for warning in report.warnings)


# ---------------------------------------------------------------------------
# Alembic-миграция 0002_extension_v2 на временной SQLite (без живой БД)
# ---------------------------------------------------------------------------
def test_migration_0002_upgrade_downgrade_upgrade(monkeypatch):
    # Не используем pytest tmp_path: на Windows в песочнице DSH каталоги,
    # созданные через tempfile.mkdtemp (а им пользуется pytest), могут быть
    # недоступны для последующего листинга. Обычный каталог в backend/.tmp
    # (gitignored) работает и чистится в finally.
    work_dir = BACKEND_DIR / ".tmp" / f"extension_schema_{uuid.uuid4().hex[:10]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    db_path = work_dir / "extension_migration.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))

    def _inspect():
        conn = sqlite3.connect(db_path)
        try:
            version = conn.execute("select version_num from alembic_version").fetchone()[0]
            tables = {row[0] for row in conn.execute("select name from sqlite_master where type='table'")}
            users_sql = conn.execute("select sql from sqlite_master where name='users'").fetchone()[0]
            columns = {
                table: [row[1] for row in conn.execute(f"pragma table_info({table})")]
                for table in EXTENSION_COLUMNS
            }
        finally:
            conn.close()
        return version, tables, users_sql, columns

    try:
        command.upgrade(config, "head")
        version, tables, users_sql, columns = _inspect()
        assert version == "0003_attempt_reasoning"
        assert NEW_TABLES <= tables
        assert len(tables) == 23 + 30  # 22 MVP + 30 новых + alembic_version
        assert "role IN ('student', 'parent', 'admin')" in users_sql
        for table, expected in EXTENSION_COLUMNS.items():
            assert expected <= set(columns[table]), table
        assert "reasoning" in columns["task_attempts"]

        # 0003_attempt_reasoning: колонка reasoning добавляется и обратимо удаляется.
        command.downgrade(config, "0002_extension_v2")
        version, tables, users_sql, columns = _inspect()
        assert version == "0002_extension_v2"
        assert "reasoning" not in columns["task_attempts"]

        command.downgrade(config, "0001")
        version, tables, users_sql, columns = _inspect()
        assert version == "0001"
        assert not (NEW_TABLES & tables)
        assert "notifications" not in tables
        assert "role IN ('student', 'admin')" in users_sql
        assert "role IN ('student', 'parent', 'admin')" not in users_sql
        for table, expected in EXTENSION_COLUMNS.items():
            assert not (expected & set(columns[table])), table

        command.upgrade(config, "head")
        version, tables, _, columns = _inspect()
        assert version == "0003_attempt_reasoning"
        assert NEW_TABLES <= tables
        assert "reasoning" in columns["task_attempts"]
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
