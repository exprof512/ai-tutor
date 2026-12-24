"""Release 1.0: бесплатный режим, отключение платежей, production-валидаторы."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, reset_settings_cache
from app.db.base import Base
from app.db.seed import seed_all
from app.main import create_app
from app.models import Subscription, Task, TaskAttempt, TutorMessage, TutorSession, User
from app.services.tutor.service import TutorService
from app.services.billing import entitlements as ent
from app.services.billing.plans import seed_plans

NOW = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)


def _free_settings(**overrides) -> Settings:
    values = dict(
        app_env="test",
        billing_enabled=False,
        free_ai_messages_per_day=7,
        free_ai_messages_per_month=70,
        free_diagnostics_per_month=3,
        free_catalog_attempts_per_day=11,
        free_max_children=2,
        free_history_days=999,
        free_ai_cost_per_day_usd=0.09,
    )
    values.update(overrides)
    return Settings(**values)


def _prod_settings(**overrides) -> Settings:
    values = dict(
        app_env="production",
        app_version="1.0.0",
        jwt_secret="x" * 48,
        cors_origins="https://ekzamtutor.example",
        deepseek_api_key="test-deepseek-key",
        ai_provider="deepseek",
    )
    values.update(overrides)
    return Settings(**values)


def test_production_defaults_to_free_mode_and_blocks_scripted_ai():
    s = _prod_settings()
    assert s.is_production is True
    assert s.billing_enabled is False
    assert s.app_version == "1.0.0"
    with pytest.raises(ValueError):
        _prod_settings(ai_provider="scripted")
    with pytest.raises(ValueError):
        _prod_settings(jwt_secret="short")
    with pytest.raises(ValueError):
        _prod_settings(cors_origins="*")
    with pytest.raises(ValueError):
        _prod_settings(deepseek_api_key="")


def test_staging_defaults_to_free_mode_and_requires_explicit_secrets():
    s = Settings(
        app_env="staging",
        jwt_secret="s" * 48,
        cors_origins="https://staging.ekzamtutor.example",
        deepseek_api_key="test-deepseek-key",
        ai_provider="deepseek",
    )
    assert s.is_staging is True
    assert s.billing_enabled is False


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
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    async with maker() as session:
        yield session


@pytest.mark.asyncio
async def test_free_mode_ignores_active_paid_subscription_and_applies_release_limits(db, monkeypatch):
    await seed_plans(db, commit=True)
    user = User(
        email="free-mode@example.com",
        password_hash="not-a-real-hash",
        display_name="Ученик",
        role="student",
        is_active=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    # Даже если в БД осталась активная Pro-подписка (например, после старого trial),
    # в бесплатном релизе она не должна давать прав/показываться как тариф.
    pro_plan = (await ent._load_plan_map(db))["pro"]
    db.add(
        Subscription(
            user_id=user.id,
            plan_id=pro_plan.id,
            status="active",
            billing_period="monthly",
            provider="mock",
            current_period_start=NOW - timedelta(days=3),
            current_period_end=NOW + timedelta(days=20),
            auto_renew=True,
        )
    )
    await db.commit()

    settings = _free_settings()
    monkeypatch.setattr(ent, "get_settings", lambda: settings)
    ent_service = ent.EntitlementService(db)
    eff = await ent_service.get_effective_plan(user.id, db=db, now=NOW)
    assert eff.code == "free"
    assert eff.rank == 0
    assert eff.subscription is None
    assert eff.source == "free"
    assert eff.limits["ai_messages_per_day"] == 7
    assert eff.limits["ai_messages_per_month"] == 70
    assert eff.limits["diagnostics_per_month"] == 3
    assert eff.limits["catalog_attempts_per_day"] == 11
    assert eff.limits["max_children"] == 2
    assert eff.limits["history_days"] == 999
    assert eff.limits["ai_cost_per_day_usd"] == 0.09
    assert eff.features["full_ai_tutor"] is True
    assert eff.features["family_reports"] is True
    assert eff.features["all_subjects"] is False
    assert await ent_service.get_active_subscription(user.id, db=db, now=NOW) is None


@pytest.mark.asyncio
async def test_free_mode_is_default_for_paid_subscription_lookup(db, monkeypatch):
    await seed_plans(db, commit=True)
    settings = _free_settings()
    monkeypatch.setattr(ent, "get_settings", lambda: settings)
    assert ent._billing_enabled() is False
    err = ent.quota_exceeded("ai_messages", 7, "day", 7, NOW + timedelta(hours=6))
    assert err.status_code == 402
    assert err.details["upgrade_required"] is False
    assert "Оформите" not in err.message
    assert "обновится" in err.message.lower()
    err2 = ent.cost_limit_reached(ent.Decimal("0.09"), ent.Decimal("0.09"), NOW + timedelta(hours=6))
    assert err2.details["upgrade_required"] is False
    assert "Оформите" not in err2.message
    err3 = ent.history_expired(3, NOW - timedelta(days=4), NOW - timedelta(days=4))
    assert err3.details["upgrade_required"] is False
    assert "подписку" not in err3.message.lower()


@pytest.mark.asyncio
async def test_billing_routes_are_blocked_in_free_mode():
    settings = Settings(
        app_env="test",
        billing_enabled=False,
        jwt_secret="test-only-jwt-secret-not-for-production-0123456789",
        cors_origins="http://localhost:3000",
        ai_provider="scripted",
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for method, path in [
            ("GET", "/api/v1/billing/plans"),
            ("GET", "/api/v1/billing/subscription"),
            ("POST", "/api/v1/billing/checkout"),
            ("POST", "/api/v1/billing/webhooks/google-play"),
            ("GET", "/api/v1/admin/plans"),
            ("POST", "/api/v1/admin/billing/reconcile"),
        ]:
            r = await client.request(method, path, json={})
            assert r.status_code == 403, (method, path, r.status_code, r.text)
            body = r.json()
            assert body["error"]["code"] == "billing_disabled"
            assert "бесплатн" in body["error"]["message"].lower()
        # Health and non-billing endpoints stay available.
        r = await client.get("/healthz")
        assert r.status_code == 200
    reset_settings_cache()


@pytest.mark.asyncio
async def test_billing_checkout_service_rejects_when_disabled(monkeypatch):
    from app.services.billing import service as svc_mod
    from app.services.billing.errors import BillingError

    settings = _free_settings()
    monkeypatch.setattr(svc_mod, "get_settings", lambda: settings)
    svc = svc_mod.BillingService(db=None)  # type: ignore[arg-type]  # guard срабатывает до обращения к БД
    with pytest.raises(BillingError) as exc:
        await svc.checkout(user_id=__import__("uuid").uuid4(), plan_code="pro")
    assert exc.value.code == "billing_disabled"
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_delete_tutor_session_owner_only_and_detaches_attempts(db):
    await seed_all(db, include_rag=False, include_extensions=False, commit=False)
    await db.commit()
    task = await db.scalar(select(Task).limit(1))
    assert task is not None
    owner = User(
        email="delete-owner@example.com",
        password_hash="not-a-real-hash",
        display_name="Владелец",
        role="student",
        is_active=True,
    )
    other = User(
        email="delete-other@example.com",
        password_hash="not-a-real-hash",
        display_name="Другой",
        role="student",
        is_active=True,
    )
    db.add_all([owner, other])
    await db.flush()
    session = TutorSession(user_id=owner.id, task_id=task.id, mode="learning", status="active")
    db.add(session)
    await db.flush()
    db.add(TutorMessage(session_id=session.id, role="assistant", kind="welcome", content="Привет"))
    attempt = TaskAttempt(
        user_id=owner.id,
        task_id=task.id,
        tutor_session_id=session.id,
        answer="x",
        is_correct=False,
        score=0.0,
        source="tutor",
    )
    db.add(attempt)
    await db.commit()
    sid = session.id

    import uuid as _uuid
    from app.core.errors import AppError

    svc = TutorService(db)
    with pytest.raises(AppError) as exc:
        await svc.delete_session(other, sid)
    assert exc.value.code == "tutor_session_not_found"
    # чужая сессия и её сообщения не тронуты
    assert await db.scalar(select(func.count()).select_from(TutorSession).where(TutorSession.id == sid)) == 1
    assert await db.scalar(select(func.count()).select_from(TutorMessage).where(TutorMessage.session_id == sid)) == 1

    await svc.delete_session(owner, sid)
    assert await db.scalar(select(func.count()).select_from(TutorSession).where(TutorSession.id == sid)) == 0
    assert await db.scalar(select(func.count()).select_from(TutorMessage).where(TutorMessage.session_id == sid)) == 0
    remaining = await db.scalar(select(TaskAttempt).where(TaskAttempt.id == attempt.id))
    assert remaining is not None
    assert remaining.tutor_session_id is None
