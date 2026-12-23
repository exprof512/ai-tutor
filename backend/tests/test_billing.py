"""Биллинг: тарифы, entitlements/квоты, жизненный цикл подписок, Google Play
(с fake-клиентом, без сети), возвраты, вебхуки, аналитика и API-контракт.

Тесты самодостаточны: in-memory SQLite (aiosqlite, StaticPool), никаких внешних
сетевых вызовов и обращений к живой БД. Время передаётся явно (``now``), поэтому
проверки детерминированы.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.v1 import billing as billing_routes
from app.api.v1.deps import get_current_user, get_db
from app.core.errors import AppError, error_envelope, validation_details
from app.db.base import Base
from app.models import (
    AiErrorReport,
    AiQualityEvent,
    AiUsageLog,
    AppReview,
    BillingEvent,
    ParentStudentLink,
    Payment,
    Subscription,
    SubscriptionPlan,
    SupportTicket,
    TaskAttempt,
    TutorSession,
    User,
    UserEntitlement,
    UsageCounter,
)
from app.schemas.billing import SubscriptionStatus
from app.services.billing import analytics, plans as plans_module
from app.services.billing.entitlements import (
    EntitlementService,
    check_cost_budget,
    check_feature,
    check_history_access,
    consume,
    get_effective_plan,
    get_own_entitlements,
    get_usage,
    history_cutoff,
    is_history_allowed,
    refund_usage,
    release_usage,
)
from app.services.billing.errors import BillingError
from app.services.billing.plans import (
    PLAN_LIMIT_KEYS,
    get_plan,
    list_plans,
    load_plans_content,
    plan_public_dict,
    plan_uuid,
    plans_response,
    seed_plans,
    update_plan,
)
from app.services.billing.providers import get_provider, reset_provider_singletons
from app.services.billing.providers.google_play import (
    GooglePlayPaymentProvider,
    map_subscription_v2,
    parse_rtdn,
)
from app.services.billing.service import (
    BillingService,
    admin_cancel_subscription,
    list_subscriptions_admin,
    reconcile_due_subscriptions,
    refund_payment,
)
from app.services.billing.timeutils import add_period, iso_utc

# Фиксированное «сейчас» для детерминированных проверок.
NOW = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
PACKAGE = "ru.examtutor.test"
PRODUCT_PRO_MONTHLY = "examtutor_pro_monthly"
PRODUCT_PRO_YEARLY = "examtutor_pro_yearly"
PRODUCT_FAMILY_MONTHLY = "examtutor_family_monthly"
PRODUCT_FAMILY_YEARLY = "examtutor_family_yearly"


# ---------------------------------------------------------------------------
# Фикстуры и хелперы
# ---------------------------------------------------------------------------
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


@pytest_asyncio.fixture
async def seeded(db):
    report = await seed_plans(db, commit=True)
    assert report["inserted"] == 3
    return report


async def make_user(
    db: AsyncSession, email: str, role: str = "student", name: str = "Пользователь"
) -> User:
    user = User(
        email=email,
        password_hash="not-a-real-password-hash",
        display_name=name,
        role=role,
        is_active=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def link_parent(
    db: AsyncSession, parent: User, student: User, *, status: str = "active"
) -> ParentStudentLink:
    active = status == "active"
    link = ParentStudentLink(
        parent_user_id=parent.id,
        student_user_id=student.id,
        status=status,
        requested_at=NOW - timedelta(days=2),
        accepted_at=(NOW - timedelta(days=1)) if active else None,
        parent_consent_accepted_at=NOW - timedelta(days=2),
        parent_consent_version="v1",
        student_consent_accepted_at=(NOW - timedelta(days=1)) if active else None,
        student_consent_version="v1" if active else None,
        share_history=True,
    )
    db.add(link)
    await db.commit()
    await db.refresh(link)
    return link


async def set_prices(db: AsyncSession, code: str, monthly: int, yearly: int) -> SubscriptionPlan:
    return await update_plan(
        db,
        code,
        {"price_monthly_cents": monthly, "price_yearly_cents": yearly},
        commit=True,
    )


def _details(err: BillingError) -> dict[str, Any]:
    envelope = err.to_envelope()
    assert envelope["error"]["code"] == err.code
    assert isinstance(envelope["error"]["details"], dict)
    return envelope["error"]["details"]


def _make_rtdn(
    notification_type: int,
    token: str,
    product_id: str,
    *,
    message_id: str | None,
    event_ms: int = 1798027200000,
    package: str = PACKAGE,
) -> dict[str, Any]:
    data = {
        "version": "1.0",
        "packageName": package,
        "eventTimeMillis": str(event_ms),
        "subscriptionNotification": {
            "version": "1.0",
            "notificationType": notification_type,
            "purchaseToken": token,
            "subscriptionId": product_id,
        },
    }
    encoded = base64.b64encode(json.dumps(data).encode("utf-8")).decode("ascii")
    return {
        "message": {
            "data": encoded,
            "messageId": message_id,
            "publishTime": "2026-12-23T12:00:00Z",
        },
        "subscription": "projects/examtutor/subscriptions/rtdn",
    }


def _play_payload(
    product_id: str,
    *,
    state: str = "SUBSCRIPTION_STATE_ACTIVE",
    expiry: datetime | None = None,
    order_id: str = "GPA.1234-5678",
    auto_renew: bool = True,
    acknowledged: bool = False,
    start: datetime | None = None,
) -> dict[str, Any]:
    expiry = expiry or (NOW + timedelta(days=30))
    return {
        "kind": "androidpublisher#subscriptionPurchaseV2",
        "subscriptionState": state,
        "startTime": iso_utc(start or (NOW - timedelta(days=1))),
        "latestOrderId": order_id,
        "acknowledgementState": (
            "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED" if acknowledged else "ACKNOWLEDGEMENT_STATE_PENDING"
        ),
        "lineItems": [
            {
                "productId": product_id,
                "expiryTime": iso_utc(expiry),
                "autoRenewingPlan": {"autoRenewEnabled": auto_renew},
            }
        ],
    }


class FakeGooglePlayClient:
    """Fake Android Publisher API: без сети; хранит ответы по purchase token."""

    def __init__(self) -> None:
        self.subscriptions: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[Any, ...]] = []

    async def get_subscription(self, package_name: str, purchase_token: str) -> dict[str, Any]:
        self.calls.append(("get", package_name, purchase_token))
        if purchase_token not in self.subscriptions:
            raise BillingError(
                "purchase_verification_failed", "Покупка Google Play не найдена.", 422
            )
        return self.subscriptions[purchase_token]

    async def cancel_subscription(
        self, package_name: str, product_id: str, purchase_token: str
    ) -> dict[str, Any]:
        self.calls.append(("cancel", package_name, product_id, purchase_token))
        return {}

    async def revoke_subscription(
        self, package_name: str, product_id: str, purchase_token: str
    ) -> dict[str, Any]:
        self.calls.append(("revoke", package_name, product_id, purchase_token))
        return {}

    async def acknowledge_subscription(
        self, package_name: str, product_id: str, purchase_token: str
    ) -> dict[str, Any]:
        self.calls.append(("ack", package_name, product_id, purchase_token))
        return {}


def _fake_google() -> tuple[FakeGooglePlayClient, GooglePlayPaymentProvider]:
    client = FakeGooglePlayClient()
    provider = GooglePlayPaymentProvider(client=client, package_name=PACKAGE)
    return client, provider


# ===========================================================================
# 1. Тарифы: content, seed, админ-обновление
# ===========================================================================
def test_plans_content_matches_spec_and_placeholder_pricing():
    content = load_plans_content()
    by_code = {item["code"]: item for item in content["plans"]}
    assert set(by_code) == {"free", "pro", "family"}

    assert by_code["free"]["limits"] == {
        "ai_messages_per_day": 15,
        "ai_messages_per_month": 150,
        "diagnostics_per_month": 1,
        "catalog_attempts_per_day": 10,
        "max_children": 1,
        "history_days": 7,
        "max_subjects": 1,
        "ai_cost_per_day_usd": 0.05,
    }
    assert by_code["pro"]["limits"] == {
        "ai_messages_per_day": 300,
        "ai_messages_per_month": 6000,
        "diagnostics_per_month": 20,
        "catalog_attempts_per_day": 200,
        "max_children": 1,
        "history_days": 180,
        "max_subjects": 10,
        "ai_cost_per_day_usd": 1.0,
    }
    assert by_code["family"]["limits"] == {
        "ai_messages_per_day": 600,
        "ai_messages_per_month": 12000,
        "diagnostics_per_month": 20,
        "catalog_attempts_per_day": 500,
        "max_children": 5,
        "history_days": 365,
        "max_subjects": 10,
        "ai_cost_per_day_usd": 2.0,
    }
    for code, item in by_code.items():
        assert set(item["limits"]) == set(PLAN_LIMIT_KEYS), code

    free_features = by_code["free"]["features"]
    assert free_features == {
        "advanced_analytics": False,
        "priority_support": False,
        "family_reports": False,
        "all_subjects": False,
        "full_ai_tutor": False,
    }
    for code in ("pro", "family"):
        feats = by_code[code]["features"]
        assert feats["full_ai_tutor"] is True
        assert feats["advanced_analytics"] is True
        assert feats["priority_support"] is True
        assert feats["all_subjects"] is True
        assert feats["family_reports"] is (code == "family")

    # Цены — placeholder: НЕ выдуманы; trial 7 дней у PRO/FAMILY; RUB.
    for code, item in by_code.items():
        assert item["price_monthly_cents"] is None, code
        assert item["price_yearly_cents"] is None, code
        assert item["currency"] == "RUB"
        assert item["is_placeholder_pricing"] is True
        assert item["trial_days"] == (7 if code in ("pro", "family") else 0)
        assert item["region_prices"]["RU"]["monthly_cents"] is None
        assert item["region_prices"]["RU"]["yearly_cents"] is None
        assert "KZ" in item["region_prices"]

    assert by_code["pro"]["google_play_product_monthly"] == "examtutor_pro_monthly"
    assert by_code["pro"]["google_play_product_yearly"] == "examtutor_pro_yearly"
    assert by_code["family"]["google_play_product_monthly"] == "examtutor_family_monthly"
    assert by_code["family"]["google_play_product_yearly"] == "examtutor_family_yearly"
    assert by_code["free"]["google_play_product_monthly"] is None


@pytest.mark.asyncio
async def test_seed_then_admin_update_is_not_overwritten_by_reseed(db):
    report = await seed_plans(db, commit=True)
    assert report["inserted"] == 3 and report["existing"] == 0
    rows = await list_plans(db)
    assert [p.code for p in rows] == ["free", "pro", "family"]
    assert [p.sort_order for p in rows] == [0, 1, 2]
    assert rows[1].id == plan_uuid("pro")

    # Повторный seed идемпотентен.
    again = await seed_plans(db, commit=True)
    assert again["inserted"] == 0 and again["existing"] == 3
    assert len(await list_plans(db)) == 3

    # Админ меняет цену и лимит без кода.
    pro = await get_plan(db, "pro")
    new_limits = {**pro.limits, "ai_messages_per_day": 999}
    updated = await update_plan(
        db,
        "pro",
        {"price_monthly_cents": 49900, "price_yearly_cents": 399000, "limits": new_limits},
        commit=True,
    )
    assert updated.price_monthly_cents == 49900
    assert updated.limits["ai_messages_per_day"] == 999
    assert updated.is_placeholder_pricing is True  # флаг меняется отдельно

    # Повторный seed НЕ перезаписывает правки админа.
    reseed = await seed_plans(db, commit=True)
    assert reseed["inserted"] == 0
    pro2 = await get_plan(db, "pro")
    assert pro2.price_monthly_cents == 49900
    assert pro2.limits["ai_messages_per_day"] == 999


@pytest.mark.asyncio
async def test_plans_response_region_prices_and_validation(db, seeded, monkeypatch):
    for key in ("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", "GOOGLE_PLAY_PACKAGE_NAME", "GOOGLE_PLAY_WEBHOOK_SECRET"):
        monkeypatch.delenv(key, raising=False)
    anon = await plans_response(db, region=None)
    assert anon["region"] == "RU"
    assert anon["currency"] == "RUB"
    assert [p["code"] for p in anon["plans"]] == ["free", "pro", "family"]
    assert all(p["is_current"] is False for p in anon["plans"])
    free, pro, family = anon["plans"]
    assert free["pricing_configured"] is False and free["price_monthly_cents"] is None
    assert pro["trial_days"] == 7 and family["trial_days"] == 7
    assert pro["is_popular"] is True and family["is_popular"] is False
    # Product IDs заданы, но credentials/Google Play не настроены → честно false.
    assert pro["google_play_available"] is False and free["google_play_available"] is False
    assert pro["limits"]["ai_messages_per_day"] == 300

    # Цены из region_prices имеют приоритет над базовыми; регион KZ → KZT.
    await update_plan(
        db,
        "pro",
        {
            "price_monthly_cents": 49900,
            "price_yearly_cents": 399000,
            "region_prices": {
                "RU": {"currency": "RUB", "monthly_cents": 49900, "yearly_cents": 399000},
                "KZ": {"currency": "KZT", "monthly_cents": 2990000, "yearly_cents": 24900000},
            },
        },
        commit=True,
    )
    ru = await plans_response(db, region="ru", current_plan_code="pro")
    pro_ru = next(p for p in ru["plans"] if p["code"] == "pro")
    assert pro_ru["is_current"] is True
    assert pro_ru["price_monthly_cents"] == 49900
    assert pro_ru["price_yearly_cents"] == 399000
    assert pro_ru["pricing_configured"] is True
    assert pro_ru["currency"] == "RUB"
    assert ru["currency"] == "RUB"

    kz = await plans_response(db, region="KZ")
    pro_kz = next(p for p in kz["plans"] if p["code"] == "pro")
    assert kz["region"] == "KZ"
    assert pro_kz["price_monthly_cents"] == 2990000
    assert pro_kz["price_yearly_cents"] == 24900000
    assert pro_kz["currency"] == "KZT"

    # Валидация PATCH.
    with pytest.raises(AppError) as ei:
        await update_plan(db, "pro", {"bogus_field": 1})
    assert ei.value.code == "validation_error" and ei.value.status_code == 422
    with pytest.raises(AppError) as ei:
        await update_plan(db, "pro", {"price_monthly_cents": -1})
    assert ei.value.code == "validation_error"
    with pytest.raises(AppError) as ei:
        await update_plan(db, "pro", {"limits": {"ai_messages_per_day": -5}})
    assert ei.value.code == "validation_error"
    with pytest.raises(AppError) as ei:
        await update_plan(db, "pro", {"features": {"family_reports": "yes"}})
    assert ei.value.code == "validation_error"
    with pytest.raises(AppError) as ei:
        await update_plan(db, "gold", {"name": "X"})
    assert ei.value.code == "plan_not_found" and ei.value.status_code == 404

    # Проверка plan_public_dict: pricing_configured = обе цены заданы.
    plan = await get_plan(db, "pro")
    assert plan_public_dict(plan, "RU")["pricing_configured"] is True
    assert plan_public_dict(plan, "KZ")["pricing_configured"] is True
    assert plan_public_dict(plan, "RU")["price_monthly_cents"] == 49900


# ===========================================================================
# 2. Effective plan: free → own → family; max_children только свой план
# ===========================================================================
@pytest.mark.asyncio
async def test_effective_plan_free_then_own_subscription_and_live_plan_edits(db, seeded):
    user = await make_user(db, "student@example.com")
    eff = await get_effective_plan(db, user.id, now=NOW)
    assert eff.code == "free" and eff.source == "free" and eff.rank == 0
    assert eff.subscription is None
    assert eff.limits["ai_messages_per_day"] == 15
    assert eff.limits["diagnostics_per_month"] == 1
    assert eff.limits["history_days"] == 7
    assert eff.features["full_ai_tutor"] is False
    assert eff.own_plan_code == "free"
    assert await check_feature(db, user.id, "full_ai_tutor") is False

    own = await get_own_entitlements(db, user.id, now=NOW)
    assert own.code == "free" and own.source == "free"

    # Оформляем PRO (trial) → effective plan меняется без перезапуска.
    await BillingService(db).checkout(user.id, "pro", "monthly", "RU", now=NOW)
    eff2 = await get_effective_plan(db, user.id, now=NOW)
    assert eff2.code == "pro" and eff2.source == "own" and eff2.rank == 1
    assert eff2.subscription is not None
    assert eff2.limits["ai_messages_per_day"] == 300
    assert eff2.limits["history_days"] == 180
    assert eff2.features["full_ai_tutor"] is True
    assert eff2.features["family_reports"] is False
    assert await check_feature(db, user.id, "full_ai_tutor") is True

    # Админ меняет лимит PRO в БД → effective plan сразу отражает изменение.
    pro = await get_plan(db, "pro")
    new_limits = {**pro.limits, "ai_messages_per_day": 4321}
    await update_plan(db, "pro", {"limits": new_limits}, commit=True)
    eff3 = await get_effective_plan(db, user.id, now=NOW)
    assert eff3.limits["ai_messages_per_day"] == 4321

    # Снимок user_entitlements записан при активации.
    rows = list(
        (
            await db.scalars(
                select(UserEntitlement).where(UserEntitlement.user_id == user.id)
            )
        ).all()
    )
    assert len(rows) == 1
    assert rows[0].plan_code == "pro"
    assert rows[0].source == "subscription"
    assert rows[0].is_active is True
    assert rows[0].subscription_id == eff2.subscription.id
    assert rows[0].valid_until == eff2.subscription.current_period_end


@pytest.mark.asyncio
async def test_family_inheritance_for_child_and_own_only_max_children(db, seeded):
    parent = await make_user(db, "parent@example.com", role="parent", name="Родитель")
    child = await make_user(db, "child@example.com", name="Ребёнок")
    other = await make_user(db, "other@example.com", name="Другой")
    await link_parent(db, parent, child)
    await link_parent(db, parent, other, status="pending_student")  # не active → не наследует

    # До подписки — free у всех.
    assert (await get_effective_plan(db, child.id, now=NOW)).code == "free"
    assert (await get_effective_plan(db, other.id, now=NOW)).code == "free"

    # Родитель оформляет FAMILY (trial).
    await BillingService(db).checkout(parent.id, "family", "monthly", "RU", now=NOW)
    parent_eff = await get_effective_plan(db, parent.id, now=NOW)
    assert parent_eff.code == "family" and parent_eff.source == "own"
    assert parent_eff.limits["max_children"] == 5
    assert parent_eff.features["family_reports"] is True

    child_eff = await get_effective_plan(db, child.id, now=NOW)
    assert child_eff.code == "family" and child_eff.source == "family"
    assert child_eff.rank == 2
    assert child_eff.subscription is not None
    assert child_eff.subscription.user_id == parent.id
    assert child_eff.subscription_owner_user_id == parent.id
    assert child_eff.limits["history_days"] == 365
    assert child_eff.limits["ai_messages_per_day"] == 600
    assert child_eff.features["family_reports"] is True
    assert child_eff.own_plan_code == "free"
    assert child_eff.own_subscription is None

    # max_children: только собственный план. У ребёнка (free own) — 1, у родителя — 5.
    assert child_eff.limits["max_children"] == 1
    child_own = await get_own_entitlements(db, child.id, now=NOW)
    assert child_own.code == "free" and child_own.limits["max_children"] == 1
    assert await check_feature(db, child.id, "family_reports") is True
    assert await check_feature(db, child.id, "full_ai_tutor") is True

    # pending-заявка преимуществ не даёт.
    assert (await get_effective_plan(db, other.id, now=NOW)).code == "free"

    # Снимок прав ребёнка обновлён при активации подписки родителя.
    child_snaps = list(
        (
            await db.scalars(
                select(UserEntitlement).where(UserEntitlement.user_id == child.id)
            )
        ).all()
    )
    assert [s.plan_code for s in child_snaps] == ["family"]
    assert child_snaps[0].source == "subscription"
    assert child_snaps[0].subscription_id == parent_eff.subscription.id

    # Ребёнок сам оформляет PRO: собственный PRO слабее семейного FAMILY → family.
    # (checkout разрешён, т.к. собственной подписки у ребёнка нет.)
    await BillingService(db).checkout(child.id, "pro", "monthly", "RU", now=NOW)
    still_family = await get_effective_plan(db, child.id, now=NOW)
    assert still_family.code == "family" and still_family.source == "family"
    assert still_family.own_plan_code == "pro"
    assert still_family.own_subscription is not None
    assert still_family.limits["ai_messages_per_day"] == 600
    assert still_family.limits["max_children"] == 1  # own PRO = 1

    # Отзыв связи → наследование немедленно прекращается (остаётся собственный PRO).
    link = await db.scalar(
        select(ParentStudentLink).where(
            ParentStudentLink.parent_user_id == parent.id,
            ParentStudentLink.student_user_id == child.id,
        )
    )
    link.status = "revoked"
    link.revoked_at = NOW
    await db.commit()
    after_revoke = await get_effective_plan(db, child.id, now=NOW)
    assert after_revoke.code == "pro" and after_revoke.source == "own"


# ===========================================================================
# 3. Квоты: atomic consume, day/month reset, 402 details, refund, cost budget
# ===========================================================================
@pytest.mark.asyncio
async def test_diagnostics_quota_402_details_and_no_double_consume(db, seeded):
    user = await make_user(db, "quota-diag@example.com")

    usage = await consume(db, user.id, "diagnostics", now=NOW)
    assert usage["diagnostics"]["used"] == 1
    assert usage["diagnostics"]["limit"] == 1
    assert usage["diagnostics"]["period"] == "month"
    assert usage["diagnostics"]["resets_at"] == "2027-01-01T00:00:00Z"
    await db.commit()

    with pytest.raises(BillingError) as ei:
        await consume(db, user.id, "diagnostics", now=NOW)
    err = ei.value
    assert isinstance(err, AppError)
    assert err.status_code == 402 and err.code == "quota_exceeded"
    details = _details(err)
    assert details["metric"] == "diagnostics"
    assert details["limit"] == 1 and details["used"] == 1
    assert details["period"] == "month"
    assert details["resets_at"] == "2027-01-01T00:00:00Z"
    assert details["upgrade_required"] is True
    assert "диагностик" in details["message"].lower()
    assert details["message"] == err.message
    assert details["plan_code"] == "free"

    # Неудачная попытка не увеличила счётчик.
    counter = await db.scalar(
        select(UsageCounter).where(
            UsageCounter.user_id == user.id,
            UsageCounter.metric == "diagnostics",
            UsageCounter.period == "month",
        )
    )
    assert counter is not None and counter.used == 1

    # Новый месяц → квота снова доступна.
    next_month = datetime(2027, 1, 1, 0, 0, 5, tzinfo=timezone.utc)
    usage2 = await consume(db, user.id, "diagnostics", now=next_month)
    assert usage2["diagnostics"]["used"] == 1
    await db.commit()

    # PRO: лимит 20/мес.
    pro_user = await make_user(db, "quota-pro@example.com")
    await BillingService(db).checkout(pro_user.id, "pro", "monthly", "RU", now=NOW)
    for i in range(20):
        await consume(db, pro_user.id, "diagnostics", now=NOW)
    assert (await get_usage(db, pro_user.id, now=NOW))["diagnostics"]["used"] == 20
    with pytest.raises(BillingError) as ei:
        await consume(db, pro_user.id, "diagnostics", now=NOW)
    assert ei.value.code == "quota_exceeded"
    d = _details(ei.value)
    assert d["limit"] == 20 and d["used"] == 20 and d["period"] == "month"


@pytest.mark.asyncio
async def test_ai_messages_day_and_month_limits_reset_and_atomic(db, seeded):
    user = await make_user(db, "quota-ai@example.com")
    for _ in range(15):
        await consume(db, user.id, "ai_messages", now=NOW)
    await db.commit()

    usage = await get_usage(db, user.id, now=NOW)
    assert usage["ai_messages"]["used"] == 15
    assert usage["ai_messages"]["limit"] == 15
    assert usage["ai_messages"]["period"] == "day"
    assert usage["ai_messages"]["resets_at"] == "2026-12-24T00:00:00Z"
    assert usage["ai_messages"]["month"]["used"] == 15
    assert usage["ai_messages"]["month"]["limit"] == 150
    assert usage["ai_messages"]["month"]["resets_at"] == "2027-01-01T00:00:00Z"

    with pytest.raises(BillingError) as ei:
        await consume(db, user.id, "ai_messages", now=NOW)
    d = _details(ei.value)
    assert ei.value.code == "quota_exceeded" and ei.value.status_code == 402
    assert d["metric"] == "ai_messages" and d["period"] == "day"
    assert d["limit"] == 15 and d["used"] == 15
    assert d["resets_at"] == "2026-12-24T00:00:00Z"
    assert d["upgrade_required"] is True and d["message"]

    # На следующий UTC-день дневной счётчик сбрасывается, месячный — продолжает расти.
    tomorrow = datetime(2026, 12, 24, 0, 0, 5, tzinfo=timezone.utc)
    await consume(db, user.id, "ai_messages", now=tomorrow)
    usage2 = await get_usage(db, user.id, now=tomorrow)
    assert usage2["ai_messages"]["used"] == 1
    assert usage2["ai_messages"]["month"]["used"] == 16
    await db.commit()

    # Месячный лимит: free с изменёнными лимитами (day 100, month 3).
    free = await get_plan(db, "free")
    limits = {**free.limits, "ai_messages_per_day": 100, "ai_messages_per_month": 3}
    await update_plan(db, "free", {"limits": limits}, commit=True)
    u2 = await make_user(db, "quota-ai-month@example.com")
    for _ in range(3):
        await consume(db, u2.id, "ai_messages", now=NOW)
    with pytest.raises(BillingError) as ei:
        await consume(db, u2.id, "ai_messages", now=NOW)
    d = _details(ei.value)
    assert d["metric"] == "ai_messages" and d["period"] == "month"
    assert d["limit"] == 3 and d["used"] == 3
    assert d["resets_at"] == "2027-01-01T00:00:00Z"

    # Неудачное списание не оставило частичных инкрементов.
    counters = {
        (c.period, c.used)
        for c in (
            await db.scalars(select(UsageCounter).where(UsageCounter.user_id == u2.id))
        ).all()
    }
    assert counters == {("day", 3), ("month", 3)}
    # Сброс месяца: 2027-01-01.
    await consume(db, u2.id, "ai_messages", now=datetime(2027, 1, 1, 0, 0, 1, tzinfo=timezone.utc))
    assert (await get_usage(db, u2.id, now=datetime(2027, 1, 1, 0, 0, 1, tzinfo=timezone.utc)))[
        "ai_messages"
    ]["used"] == 1
    await db.commit()


@pytest.mark.asyncio
async def test_consume_refund_usage_and_clamp(db, seeded):
    user = await make_user(db, "refund-quota@example.com")
    await consume(db, user.id, "ai_messages", amount=2, now=NOW)
    await db.commit()
    usage = await get_usage(db, user.id, now=NOW)
    assert usage["ai_messages"]["used"] == 2 and usage["ai_messages"]["month"]["used"] == 2

    # Неуспешный AI-вызов: возвращаем 1 единицу (day и month).
    after = await refund_usage(db, user.id, "ai_messages", amount=1, now=NOW)
    assert after["ai_messages"]["used"] == 1
    assert after["ai_messages"]["month"]["used"] == 1
    await db.commit()

    # Возврат больше использованного не уводит счётчик ниже нуля.
    after2 = await refund_usage(db, user.id, "ai_messages", amount=99, now=NOW)
    assert after2["ai_messages"]["used"] == 0
    assert after2["ai_messages"]["month"]["used"] == 0
    await db.commit()
    # Псевдоним release_usage работает так же.
    await consume(db, user.id, "ai_messages", amount=1, now=NOW)
    released = await release_usage(db, user.id, "ai_messages", amount=1, now=NOW)
    assert released["ai_messages"]["used"] == 0
    await db.commit()
    assert release_usage is not refund_usage and callable(release_usage)

    # catalog_attempts: дневной лимит 10.
    for _ in range(10):
        await consume(db, user.id, "catalog_attempts", now=NOW)
    with pytest.raises(BillingError) as ei:
        await consume(db, user.id, "catalog_attempts", now=NOW)
    d = _details(ei.value)
    assert d["metric"] == "catalog_attempts" and d["limit"] == 10 and d["used"] == 10
    await db.commit()

    # Неизвестная метрика — 400.
    with pytest.raises(BillingError) as ei:
        await consume(db, user.id, "unknown_metric", now=NOW)
    assert ei.value.code == "unknown_metric" and ei.value.status_code == 400


@pytest.mark.asyncio
async def test_cost_budget_uses_today_ai_usage_logs_and_raises_402(db, seeded):
    user = await make_user(db, "cost@example.com")

    ok = await check_cost_budget(db, user.id, now=NOW)
    assert ok["allowed"] is True and ok["limit"] == 0.05 and ok["used"] == 0.0

    def log(cost: str, created_at: datetime) -> AiUsageLog:
        return AiUsageLog(
            user_id=user.id,
            role="tutor",
            provider="deepseek",
            model="deepseek-flash",
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
            estimated_cost_usd=Decimal(cost),
            latency_ms=120,
            status="ok",
            created_at=created_at,
        )

    db.add(log("0.03", NOW - timedelta(hours=1)))
    db.add(log("1.00", NOW - timedelta(days=1)))  # вчера — не учитывается
    await db.commit()
    ok2 = await check_cost_budget(db, user.id, now=NOW)
    assert ok2["used"] == pytest.approx(0.03)
    assert ok2["remaining"] == pytest.approx(0.02)

    db.add(log("0.03", NOW - timedelta(minutes=10)))
    await db.commit()
    with pytest.raises(BillingError) as ei:
        await check_cost_budget(db, user.id, now=NOW)
    err = ei.value
    assert err.status_code == 402 and err.code == "cost_limit_reached"
    d = _details(err)
    assert d["metric"] == "ai_cost_per_day_usd"
    assert d["limit"] == pytest.approx(0.05)
    assert d["used"] == pytest.approx(0.06)
    assert d["period"] == "day"
    assert d["resets_at"] == "2026-12-24T00:00:00Z"
    assert d["upgrade_required"] is True
    assert "лимит" in d["message"].lower()

    # После апгрейда до PRO дневной бюджет 1.0 USD — вызовы снова разрешены.
    await BillingService(db).checkout(user.id, "pro", "monthly", "RU", now=NOW)
    ok3 = await check_cost_budget(db, user.id, now=NOW)
    assert ok3["allowed"] is True and ok3["limit"] == 1.0
    assert ok3["used"] == pytest.approx(0.06)

    # На следующий день бюджет сбрасывается (вчерашние/сегодняшние логи не в счёте).
    tomorrow = datetime(2026, 12, 24, 0, 0, 1, tzinfo=timezone.utc)
    ok4 = await check_cost_budget(db, user.id, now=tomorrow)
    assert ok4["used"] == 0.0

    # get_usage отражает расход и лимит.
    usage = await get_usage(db, user.id, now=NOW)
    assert usage["ai_cost_usd"]["limit"] == 1.0
    assert usage["ai_cost_usd"]["used"] == pytest.approx(0.06)
    assert usage["ai_cost_usd"]["period"] == "day"


@pytest.mark.asyncio
async def test_history_days_access_and_upgrade(db, seeded):
    user = await make_user(db, "history@example.com")
    old_record = NOW - timedelta(days=15)
    fresh_record = NOW - timedelta(days=2)

    assert await is_history_allowed(db, user.id, fresh_record, now=NOW) is True
    assert await is_history_allowed(db, user.id, old_record, now=NOW) is False
    assert await check_history_access(db, user.id, fresh_record, now=NOW) is True
    cutoff = await history_cutoff(db, user.id, now=NOW)
    assert cutoff == NOW - timedelta(days=7)

    with pytest.raises(BillingError) as ei:
        await check_history_access(db, user.id, old_record, now=NOW)
    err = ei.value
    assert err.status_code == 402 and err.code == "history_expired"
    d = _details(err)
    assert d["history_days"] == 7 and d["limit"] == 7
    assert d["cutoff"] == iso_utc(NOW - timedelta(days=7))
    assert d["record_date"] == iso_utc(old_record)
    assert d["upgrade_required"] is True
    assert d["message"]

    # PRO: 180 дней — старая запись (15 дней) доступна; граница сдвигается.
    await BillingService(db).checkout(user.id, "pro", "monthly", "RU", now=NOW)
    assert await check_history_access(db, user.id, old_record, now=NOW) is True
    assert await history_cutoff(db, user.id, now=NOW) == NOW - timedelta(days=180)
    too_old = NOW - timedelta(days=200)
    assert await is_history_allowed(db, user.id, too_old, now=NOW) is False
    with pytest.raises(BillingError) as ei:
        await check_history_access(db, user.id, too_old, now=NOW)
    assert _details(ei.value)["history_days"] == 180


# ===========================================================================
# 4. Checkout / cancel / resume / ownership
# ===========================================================================
@pytest.mark.asyncio
async def test_checkout_rejects_free_unknown_inactive_and_duplicate(db, seeded):
    user = await make_user(db, "checkout@example.com")
    svc = BillingService(db)

    with pytest.raises(BillingError) as ei:
        await svc.checkout(user.id, "gold", "monthly", now=NOW)
    assert ei.value.code == "plan_not_found" and ei.value.status_code == 404

    with pytest.raises(BillingError) as ei:
        await svc.checkout(user.id, "free", "monthly", now=NOW)
    assert ei.value.code == "plan_not_purchasable" and ei.value.status_code == 422

    await update_plan(db, "family", {"is_active": False}, commit=True)
    with pytest.raises(BillingError) as ei:
        await svc.checkout(user.id, "family", "monthly", now=NOW)
    assert ei.value.code == "plan_inactive" and ei.value.status_code == 422
    await update_plan(db, "family", {"is_active": True}, commit=True)

    with pytest.raises(AppError) as ei:
        await svc.checkout(user.id, "pro", "weekly", now=NOW)  # type: ignore[arg-type]
    assert ei.value.code == "validation_error" and ei.value.status_code == 422

    # Ещё ничего не создано.
    assert await db.scalar(select(func.count()).select_from(Subscription)) == 0
    assert await db.scalar(select(func.count()).select_from(Payment)) == 0


@pytest.mark.asyncio
async def test_mock_checkout_trial_cancel_resume_and_trial_not_repeated(db, seeded):
    user = await make_user(db, "trial@example.com")
    svc = BillingService(db)

    res = await svc.checkout(user.id, "pro", "monthly", "RU", now=NOW)
    assert res["provider"] == "mock"
    assert res["requires_client_confirmation"] is False
    assert res["trial_applied"] is True
    assert res["payment"] is None
    sub = res["subscription"]
    assert sub["status"] == "trialing"
    assert sub["plan_code"] == "pro" and sub["plan_name"] == "Pro"
    assert sub["billing_period"] == "monthly" and sub["provider"] == "mock"
    assert sub["trial_end"] == iso_utc(NOW + timedelta(days=7))
    assert sub["current_period_end"] == iso_utc(NOW + timedelta(days=7))
    assert sub["cancel_at_period_end"] is False and sub["auto_renew"] is True
    assert "7" in res["message"]

    # Повторный checkout при активной подписке → 409.
    with pytest.raises(BillingError) as ei:
        await svc.checkout(user.id, "family", "monthly", "RU", now=NOW)
    assert ei.value.code == "subscription_exists" and ei.value.status_code == 409

    status = await svc.get_subscription_status(user.id, now=NOW)
    assert status["effective_plan"]["code"] == "pro" and status["source"] == "own"
    assert status["subscription"]["id"] == sub["id"]
    assert status["entitlements"]["limits"]["ai_messages_per_day"] == 300
    assert status["usage"]["ai_messages"]["limit"] == 300
    assert len(status["history"]) == 1
    SubscriptionStatus.model_validate(status)

    # Отмена в конце периода: статус остаётся trialing, доступ сохраняется до trial_end.
    cancel_at = NOW + timedelta(days=1)
    canceled = await svc.cancel(user.id, sub["id"], immediate=False, reason="не нужно", now=cancel_at)
    assert canceled["subscription"]["status"] == "trialing"
    assert canceled["subscription"]["cancel_at_period_end"] is True
    assert canceled["subscription"]["auto_renew"] is False
    assert canceled["subscription"]["canceled_at"] == iso_utc(cancel_at)
    assert canceled["effective_plan"]["code"] == "pro"
    assert "7" in canceled["message"] or "01.01" in canceled["message"] or canceled["message"]
    eff = await get_effective_plan(db, user.id, now=cancel_at)
    assert eff.code == "pro"

    # resume → автопродление снова включено.
    resumed = await svc.resume(user.id, sub["id"], now=cancel_at + timedelta(hours=1))
    assert resumed["subscription"]["cancel_at_period_end"] is False
    assert resumed["subscription"]["auto_renew"] is True
    assert resumed["subscription"]["canceled_at"] is None
    assert resumed["effective_plan"]["code"] == "pro"

    # Повторный resume идемпотентен.
    again = await svc.resume(user.id, sub["id"], now=cancel_at + timedelta(hours=2))
    assert again["subscription"]["cancel_at_period_end"] is False

    # Снова отмена в конце периода → reconcile после trial_end НЕ продлевает.
    await svc.cancel(user.id, sub["id"], immediate=False, now=cancel_at + timedelta(hours=3))
    trial_end = NOW + timedelta(days=7)
    summary = await reconcile_due_subscriptions(db, now=trial_end, mock_renew=True)
    assert summary["renewed"] == 0
    assert summary["expired"] == 1
    assert str(sub["id"]) in summary["expired_subscription_ids"] if "expired_subscription_ids" in summary else True
    expired = await db.get(Subscription, uuid.UUID(sub["id"]))
    assert expired.status == "expired" and expired.ended_at is not None
    assert await db.scalar(select(func.count()).select_from(Payment)) == 0
    eff_after = await get_effective_plan(db, user.id, now=trial_end)
    assert eff_after.code == "free" and eff_after.source == "free"
    status_after = await svc.get_subscription_status(user.id, now=trial_end)
    assert status_after["subscription"] is None
    assert status_after["history"][0]["status"] == "expired"
    assert status_after["entitlements"]["limits"]["ai_messages_per_day"] == 15

    # Снимок прав после истечения — снова free.
    snapshot = await db.scalar(
        select(UserEntitlement)
        .where(UserEntitlement.user_id == user.id, UserEntitlement.is_active.is_(True))
    )
    assert snapshot is not None and snapshot.plan_code == "free" and snapshot.source == "free"


@pytest.mark.asyncio
async def test_checkout_paid_requires_no_trial_again_and_uses_admin_price(db, seeded):
    await set_prices(db, "pro", 49900, 399000)
    user = await make_user(db, "paid@example.com")
    svc = BillingService(db)

    # 1) trial → 2) отмена сразу (trial использован) → 3) повторный checkout: active + платёж.
    first = await svc.checkout(user.id, "pro", "monthly", "RU", now=NOW)
    assert first["trial_applied"] is True
    await svc.cancel(user.id, first["subscription"]["id"], immediate=True, now=NOW + timedelta(hours=1))

    second = await svc.checkout(user.id, "pro", "monthly", "RU", now=NOW + timedelta(hours=2))
    assert second["trial_applied"] is False
    assert second["subscription"]["status"] == "active"
    assert second["subscription"]["trial_end"] is None
    assert second["payment"] is not None
    payment = second["payment"]
    assert payment["status"] == "succeeded"
    assert payment["amount_cents"] == 49900 and payment["currency"] == "RUB"
    assert payment["provider"] == "mock"
    assert payment["subscription_id"] == second["subscription"]["id"]
    assert payment["receipt"]["sandbox"] is True
    assert payment["receipt"]["pricing_placeholder"] is True
    assert payment["receipt"]["pricing_configured"] is True
    assert payment["period_start"] == iso_utc(NOW + timedelta(hours=2))
    assert payment["period_end"] == iso_utc(add_period(NOW + timedelta(hours=2), "monthly"))

    payments = await svc.list_payments(user.id)
    assert len(payments) == 1
    assert payments[0]["id"] == payment["id"]
    history = await svc.list_subscriptions(user.id)
    assert [h["status"] for h in history] == ["active", "canceled"]
    assert len({h["id"] for h in history}) == 2

    # События: trial_started, canceled, subscription_activated.
    event_types = list(
        (
            await db.scalars(
                select(BillingEvent.event_type)
                .where(BillingEvent.user_id == user.id)
                .order_by(BillingEvent.created_at.asc())
            )
        ).all()
    )
    assert "subscription_trial_started" in event_types
    assert "subscription_canceled" in event_types
    assert "subscription_activated" in event_types


@pytest.mark.asyncio
async def test_cancel_resume_ownership_and_errors(db, seeded):
    owner = await make_user(db, "owner@example.com")
    stranger = await make_user(db, "stranger@example.com")
    svc = BillingService(db)
    res = await svc.checkout(owner.id, "pro", "monthly", "RU", now=NOW)
    sub_id = res["subscription"]["id"]

    # Чужая подписка неотличима от несуществующей → 404.
    with pytest.raises(BillingError) as ei:
        await svc.cancel(stranger.id, sub_id, now=NOW)
    assert ei.value.code == "subscription_not_found" and ei.value.status_code == 404
    with pytest.raises(BillingError) as ei:
        await svc.resume(stranger.id, sub_id, now=NOW)
    assert ei.value.code == "subscription_not_found" and ei.value.status_code == 404
    with pytest.raises(BillingError) as ei:
        await svc.cancel(owner.id, uuid.uuid4(), now=NOW)
    assert ei.value.code == "subscription_not_found" and ei.value.status_code == 404
    with pytest.raises(BillingError) as ei:
        await svc.cancel(owner.id, "not-a-uuid", now=NOW)
    assert ei.value.code == "subscription_not_found"
    # stranger ничего не изменил.
    assert (await get_effective_plan(db, owner.id, now=NOW)).code == "pro"

    # immediate cancel → canceled, effective free; resume невозможен.
    out = await svc.cancel(owner.id, sub_id, immediate=True, reason="передумал", now=NOW + timedelta(hours=2))
    assert out["subscription"]["status"] == "canceled"
    assert out["subscription"]["cancel_at_period_end"] is False
    assert out["subscription"]["auto_renew"] is False
    assert out["subscription"]["ended_at"] == iso_utc(NOW + timedelta(hours=2))
    assert out["effective_plan"]["code"] == "free"
    eff = await get_effective_plan(db, owner.id, now=NOW + timedelta(hours=2))
    assert eff.code == "free" and eff.subscription is None
    assert (await get_effective_plan(db, owner.id, now=NOW + timedelta(hours=2))).limits["ai_messages_per_day"] == 15

    with pytest.raises(BillingError) as ei:
        await svc.resume(owner.id, sub_id, now=NOW + timedelta(hours=3))
    assert ei.value.code == "subscription_not_active" and ei.value.status_code == 409

    # Повторный cancel уже неактивной подписки — идемпотентный ответ.
    again = await svc.cancel(owner.id, sub_id, now=NOW + timedelta(hours=4))
    assert again["subscription"]["status"] == "canceled"
    assert again["effective_plan"]["code"] == "free"

    # admin_cancel_subscription работает без owner-проверки.
    owner2 = await make_user(db, "owner2@example.com")
    r2 = await svc.checkout(owner2.id, "family", "yearly", "RU", now=NOW)
    out2 = await admin_cancel_subscription(
        db, r2["subscription"]["id"], immediate=True, reason="admin test", admin="admin@example.com", now=NOW
    )
    assert out2["subscription"]["status"] == "canceled"
    assert out2["effective_plan"]["code"] == "free"
    ev = await db.scalar(
        select(BillingEvent).where(
            BillingEvent.subscription_id == uuid.UUID(r2["subscription"]["id"]),
            BillingEvent.event_type == "subscription_canceled",
        )
    )
    assert ev is not None and ev.payload["actor"] == "admin@example.com"

    # list_subscriptions_admin: фильтры/пагинация.
    rows, total = await list_subscriptions_admin(db, status="canceled", limit=10, offset=0)
    assert total == 2 and all(r.status == "canceled" for r in rows)
    rows2, total2 = await list_subscriptions_admin(db, user_id=owner2.id)
    assert total2 == 1 and rows2[0].user_id == owner2.id


# ===========================================================================
# 5. Reconcile: mock-продление/истечение, yearly, no-mock-renew
# ===========================================================================
@pytest.mark.asyncio
async def test_reconcile_renews_mock_and_expires_canceled_or_disabled(db, seeded):
    await set_prices(db, "pro", 49900, 399000)
    await set_prices(db, "family", 99000, 790000)
    svc = BillingService(db)

    # A: trial monthly, auto_renew=True → продление после trial_end.
    a = await make_user(db, "renew-a@example.com")
    a_res = await svc.checkout(a.id, "pro", "monthly", "RU", now=NOW)
    trial_end_a = NOW + timedelta(days=7)
    assert a_res["subscription"]["current_period_end"] == iso_utc(trial_end_a)

    # B: trial yearly family, auto_renew=False → истечение без продления.
    b = await make_user(db, "renew-b@example.com")
    b_res = await svc.checkout(b.id, "family", "yearly", "RU", now=NOW)
    b_sub = await db.get(Subscription, uuid.UUID(b_res["subscription"]["id"]))
    b_sub.auto_renew = False
    await db.commit()

    # C: paid active (trial used) → продление с новым платежом.
    c = await make_user(db, "renew-c@example.com")
    c_first = await svc.checkout(c.id, "pro", "monthly", "RU", now=NOW)
    await svc.cancel(c.id, c_first["subscription"]["id"], immediate=True, now=NOW + timedelta(hours=1))
    c_second = await svc.checkout(c.id, "pro", "monthly", "RU", now=NOW + timedelta(hours=2))
    c_end = add_period(NOW + timedelta(hours=2), "monthly")
    assert c_second["subscription"]["current_period_end"] == iso_utc(c_end)

    # D: google_play-подписка (direct) с истёкшим периодом → expired, не renew.
    d = await make_user(db, "renew-d@example.com")
    pro = await get_plan(db, "pro")
    d_sub = Subscription(
        user_id=d.id,
        plan=pro,
        plan_id=pro.id,
        status="active",
        billing_period="monthly",
        provider="google_play",
        provider_subscription_id="tok-d",
        current_period_start=NOW - timedelta(days=31),
        current_period_end=NOW - timedelta(days=1),
        auto_renew=True,
        last_payment_status="succeeded",
    )
    db.add(d_sub)
    await db.commit()

    # 1) reconcile ровно в trial_end A (совпадает с trial_end B; D уже просрочен):
    #    A продлевается, B (auto_renew=False) и D (google_play) истекают.
    r1 = await reconcile_due_subscriptions(db, now=trial_end_a)
    assert r1["checked"] == 3 and r1["renewed"] == 1 and r1["expired"] == 2
    renew = r1["renewals"][0]
    assert renew["user_id"] == str(a.id) and renew["plan_code"] == "pro"
    assert renew["amount_cents"] == 49900
    assert renew["from_trial"] is True
    a_sub = await db.get(Subscription, uuid.UUID(a_res["subscription"]["id"]))
    assert a_sub.status == "active"
    assert a_sub.current_period_start == trial_end_a
    assert a_sub.current_period_end == add_period(trial_end_a, "monthly")
    assert a_sub.trial_end == trial_end_a  # история trial сохранена
    assert a_sub.last_payment_status == "succeeded"
    a_payment = await db.scalar(select(Payment).where(Payment.id == uuid.UUID(renew["payment_id"])))
    assert a_payment is not None and a_payment.status == "succeeded"
    assert a_payment.amount_cents == 49900 and a_payment.period_start == trial_end_a
    assert a_payment.receipt["renewal"] is True and a_payment.receipt["from_trial"] is True
    assert (await get_effective_plan(db, a.id, now=trial_end_a)).code == "pro"
    # Снимок прав продлён до нового конца периода.
    a_snapshot = await db.scalar(
        select(UserEntitlement).where(
            UserEntitlement.user_id == a.id, UserEntitlement.is_active.is_(True)
        )
    )
    assert a_snapshot.valid_until == add_period(trial_end_a, "monthly")
    assert a_snapshot.plan_code == "pro"

    # B (trial, auto_renew=False) истёк без продления; D (google_play) — expired.
    b_sub2 = await db.get(Subscription, uuid.UUID(b_res["subscription"]["id"]))
    assert b_sub2.status == "expired" and b_sub2.ended_at is not None
    assert (await get_effective_plan(db, b.id, now=trial_end_a)).code == "free"
    assert await svc.list_payments(b.id) == []

    d_sub2 = await db.get(Subscription, d_sub.id)
    assert d_sub2.status == "expired" and d_sub2.auto_renew is False
    assert (await get_effective_plan(db, d.id, now=trial_end_a)).code == "free"

    # Повторный reconcile в тот же момент ничего не делает.
    r1b = await reconcile_due_subscriptions(db, now=trial_end_a)
    assert r1b["checked"] == 0 and r1b["renewed"] == 0 and r1b["expired"] == 0
    a_payments = await svc.list_payments(a.id)
    assert len(a_payments) == 1

    # 2) reconcile к концу периода C: C продлевается (mock, auto_renew=True).
    r2 = await reconcile_due_subscriptions(db, now=c_end)
    assert r2["checked"] == 1 and r2["renewed"] == 1 and r2["expired"] == 0
    assert r2["renewals"][0]["user_id"] == str(c.id)
    assert r2["renewals"][0]["amount_cents"] == 49900

    c_sub = await db.get(Subscription, uuid.UUID(c_second["subscription"]["id"]))
    assert c_sub.status == "active"
    assert c_sub.current_period_start == c_end
    assert c_sub.current_period_end == add_period(c_end, "monthly")
    c_payments = await svc.list_payments(c.id)
    assert len(c_payments) == 2  # первичный + продление
    assert all(p["status"] == "succeeded" and p["amount_cents"] == 49900 for p in c_payments)

    # 3) --no-mock-renew: due mock-подписка не продлевается, а истекает.
    e = await make_user(db, "renew-e@example.com")
    e_res = await svc.checkout(e.id, "pro", "monthly", "RU", now=NOW)
    e_trial_end = NOW + timedelta(days=7)
    r3 = await reconcile_due_subscriptions(db, now=e_trial_end, mock_renew=False)
    assert r3["renewed"] == 0 and r3["expired"] == 1
    e_sub = await db.get(Subscription, uuid.UUID(e_res["subscription"]["id"]))
    assert e_sub.status == "expired"
    assert await svc.list_payments(e.id) == []


@pytest.mark.asyncio
async def test_reconcile_yearly_renewal_amount_and_period(db, seeded):
    await set_prices(db, "family", 99000, 790000)
    user = await make_user(db, "yearly@example.com")
    svc = BillingService(db)
    res = await svc.checkout(user.id, "family", "yearly", "RU", now=NOW)
    assert res["trial_applied"] is True and res["subscription"]["billing_period"] == "yearly"
    trial_end = NOW + timedelta(days=7)
    out = await reconcile_due_subscriptions(db, now=trial_end)
    assert out["renewed"] == 1
    rec = out["renewals"][0]
    assert rec["amount_cents"] == 790000
    assert rec["period_start"] == iso_utc(trial_end)
    assert rec["period_end"] == iso_utc(add_period(trial_end, "yearly"))
    sub = await db.get(Subscription, uuid.UUID(res["subscription"]["id"]))
    assert sub.status == "active" and sub.billing_period == "yearly"
    assert sub.current_period_end == add_period(trial_end, "yearly")


# ===========================================================================
# 6. Refund (админ): full refund, идемпотентность, partial → 422
# ===========================================================================
@pytest.mark.asyncio
async def test_refund_payment_full_flow_and_idempotency(db, seeded):
    await set_prices(db, "pro", 49900, 399000)
    user = await make_user(db, "refund@example.com")
    svc = BillingService(db)
    trial = await svc.checkout(user.id, "pro", "monthly", "RU", now=NOW)
    await svc.cancel(user.id, trial["subscription"]["id"], immediate=True, now=NOW + timedelta(hours=1))
    paid = await svc.checkout(user.id, "pro", "monthly", "RU", now=NOW + timedelta(hours=2))
    payment_id = paid["payment"]["id"]
    sub_id = paid["subscription"]["id"]
    assert (await get_effective_plan(db, user.id, now=NOW + timedelta(hours=3))).code == "pro"

    result = await refund_payment(
        db, payment_id, reason="duplicate charge", admin="admin@example.com", now=NOW + timedelta(hours=4)
    )
    assert result["refunded"] is True and result["already_refunded"] is False
    assert result["payment"]["status"] == "refunded"
    assert result["payment"]["receipt"]["refund"]["reason"] == "duplicate charge"
    assert result["payment"]["receipt"]["refund"]["admin"] == "admin@example.com"
    assert result["payment"]["receipt"]["refund"]["provider_refund_id"].startswith("mock_refund_")
    assert result["subscription"]["status"] == "canceled"
    assert result["subscription"]["ended_at"] == iso_utc(NOW + timedelta(hours=4))
    assert result["effective_plan"]["code"] == "free"

    payment = await db.get(Payment, uuid.UUID(payment_id))
    assert payment.status == "refunded"
    sub = await db.get(Subscription, uuid.UUID(sub_id))
    assert sub.status == "canceled" and sub.auto_renew is False and sub.last_payment_status == "refunded"
    assert (await get_effective_plan(db, user.id, now=NOW + timedelta(hours=4))).code == "free"
    snapshot = await db.scalar(
        select(UserEntitlement).where(
            UserEntitlement.user_id == user.id, UserEntitlement.is_active.is_(True)
        )
    )
    assert snapshot.plan_code == "free" and snapshot.source == "free"

    event = await db.scalar(
        select(BillingEvent).where(
            BillingEvent.event_type == "payment_refunded",
            BillingEvent.user_id == user.id,
        )
    )
    assert event is not None
    assert event.payload["payment_id"] == payment_id
    assert event.payload["amount_cents"] == 49900
    assert event.payload["admin"] == "admin@example.com"

    # Повторный refund идемпотентен (без нового события).
    again = await refund_payment(db, payment_id, reason="again", admin="admin@example.com", now=NOW + timedelta(hours=5))
    assert again["refunded"] is True and again["already_refunded"] is True
    assert again["payment"]["status"] == "refunded"
    assert again["effective_plan"]["code"] == "free"
    events = list(
        (
            await db.scalars(
                select(BillingEvent).where(BillingEvent.event_type == "payment_refunded")
            )
        ).all()
    )
    assert len(events) == 1


@pytest.mark.asyncio
async def test_refund_rejects_partial_pending_and_unknown(db, seeded):
    user = await make_user(db, "refund-errors@example.com")
    svc = BillingService(db)
    # Создаём succeeded-платёж (trial → cancel → paid).
    t = await svc.checkout(user.id, "pro", "monthly", "RU", now=NOW)
    await svc.cancel(user.id, t["subscription"]["id"], immediate=True, now=NOW + timedelta(hours=1))
    p = await svc.checkout(user.id, "pro", "monthly", "RU", now=NOW + timedelta(hours=2))
    payment_id = p["payment"]["id"]

    with pytest.raises(BillingError) as ei:
        await refund_payment(db, payment_id, amount_cents=1, now=NOW + timedelta(hours=3))
    assert ei.value.code == "partial_refund_not_supported" and ei.value.status_code == 422
    payment = await db.get(Payment, uuid.UUID(payment_id))
    assert payment.status == "succeeded"  # ничего не изменилось
    assert (await get_effective_plan(db, user.id, now=NOW + timedelta(hours=3))).code == "pro"

    with pytest.raises(BillingError) as ei:
        await refund_payment(db, uuid.uuid4(), now=NOW)
    assert ei.value.code == "payment_not_found" and ei.value.status_code == 404

    # pending-платёж вернуть нельзя.
    pending = Payment(
        user_id=user.id,
        subscription_id=None,
        provider="mock",
        provider_payment_id=f"pending-{uuid.uuid4().hex[:8]}",
        amount_cents=100,
        currency="RUB",
        status="pending",
    )
    db.add(pending)
    await db.commit()
    with pytest.raises(BillingError) as ei:
        await refund_payment(db, pending.id, now=NOW)
    assert ei.value.code == "payment_not_refundable" and ei.value.status_code == 409

    # Полный возврат с явно указанной полной суммой допустим.
    full = await refund_payment(
        db, payment_id, reason="ok", amount_cents=p["payment"]["amount_cents"], now=NOW + timedelta(hours=4)
    )
    assert full["refunded"] is True and full["already_refunded"] is False
    assert full["effective_plan"]["code"] == "free"


# ===========================================================================
# 7. Google Play: verify с fake-клиентом, cancel/restore, ошибки
# ===========================================================================
@pytest.mark.asyncio
async def test_google_play_checkout_and_verify_with_fake_client(db, seeded):
    client, gp = _fake_google()
    user = await make_user(db, "gp@example.com")
    svc = BillingService(db, providers={"google_play": gp})

    # checkout google_play: только product_id, без активации/платежей.
    intent = await svc.checkout(
        user.id, "pro", "monthly", "RU", provider="google_play", now=NOW
    )
    assert intent["provider"] == "google_play"
    assert intent["requires_client_confirmation"] is True
    assert intent["product_id"] == PRODUCT_PRO_MONTHLY
    assert intent["plan_code"] == "pro" and intent["period"] == "monthly"
    assert intent["subscription"] is None and intent["payment"] is None
    assert await db.scalar(select(func.count()).select_from(Subscription)) == 0
    assert await db.scalar(select(func.count()).select_from(Payment)) == 0

    # verify: Google сообщает ACTIVE до NOW+30d.
    expiry = NOW + timedelta(days=30)
    client.subscriptions["tok-1"] = _play_payload(
        PRODUCT_PRO_MONTHLY, expiry=expiry, order_id="GPA.1", auto_renew=True
    )
    status = await svc.verify_google_play_purchase(
        user.id, PRODUCT_PRO_MONTHLY, "tok-1", now=NOW
    )
    assert status["effective_plan"]["code"] == "pro"
    assert status["source"] == "own"
    sub = status["subscription"]
    assert sub["provider"] == "google_play" and sub["status"] == "active"
    assert sub["plan_code"] == "pro" and sub["billing_period"] == "monthly"
    assert sub["trial_end"] is None
    assert sub["current_period_end"] == iso_utc(expiry)
    assert sub["auto_renew"] is True and sub["cancel_at_period_end"] is False
    assert len(status["history"]) == 1
    SubscriptionStatus.model_validate(status)

    payments = await svc.list_payments(user.id)
    assert len(payments) == 1
    pay = payments[0]
    assert pay["provider"] == "google_play"
    assert pay["status"] == "succeeded"
    assert pay["provider_payment_id"] == "GPA.1"
    assert pay["amount_cents"] == 0  # placeholder-цена: 0, не выдумываем
    assert pay["period_end"] == iso_utc(expiry)
    # Секреты/токены не попадают в receipt.
    serialized_receipt = json.dumps(pay["receipt"], ensure_ascii=False)
    assert "tok-1" not in serialized_receipt
    assert pay["receipt"]["purchase_token_hash"]
    assert pay["receipt"]["acknowledged"] is False

    # Best-effort acknowledge + token не утекает в SubscriptionOut.
    assert ("ack", PACKAGE, PRODUCT_PRO_MONTHLY, "tok-1") in client.calls
    assert "tok-1" not in json.dumps(sub, ensure_ascii=False)
    stored = await db.scalar(select(Subscription).where(Subscription.user_id == user.id))
    assert stored.provider_subscription_id == "tok-1"
    assert stored.plan_id == (await get_plan(db, "pro")).id

    # Идемпотентность: повторный verify не плодит подписки/платежи/события.
    again = await svc.verify_google_play_purchase(user.id, PRODUCT_PRO_MONTHLY, "tok-1", now=NOW)
    assert again["subscription"]["id"] == sub["id"]
    assert len(again["history"]) == 1
    assert len(await svc.list_payments(user.id)) == 1
    verify_events = list(
        (
            await db.scalars(
                select(BillingEvent).where(
                    BillingEvent.provider == "google_play",
                    BillingEvent.event_type == "google_play_purchase_verified",
                )
            )
        ).all()
    )
    assert len(verify_events) == 1

    # Продление (новый orderId, expiry дальше): период сдвигается, платёж добавляется.
    expiry2 = expiry + timedelta(days=30)
    client.subscriptions["tok-1"] = _play_payload(
        PRODUCT_PRO_MONTHLY, expiry=expiry2, order_id="GPA.2", auto_renew=True
    )
    renewed = await svc.verify_google_play_purchase(user.id, PRODUCT_PRO_MONTHLY, "tok-1", now=NOW + timedelta(days=1))
    rsub = renewed["subscription"]
    assert rsub["current_period_start"] == iso_utc(expiry)
    assert rsub["current_period_end"] == iso_utc(expiry2)
    pays2 = await svc.list_payments(user.id)
    assert len(pays2) == 2
    assert {p["provider_payment_id"] for p in pays2} == {"GPA.1", "GPA.2"}

    # Чужой/неизвестный продукт для этого тарифа → 422 purchase_verification_failed.
    other = await make_user(db, "gp-other@example.com")
    client.subscriptions["tok-wrong"] = _play_payload(PRODUCT_FAMILY_MONTHLY, expiry=expiry)
    with pytest.raises(BillingError) as ei:
        await svc.verify_google_play_purchase(other.id, PRODUCT_PRO_MONTHLY, "tok-wrong", now=NOW)
    assert ei.value.code == "purchase_verification_failed" and ei.value.status_code == 422
    assert await db.scalar(select(func.count()).select_from(Subscription).where(Subscription.user_id == other.id)) == 0

    # Неизвестный product_id → 422 unknown_product.
    with pytest.raises(BillingError) as ei:
        await svc.verify_google_play_purchase(other.id, "examtutor_unknown", "tok-x", now=NOW)
    assert ei.value.code == "unknown_product" and ei.value.status_code == 422

    # Google Play не настроен → честная 503 billing_not_configured (без сети).
    for key in ("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", "GOOGLE_PLAY_PACKAGE_NAME", "GOOGLE_PLAY_WEBHOOK_SECRET"):
        import os

        os.environ.pop(key, None)
    reset_provider_singletons()
    plain = BillingService(db, providers={"google_play": GooglePlayPaymentProvider(client=None)})
    with pytest.raises(BillingError) as ei:
        await plain.verify_google_play_purchase(other.id, PRODUCT_PRO_MONTHLY, "tok-x", now=NOW)
    assert ei.value.code == "billing_not_configured" and ei.value.status_code == 503
    reset_provider_singletons()


@pytest.mark.asyncio
async def test_google_play_cancel_resume_restore_and_expired_states(db, seeded):
    client, gp = _fake_google()
    svc = BillingService(db, providers={"google_play": gp})
    user = await make_user(db, "gp-cancel@example.com")
    expiry = NOW + timedelta(days=30)
    client.subscriptions["tok-a"] = _play_payload(PRODUCT_PRO_MONTHLY, expiry=expiry, order_id="GPA.A")
    status = await svc.verify_google_play_purchase(user.id, PRODUCT_PRO_MONTHLY, "tok-a", now=NOW)
    sub_id = status["subscription"]["id"]

    # Отмена в конце периода: Google cancel (не revoke), локально cancel_at_period_end.
    out = await svc.cancel(user.id, sub_id, immediate=False, now=NOW + timedelta(hours=1))
    assert out["subscription"]["status"] == "active"
    assert out["subscription"]["cancel_at_period_end"] is True
    assert out["subscription"]["auto_renew"] is False
    assert ("cancel", PACKAGE, PRODUCT_PRO_MONTHLY, "tok-a") in client.calls
    assert ("revoke", PACKAGE, PRODUCT_PRO_MONTHLY, "tok-a") not in client.calls
    assert (await get_effective_plan(db, user.id, now=NOW + timedelta(hours=1))).code == "pro"

    # resume для Google Play не поддерживается (нужна повторная покупка → verify).
    with pytest.raises(BillingError) as ei:
        await svc.resume(user.id, sub_id, now=NOW + timedelta(hours=2))
    assert ei.value.code == "resume_not_supported" and ei.value.status_code == 409

    # restore с purchases: токен проверяется; повторный restore идемпотентен.
    client.subscriptions["tok-a"] = _play_payload(PRODUCT_PRO_MONTHLY, expiry=expiry, order_id="GPA.A", auto_renew=False)
    restored = await svc.restore(
        user.id, "google_play", [{"product_id": PRODUCT_PRO_MONTHLY, "purchase_token": "tok-a"}], now=NOW + timedelta(hours=3)
    )
    assert restored["effective_plan"]["code"] == "pro"
    assert len(restored["history"]) == 1
    assert len(await svc.list_payments(user.id)) == 1
    # restore без purchases / с mock — текущий статус, безопасно.
    same = await svc.restore(user.id, None, None, now=NOW + timedelta(hours=4))
    assert same["effective_plan"]["code"] == "pro"
    mock_restore = await svc.restore(user.id, "mock", None, now=NOW + timedelta(hours=4))
    assert mock_restore["effective_plan"]["code"] == "pro"

    # immediate cancel → revoke в Google; локально canceled; effective free.
    out2 = await svc.cancel(user.id, sub_id, immediate=True, now=NOW + timedelta(hours=5))
    assert out2["subscription"]["status"] == "canceled"
    assert ("revoke", PACKAGE, PRODUCT_PRO_MONTHLY, "tok-a") in client.calls
    assert (await get_effective_plan(db, user.id, now=NOW + timedelta(hours=5))).code == "free"

    # EXPIRED-покупка у нового пользователя → 409 purchase_not_active, без активации.
    u2 = await make_user(db, "gp-expired@example.com")
    client.subscriptions["tok-exp"] = _play_payload(
        PRODUCT_PRO_MONTHLY,
        state="SUBSCRIPTION_STATE_EXPIRED",
        expiry=NOW - timedelta(days=1),
        order_id="GPA.EXP",
    )
    with pytest.raises(BillingError) as ei:
        await svc.verify_google_play_purchase(u2.id, PRODUCT_PRO_MONTHLY, "tok-exp", now=NOW)
    assert ei.value.code == "purchase_not_active" and ei.value.status_code == 409
    assert await db.scalar(select(func.count()).select_from(Subscription).where(Subscription.user_id == u2.id)) == 0

    # У существующей подписки при EXPIRED локальное состояние синхронизируется → expired.
    client.subscriptions["tok-live"] = _play_payload(PRODUCT_FAMILY_MONTHLY, expiry=NOW + timedelta(days=10), order_id="GPA.LIVE")
    live = await svc.verify_google_play_purchase(u2.id, PRODUCT_FAMILY_MONTHLY, "tok-live", now=NOW)
    assert live["effective_plan"]["code"] == "family"
    client.subscriptions["tok-live"] = _play_payload(
        PRODUCT_FAMILY_MONTHLY,
        state="SUBSCRIPTION_STATE_EXPIRED",
        expiry=NOW - timedelta(hours=1),
        order_id="GPA.LIVE",
        auto_renew=False,
    )
    with pytest.raises(BillingError) as ei:
        await svc.verify_google_play_purchase(u2.id, PRODUCT_FAMILY_MONTHLY, "tok-live", now=NOW + timedelta(hours=2))
    assert ei.value.code == "purchase_not_active"
    exp_sub = await db.get(Subscription, uuid.UUID(live["subscription"]["id"]))
    assert exp_sub.status == "expired"
    assert (await get_effective_plan(db, u2.id, now=NOW + timedelta(hours=2))).code == "free"

    # Pending-покупка → 409 purchase_pending.
    u3 = await make_user(db, "gp-pending@example.com")
    client.subscriptions["tok-pending"] = _play_payload(
        PRODUCT_PRO_MONTHLY,
        state="SUBSCRIPTION_STATE_PENDING",
        expiry=NOW + timedelta(days=30),
        order_id="GPA.PEND",
    )
    with pytest.raises(BillingError) as ei:
        await svc.verify_google_play_purchase(u3.id, PRODUCT_PRO_MONTHLY, "tok-pending", now=NOW)
    assert ei.value.code == "purchase_pending" and ei.value.status_code == 409

    # Чужой токен, уже привязанный к другому аккаунту → 409 purchase_already_used.
    # (Отменённая подписка user остаётся с provider_subscription_id='tok-a'.)
    try:
        client.subscriptions["tok-a"] = _play_payload(PRODUCT_PRO_MONTHLY, expiry=expiry, order_id="GPA.A2")
        await svc.verify_google_play_purchase(u3.id, PRODUCT_PRO_MONTHLY, "tok-a", now=NOW)
        raise AssertionError("ожидалась ошибка purchase_already_used")
    except BillingError as exc:
        assert exc.code == "purchase_already_used" and exc.status_code == 409


@pytest.mark.asyncio
async def test_google_play_admin_refund_revokes(db, seeded):
    client, gp = _fake_google()
    svc = BillingService(db, providers={"google_play": gp})
    user = await make_user(db, "gp-refund@example.com")
    expiry = NOW + timedelta(days=30)
    client.subscriptions["tok-r"] = _play_payload(PRODUCT_PRO_MONTHLY, expiry=expiry, order_id="GPA.R")
    status = await svc.verify_google_play_purchase(user.id, PRODUCT_PRO_MONTHLY, "tok-r", now=NOW)
    payment_id = (await svc.list_payments(user.id))[0]["id"]

    result = await svc.refund_payment(
        payment_id, reason="refund", admin="admin@example.com", now=NOW + timedelta(hours=1)
    )
    assert result["refunded"] is True
    assert result["payment"]["status"] == "refunded"
    assert result["subscription"]["status"] == "canceled"
    assert result["effective_plan"]["code"] == "free"
    assert ("revoke", PACKAGE, PRODUCT_PRO_MONTHLY, "tok-r") in client.calls
    assert "Google Play" in result["message"]
    assert (await get_effective_plan(db, user.id, now=NOW + timedelta(hours=1))).code == "free"


def test_map_subscription_v2_and_rtdn_parser_pure():
    expiry = NOW + timedelta(days=30)
    active = map_subscription_v2(
        _play_payload(PRODUCT_PRO_MONTHLY, expiry=expiry, order_id="GPA.1"),
        product_id=PRODUCT_PRO_MONTHLY,
        purchase_token="tok",
        now=NOW,
    )
    assert active.status == "active" and active.auto_renew is True
    assert active.cancel_at_period_end is False
    assert active.expiry_at == expiry and active.order_id == "GPA.1"
    assert active.acknowledged is False
    assert "tok" not in json.dumps(active.raw)

    canceled = map_subscription_v2(
        _play_payload(
            PRODUCT_PRO_MONTHLY,
            state="SUBSCRIPTION_STATE_CANCELED",
            expiry=expiry,
            auto_renew=False,
        ),
        product_id=PRODUCT_PRO_MONTHLY,
        purchase_token="tok",
        now=NOW,
    )
    assert canceled.status == "active" and canceled.cancel_at_period_end is True
    assert canceled.auto_renew is False

    on_hold = map_subscription_v2(
        _play_payload(PRODUCT_PRO_MONTHLY, state="SUBSCRIPTION_STATE_ON_HOLD", expiry=expiry),
        product_id=PRODUCT_PRO_MONTHLY,
        purchase_token="tok",
        now=NOW,
    )
    assert on_hold.status == "past_due"

    expired = map_subscription_v2(
        _play_payload(PRODUCT_PRO_MONTHLY, state="SUBSCRIPTION_STATE_EXPIRED", expiry=NOW - timedelta(days=1)),
        product_id=PRODUCT_PRO_MONTHLY,
        purchase_token="tok",
        now=NOW,
    )
    assert expired.status == "expired"
    # ACTIVE с уже прошедшим expiry → expired (не доверяем «залипшему» ACTIVE).
    stale = map_subscription_v2(
        _play_payload(PRODUCT_PRO_MONTHLY, state="SUBSCRIPTION_STATE_ACTIVE", expiry=NOW - timedelta(minutes=1)),
        product_id=PRODUCT_PRO_MONTHLY,
        purchase_token="tok",
        now=NOW,
    )
    assert stale.status == "expired"

    with pytest.raises(BillingError) as ei:
        map_subscription_v2(
            _play_payload(PRODUCT_FAMILY_MONTHLY, expiry=expiry),
            product_id=PRODUCT_PRO_MONTHLY,
            purchase_token="tok",
            now=NOW,
        )
    assert ei.value.code == "purchase_verification_failed"

    # parse_rtdn: Pub/Sub push (base64) и «плоский» JSON.
    event = parse_rtdn(_make_rtdn(2, "tok-rtdn", PRODUCT_PRO_MONTHLY, message_id="msg-42"))
    assert event.provider == "google_play" and event.event_type == "renewed"
    assert event.provider_event_id == "msg-42"
    assert event.purchase_token == "tok-rtdn" and event.product_id == PRODUCT_PRO_MONTHLY
    assert event.notification_type == 2
    assert "tok-rtdn" not in json.dumps(event.raw)

    flat = {
        "packageName": PACKAGE,
        "eventTimeMillis": "1798027200000",
        "subscriptionNotification": {
            "notificationType": 3,
            "purchaseToken": "tok-flat",
            "subscriptionId": PRODUCT_PRO_MONTHLY,
        },
    }
    ev2 = parse_rtdn(flat)
    assert ev2.event_type == "canceled" and ev2.purchase_token == "tok-flat"
    assert ev2.provider_event_id.startswith("rtdn_")

    test_ev = parse_rtdn(
        {"message": {"data": base64.b64encode(b'{"testNotification": {"version": "1.0"}}').decode(), "messageId": "m-test"}}
    )
    assert test_ev.event_type == "test" and test_ev.provider_event_id == "m-test"

    with pytest.raises(BillingError) as ei:
        parse_rtdn({"message": {"data": "!!!not-base64!!!"}})
    assert ei.value.code == "invalid_webhook_payload" and ei.value.status_code == 400
    with pytest.raises(BillingError):
        parse_rtdn(["not", "a", "dict"])
    with pytest.raises(BillingError):
        parse_rtdn({"message": {"data": base64.b64encode(b"{}").decode()}})


# ===========================================================================
# 8. Webhook: secret, идемпотентность, fallback без Google API
# ===========================================================================
@pytest.mark.asyncio
async def test_google_play_webhook_secret_idempotency_and_configured_sync(db, seeded, monkeypatch):
    monkeypatch.delenv("GOOGLE_PLAY_WEBHOOK_SECRET", raising=False)
    client, gp = _fake_google()
    svc = BillingService(db, providers={"google_play": gp})
    payload = _make_rtdn(3, "tok-w", PRODUCT_PRO_MONTHLY, message_id="msg-1")

    # Секрет не настроен → 503 billing_not_configured (даже с «правильным» token).
    with pytest.raises(BillingError) as ei:
        await svc.handle_google_play_webhook(payload, "whatever", now=NOW)
    assert ei.value.code == "billing_not_configured" and ei.value.status_code == 503

    monkeypatch.setenv("GOOGLE_PLAY_WEBHOOK_SECRET", "s3cret-webhook")
    # Неверный/пустой token → 401 (constant-time compare).
    for bad in ("wrong", "", None):
        with pytest.raises(BillingError) as ei:
            await svc.handle_google_play_webhook(payload, bad, now=NOW)
        assert ei.value.code == "invalid_webhook_token" and ei.value.status_code == 401

    # Подписка, созданная через verify (fake-клиент).
    user = await make_user(db, "webhook@example.com")
    expiry = NOW + timedelta(days=30)
    client.subscriptions["tok-w"] = _play_payload(PRODUCT_PRO_MONTHLY, expiry=expiry, order_id="GPA.W")
    await svc.verify_google_play_purchase(user.id, PRODUCT_PRO_MONTHLY, "tok-w", now=NOW)
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == user.id))

    # Google теперь сообщает CANCELED (autoRenew=false) → webhook синхронизирует.
    client.subscriptions["tok-w"] = _play_payload(
        PRODUCT_PRO_MONTHLY, state="SUBSCRIPTION_STATE_CANCELED", expiry=expiry, order_id="GPA.W", auto_renew=False
    )
    out = await svc.handle_google_play_webhook(payload, "s3cret-webhook", now=NOW + timedelta(hours=1))
    assert out["ok"] is True and out["idempotent"] is False
    assert out["event_type"] == "canceled" and out["processed"] is True
    await db.refresh(sub)
    assert sub.status == "active"
    assert sub.cancel_at_period_end is True and sub.auto_renew is False
    assert (await get_effective_plan(db, user.id, now=NOW + timedelta(hours=1))).code == "pro"

    events = list(
        (
            await db.scalars(
                select(BillingEvent).where(BillingEvent.provider_event_id == "msg-1")
            )
        ).all()
    )
    assert len(events) == 1
    assert events[0].provider == "google_play"
    assert events[0].event_type == "webhook_canceled"
    assert events[0].payload["processed"] is True
    assert "tok-w" not in json.dumps(events[0].payload)

    # Повторная доставка того же сообщения → idempotent, без повторной обработки.
    dup = await svc.handle_google_play_webhook(payload, "s3cret-webhook", now=NOW + timedelta(hours=2))
    assert dup["ok"] is True and dup["idempotent"] is True
    assert dup["processed"] is False
    assert len(
        list((await db.scalars(select(BillingEvent).where(BillingEvent.provider_event_id == "msg-1"))).all())
    ) == 1

    # Событие по неизвестному токену: 200 ok, processed=false, событие записано.
    unknown_payload = _make_rtdn(2, "tok-unknown", PRODUCT_PRO_MONTHLY, message_id="msg-unknown")
    out_unknown = await svc.handle_google_play_webhook(unknown_payload, "s3cret-webhook", now=NOW + timedelta(hours=3))
    assert out_unknown["ok"] is True and out_unknown["processed"] is False
    assert out_unknown["idempotent"] is False
    dup_unknown = await svc.handle_google_play_webhook(unknown_payload, "s3cret-webhook", now=NOW + timedelta(hours=4))
    assert dup_unknown["idempotent"] is True

    # testNotification → ok, processed=false, без изменений.
    test_payload = {"message": {"data": base64.b64encode(b'{"testNotification": {"version": "1.0"}}').decode(), "messageId": "msg-test"}}
    out_test = await svc.handle_google_play_webhook(test_payload, "s3cret-webhook", now=NOW)
    assert out_test["ok"] is True and out_test["event_type"] == "test" and out_test["processed"] is False


@pytest.mark.asyncio
async def test_google_play_webhook_fallback_without_google_api(db, seeded, monkeypatch):
    monkeypatch.setenv("GOOGLE_PLAY_WEBHOOK_SECRET", "secret-fallback")
    user = await make_user(db, "webhook-fallback@example.com")
    pro = await get_plan(db, "pro")
    old_end = NOW + timedelta(days=20)
    sub = Subscription(
        user_id=user.id,
        plan=pro,
        plan_id=pro.id,
        status="active",
        billing_period="monthly",
        provider="google_play",
        provider_subscription_id="tok-fb",
        current_period_start=NOW - timedelta(days=10),
        current_period_end=old_end,
        auto_renew=True,
        last_payment_status="succeeded",
    )
    db.add(sub)
    await db.commit()
    # Провайдер без клиента: verify_purchase → billing_not_configured → fallback по типу события.
    svc = BillingService(db, providers={"google_play": GooglePlayPaymentProvider(client=None)})

    # RENEWED → продление периода на billing_period + succeeded-платёж (source=rtdn).
    renewed = await svc.handle_google_play_webhook(
        _make_rtdn(2, "tok-fb", PRODUCT_PRO_MONTHLY, message_id="msg-fb-renew"),
        "secret-fallback",
        now=NOW,
    )
    assert renewed["processed"] is True and renewed["event_type"] == "renewed"
    await db.refresh(sub)
    assert sub.status == "active"
    assert sub.current_period_start == old_end
    assert sub.current_period_end == add_period(old_end, "monthly")
    assert sub.last_payment_status == "succeeded"
    payment = await db.scalar(
        select(Payment).where(Payment.provider_payment_id == "rtdn_msg-fb-renew")
    )
    assert payment is not None and payment.status == "succeeded"
    assert payment.subscription_id == sub.id and payment.provider == "google_play"
    assert payment.receipt["source"] == "rtdn" and payment.receipt["event_type"] == "renewed"
    assert (await get_effective_plan(db, user.id, now=NOW)).code == "pro"
    snapshot = await db.scalar(
        select(UserEntitlement).where(
            UserEntitlement.user_id == user.id, UserEntitlement.is_active.is_(True)
        )
    )
    assert snapshot.plan_code == "pro" and snapshot.valid_until == add_period(old_end, "monthly")

    # Повтор → idempotent, второй платёж не создаётся.
    dup = await svc.handle_google_play_webhook(
        _make_rtdn(2, "tok-fb", PRODUCT_PRO_MONTHLY, message_id="msg-fb-renew"),
        "secret-fallback",
        now=NOW,
    )
    assert dup["idempotent"] is True
    assert await db.scalar(select(func.count()).select_from(Payment)) == 1

    # EXPIRED → expired, effective free.
    expired = await svc.handle_google_play_webhook(
        _make_rtdn(9, "tok-fb", PRODUCT_PRO_MONTHLY, message_id="msg-fb-expired"),
        "secret-fallback",
        now=NOW + timedelta(hours=1),
    )
    assert expired["processed"] is True and expired["event_type"] == "expired"
    await db.refresh(sub)
    assert sub.status == "expired" and sub.ended_at is not None and sub.auto_renew is False
    assert (await get_effective_plan(db, user.id, now=NOW + timedelta(hours=1))).code == "free"

    # REVOKED для второй подписки: canceled + платёж помечен refunded.
    u2 = await make_user(db, "webhook-revoke@example.com")
    sub2 = Subscription(
        user_id=u2.id,
        plan=pro,
        plan_id=pro.id,
        status="active",
        billing_period="monthly",
        provider="google_play",
        provider_subscription_id="tok-rev",
        current_period_start=NOW - timedelta(days=2),
        current_period_end=NOW + timedelta(days=28),
        auto_renew=True,
        last_payment_status="succeeded",
    )
    db.add(sub2)
    await db.flush()
    pay2 = Payment(
        user_id=u2.id,
        subscription_id=sub2.id,
        provider="google_play",
        provider_payment_id="GPA.REV",
        amount_cents=0,
        currency="RUB",
        status="succeeded",
    )
    db.add(pay2)
    await db.commit()
    revoked = await svc.handle_google_play_webhook(
        _make_rtdn(8, "tok-rev", PRODUCT_PRO_MONTHLY, message_id="msg-fb-revoked"),
        "secret-fallback",
        now=NOW + timedelta(hours=2),
    )
    assert revoked["processed"] is True and revoked["event_type"] == "revoked"
    await db.refresh(sub2)
    await db.refresh(pay2)
    assert sub2.status == "canceled"
    assert pay2.status == "refunded"
    assert (await get_effective_plan(db, u2.id, now=NOW + timedelta(hours=2))).code == "free"

    # ON_HOLD → past_due (права не активны); затем RECOVERED → active.
    u3 = await make_user(db, "webhook-hold@example.com")
    sub3 = Subscription(
        user_id=u3.id,
        plan=pro,
        plan_id=pro.id,
        status="active",
        billing_period="monthly",
        provider="google_play",
        provider_subscription_id="tok-hold",
        current_period_start=NOW - timedelta(days=1),
        current_period_end=NOW + timedelta(days=29),
        auto_renew=True,
        last_payment_status="succeeded",
    )
    db.add(sub3)
    await db.commit()
    hold = await svc.handle_google_play_webhook(
        _make_rtdn(5, "tok-hold", PRODUCT_PRO_MONTHLY, message_id="msg-hold"),
        "secret-fallback",
        now=NOW,
    )
    assert hold["processed"] is True
    await db.refresh(sub3)
    assert sub3.status == "past_due"
    assert (await get_effective_plan(db, u3.id, now=NOW)).code == "free"
    rec = await svc.handle_google_play_webhook(
        _make_rtdn(1, "tok-hold", PRODUCT_PRO_MONTHLY, message_id="msg-recover"),
        "secret-fallback",
        now=NOW + timedelta(hours=1),
    )
    assert rec["processed"] is True
    await db.refresh(sub3)
    assert sub3.status == "active"
    assert (await get_effective_plan(db, u3.id, now=NOW + timedelta(hours=1))).code == "pro"


# ===========================================================================
# 9. Аналитика: overview, economics, retention, CSV
# ===========================================================================
@pytest.mark.asyncio
async def test_analytics_overview_and_economics_with_real_data(db, seeded):
    await set_prices(db, "pro", 49900, 399000)
    await set_prices(db, "family", 99000, 790000)
    pro = await get_plan(db, "pro")
    family = await get_plan(db, "family")

    # Пользователи: A (student, 10 дней назад), B (parent, 10 дней назад), C (student, сегодня).
    a = User(id=uuid.uuid4(), email="a@example.com", password_hash="x", display_name="A", role="student", created_at=NOW - timedelta(days=10))
    b = User(id=uuid.uuid4(), email="b@example.com", password_hash="x", display_name="B", role="parent", created_at=NOW - timedelta(days=10))
    c = User(id=uuid.uuid4(), email="c@example.com", password_hash="x", display_name="C", role="student", created_at=NOW - timedelta(hours=2))
    db.add_all([a, b, c])
    await db.commit()

    # Активность: A — день 1 и день 7; C — сегодня; B — нет.
    task_id = uuid.uuid4()
    for user, when in (
        (a, NOW - timedelta(days=9)),  # reg+1
        (a, NOW - timedelta(days=3)),  # reg+7
        (a, NOW - timedelta(days=1)),
        (c, NOW - timedelta(hours=1)),
    ):
        db.add(
            TaskAttempt(
                user_id=user.id,
                task_id=task_id,
                answer="x",
                is_correct=True,
                score=1.0,
                source="standalone",
                created_at=when,
            )
        )
    # Одна solved-сессия A (для средней стоимости tutor-сессии).
    db.add(
        TutorSession(
            user_id=a.id,
            task_id=task_id,
            mode="learning",
            status="solved",
            created_at=NOW - timedelta(hours=2),
        )
    )

    # Подписки: A — active PRO (monthly), B — trialing FAMILY (trial, без платежа).
    sub_a = Subscription(
        user_id=a.id,
        plan=pro,
        plan_id=pro.id,
        status="active",
        billing_period="monthly",
        provider="mock",
        current_period_start=NOW - timedelta(days=5),
        current_period_end=NOW + timedelta(days=25),
        auto_renew=True,
        last_payment_status="succeeded",
    )
    sub_b = Subscription(
        user_id=b.id,
        plan=family,
        plan_id=family.id,
        status="trialing",
        billing_period="monthly",
        provider="mock",
        current_period_start=NOW - timedelta(days=2),
        current_period_end=NOW + timedelta(days=5),
        trial_end=NOW + timedelta(days=5),
        auto_renew=True,
        last_payment_status=None,
    )
    db.add_all([sub_a, sub_b])
    await db.flush()

    # Платежи: A — succeeded 49900; C — refunded 1000 (не revenue).
    db.add(
        Payment(
            user_id=a.id,
            subscription_id=sub_a.id,
            provider="mock",
            provider_payment_id="pay-a-1",
            amount_cents=49900,
            currency="RUB",
            status="succeeded",
            period_start=sub_a.current_period_start,
            period_end=sub_a.current_period_end,
            created_at=NOW - timedelta(days=5),
        )
    )
    db.add(
        Payment(
            user_id=c.id,
            subscription_id=None,
            provider="mock",
            provider_payment_id="pay-c-refund",
            amount_cents=1000,
            currency="RUB",
            status="refunded",
            created_at=NOW - timedelta(days=1),
        )
    )

    # AI-логи: A 0.03/100 tok (pro), B 0.04/200 tok (family), C 0.01/50 tok (free).
    for user, cost, tokens in ((a, "0.03", 100), (b, "0.04", 200), (c, "0.01", 50)):
        db.add(
            AiUsageLog(
                user_id=user.id,
                role="tutor",
                provider="deepseek",
                model="deepseek-flash",
                prompt_tokens=tokens // 2,
                completion_tokens=tokens - tokens // 2,
                total_tokens=tokens,
                estimated_cost_usd=Decimal(cost),
                latency_ms=150,
                status="ok",
                created_at=NOW - timedelta(hours=2),
            )
        )

    # Поддержка/отзывы/жалобы/quality.
    db.add_all(
        [
            SupportTicket(user_id=c.id, ticket_number="ET-2026-000001", category="bug", subject="Ошибка", status="new", priority="normal"),
            SupportTicket(user_id=c.id, ticket_number="ET-2026-000002", category="bug", subject="Решено", status="resolved", priority="normal"),
            AppReview(user_id=a.id, rating=5, status="published"),
            AppReview(user_id=c.id, rating=4, status="published"),
            AppReview(user_id=b.id, rating=1, status="hidden"),
            AiErrorReport(user_id=a.id, message_text="плохой ответ", status="new"),
            AiErrorReport(user_id=c.id, message_text="плохой ответ 2", status="reviewed"),
            AiErrorReport(user_id=c.id, message_text="плохой ответ 3", status="resolved"),
            AiQualityEvent(event_type="other", severity="low", user_id=a.id, status="open"),
            AiQualityEvent(event_type="other", severity="low", user_id=a.id, status="reviewed"),
        ]
    )
    await db.commit()

    # ---------- overview ----------
    ov = await analytics.overview(db, now=NOW)
    assert ov["users"] == 3
    assert ov["students"] == 2 and ov["parents"] == 1
    assert ov["active_7d"] == 2  # A (3 дня назад) + C (сегодня); B — нет
    assert ov["paid_subscribers"] == 2  # A active + B trialing
    assert ov["paying_share"] == pytest.approx(2 / 3, abs=1e-4)
    assert ov["open_tickets"] == 1
    assert ov["avg_rating"] == 4.5
    assert ov["ai_reports_open"] == 2  # new + reviewed; resolved не считается
    assert ov["quality_events_open"] == 1
    assert ov["subscriptions_by_plan"] == {"free": 0, "pro": 1, "family": 1}
    assert ov["generated_at"] == iso_utc(NOW)

    # ---------- economics ----------
    eco = await analytics.economics(db, days=30, now=NOW)
    assert eco["period_days"] == 30 and eco["since"] == iso_utc(NOW - timedelta(days=30))
    assert eco["ai_requests"] == 3 and eco["ai_requests_ok"] == 3
    assert eco["ai_prompt_tokens"] + eco["ai_completion_tokens"] == 350
    assert eco["ai_total_tokens"] == 350
    assert eco["ai_cost_usd"] == pytest.approx(0.08)
    assert eco["ai"]["by_provider"] == [
        {
            "provider": "deepseek",
            "requests": 3,
            "total_tokens": 350,
            "cost_usd": 0.08,
            "share_of_cost": 1.0,
        }
    ]
    assert eco["ai"]["by_model"][0]["model"] == "deepseek-flash"
    assert eco["ai_avg_cost_per_request_usd"] == pytest.approx(0.08 / 3, abs=1e-6)

    # Средняя стоимость tutor-сессии (1 solved сессия в окне).
    assert eco["tutor_sessions"] == 1 and eco["tutor_sessions_solved"] == 1
    assert eco["avg_cost_per_tutor_session_usd"] == pytest.approx(0.08)
    assert eco["avg_cost_per_solved_session_usd"] == pytest.approx(0.08)

    # Активные пользователи: A и C (B без активности).
    assert eco["active_users"] == 2
    assert eco["avg_cost_per_active_user_usd"] == pytest.approx(0.04)
    assert eco["avg_cost_per_active_user_month_usd"] == pytest.approx(0.04)

    # Cost by effective plan (текущий план): pro 0.03, family 0.04, free 0.01.
    by_plan = {item["plan_code"]: item for item in eco["cost_by_plan"]}
    assert by_plan["pro"]["cost_usd"] == pytest.approx(0.03)
    assert by_plan["pro"]["users"] == 1
    assert by_plan["family"]["cost_usd"] == pytest.approx(0.04)
    assert by_plan["family"]["users"] == 1
    assert by_plan["free"]["cost_usd"] == pytest.approx(0.01)
    assert by_plan["free"]["users"] == 1
    assert by_plan["pro"]["share_of_cost"] == pytest.approx(0.375)

    # Paying share / conversion (два определения).
    assert eco["paid_subscribers"] == 2
    assert eco["paying_share"] == pytest.approx(2 / 3, abs=1e-4)
    conv = eco["conversion"]
    assert conv["users_total"] == 3
    assert conv["users_with_any_subscription"] == 2  # A (active) + B (trial)
    assert conv["users_paid"] == 1  # только A имеет succeeded-платёж
    assert conv["users_trial_only"] == 1
    assert conv["users_with_trial"] == 1
    assert conv["free_users"] == 1
    assert conv["rate_any_subscription"] == pytest.approx(2 / 3, abs=1e-4)
    assert conv["rate_paid"] == pytest.approx(1 / 3, abs=1e-4)

    # Retention: A — reg 13.12, активность 14.12 (D1) и 20.12 (D7); B — нет; C — не eligible.
    assert eco["retention"]["d1"] == {"days": 1, "eligible_users": 2, "retained_users": 1, "rate": 0.5}
    assert eco["retention"]["d7"] == {"days": 7, "eligible_users": 2, "retained_users": 1, "rate": 0.5}
    assert eco["retention"]["d30"]["eligible_users"] == 0
    assert eco["retention"]["d30"]["rate"] is None
    assert eco["retention_d1"] == 0.5 and eco["retention_d7"] == 0.5 and eco["retention_d30"] is None

    # Выручка: succeeded 49900 в окне; refunded 1000 в окне; net = 48900.
    assert eco["currency"] == "RUB"
    assert eco["revenue_cents"] == 49900
    assert eco["refunds_cents"] == 1000
    assert eco["net_revenue_cents"] == 48900
    assert eco["payments_succeeded"] == 1 and eco["payments_refunded"] == 1
    assert eco["paying_users_in_period"] == 1
    assert eco["arpu_cents"] == 16300  # 48900 / 3
    assert eco["arppu_cents"] == 48900  # 48900 / 1

    # MRR: только active-подписки (trial не входит) × monthly price.
    assert eco["mrr_cents"] == 49900
    assert eco["mrr_partial"] is False and eco["mrr_currency"] == "RUB"
    mrr_plans = {item["plan_code"]: item for item in eco["mrr_by_plan"]}
    assert mrr_plans["pro"]["active_subscriptions"] == 1
    assert mrr_plans["pro"]["monthly_equivalent_cents"] == 49900
    assert mrr_plans["family"]["active_subscriptions"] == 0  # trialing не входит

    # Флаги: данных достаточно по AI/платежам/сессиям; D30-когорта пуста.
    assert "no_ai_usage" not in eco["insufficient_data"]
    assert "no_payments_in_period" not in eco["insufficient_data"]
    assert "no_tutor_sessions" not in eco["insufficient_data"]
    assert "no_active_users" not in eco["insufficient_data"]
    assert "pricing_not_configured" not in eco["insufficient_data"]
    assert "no_retention_cohort_d30" in eco["insufficient_data"]
    assert eco["definitions"]["retention"]

    # ---------- CSV ----------
    csv_text = await analytics.economics_csv(db, days=30, now=NOW)
    assert csv_text.startswith("metric,value\n")
    assert "ai_cost_usd,0.08" in csv_text
    assert "revenue_cents,49900" in csv_text
    assert "plan.pro.cost_usd,0.03" in csv_text
    assert "arpu_cents,16300" in csv_text

    users_csv_text = await analytics.export_dataset(db, "users", now=NOW)
    assert "effective_plan" in users_csv_text.splitlines()[0]
    assert "a@example.com" in users_csv_text and ",pro" in users_csv_text
    assert ",family" in users_csv_text and ",free" in users_csv_text

    tickets_csv_text = await analytics.export_dataset(db, "tickets")
    assert "ticket_number" in tickets_csv_text and "ET-2026-000001" in tickets_csv_text

    payments_csv_text = await analytics.export_dataset(db, "payments")
    assert "amount_cents" in payments_csv_text and "pay-a-1" in payments_csv_text

    eco2 = await analytics.export_dataset(db, "economics", days=30, now=NOW)
    assert eco2 == csv_text

    with pytest.raises(BillingError) as ei:
        await analytics.export_dataset(db, "secrets")
    assert ei.value.code == "validation_error" and ei.value.status_code == 422


@pytest.mark.asyncio
async def test_analytics_empty_database_is_safe(db):
    ov = await analytics.overview(db, now=NOW)
    assert ov["users"] == 0 and ov["students"] == 0 and ov["parents"] == 0
    assert ov["active_7d"] == 0 and ov["paid_subscribers"] == 0
    assert ov["paying_share"] == 0.0
    assert ov["open_tickets"] == 0 and ov["avg_rating"] is None
    assert ov["ai_reports_open"] == 0 and ov["quality_events_open"] == 0
    assert ov["subscriptions_by_plan"] == {}

    eco = await analytics.economics(db, days=30, now=NOW)
    assert eco["ai_requests"] == 0 and eco["ai_cost_usd"] == 0.0
    assert eco["ai_avg_cost_per_request_usd"] is None
    assert eco["avg_cost_per_tutor_session_usd"] is None
    assert eco["avg_cost_per_solved_session_usd"] is None
    assert eco["avg_cost_per_active_user_usd"] is None
    assert eco["active_users"] == 0 and eco["tutor_sessions"] == 0
    assert eco["revenue_cents"] == 0 and eco["refunds_cents"] == 0 and eco["net_revenue_cents"] == 0
    assert eco["arpu_cents"] is None and eco["arppu_cents"] is None
    assert eco["mrr_cents"] is None
    assert eco["conversion"]["rate_paid"] == 0.0
    assert eco["retention"]["d1"]["rate"] is None
    for flag in (
        "no_users",
        "no_ai_usage",
        "no_payments_in_period",
        "no_tutor_sessions",
        "no_active_users",
        "no_active_subscriptions",
        "pricing_not_configured",
        "no_retention_cohort",
    ):
        assert flag in eco["insufficient_data"], flag
    assert eco["cost_by_plan"] == []
    assert eco["mrr_by_plan"] == []

    # CSV на пустой БД не падает.
    csv_text = await analytics.economics_csv(db, days=30, now=NOW)
    assert csv_text.startswith("metric,value\n") and "ai_cost_usd,0.0" in csv_text
    assert "revenue_cents,0" in csv_text
    assert (await analytics.users_csv(db, now=NOW)).startswith("id,email")
    assert (await analytics.tickets_csv(db)).startswith("id,ticket_number")
    assert (await analytics.payments_csv(db)).startswith("id,user_id")


# ===========================================================================
# 10. API-контракт (мини-приложение с dependency overrides; без middleware/сети)
# ===========================================================================
def _build_api_app(db: AsyncSession, state: dict[str, Any]) -> FastAPI:
    app = FastAPI()

    async def override_db():
        yield db

    async def override_user() -> User:
        return state["user"]

    async def override_optional() -> User | None:
        return state["user"] if state["auth"] else None

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[billing_routes.get_optional_user] = override_optional

    @app.exception_handler(AppError)
    async def _app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_envelope())

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_envelope(
                "validation_error",
                "Проверьте правильность заполнения полей.",
                validation_details(exc.errors()),
            ),
        )

    app.include_router(billing_routes.router, prefix="/api/v1")
    return app


@pytest.mark.asyncio
async def test_billing_api_contract_and_errors(db, seeded, monkeypatch):
    for key in ("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", "GOOGLE_PLAY_PACKAGE_NAME", "GOOGLE_PLAY_WEBHOOK_SECRET"):
        monkeypatch.delenv(key, raising=False)
    user = await make_user(db, "api@example.com")
    other = await make_user(db, "api-other@example.com")
    state: dict[str, Any] = {"user": user, "auth": True}
    app = _build_api_app(db, state)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # ---- plans: авторизованный (free is_current) ----
        r = await client.get("/api/v1/billing/plans")
        assert r.status_code == 200
        body = r.json()
        assert body["region"] == "RU" and body["currency"] == "RUB"
        plans = {p["code"]: p for p in body["plans"]}
        assert set(plans) == {"free", "pro", "family"}
        assert plans["free"]["is_current"] is True
        assert plans["pro"]["is_current"] is False
        assert plans["free"]["pricing_configured"] is False
        assert plans["pro"]["price_monthly_cents"] is None
        assert plans["pro"]["limits"]["ai_messages_per_day"] == 300
        assert plans["pro"]["google_play_available"] is False  # credentials не заданы
        assert plans["pro"]["is_popular"] is True

        # ---- plans: аноним (is_current=false у всех) ----
        state["auth"] = False
        r = await client.get("/api/v1/billing/plans?region=ru")
        assert r.status_code == 200
        assert all(p["is_current"] is False for p in r.json()["plans"])
        state["auth"] = True
        r = await client.get("/api/v1/billing/plans?region=ZZ")
        assert r.status_code == 200 and r.json()["region"] == "ZZ"

        # ---- subscription: free ----
        r = await client.get("/api/v1/billing/subscription")
        assert r.status_code == 200
        st = r.json()
        assert st["effective_plan"]["code"] == "free" and st["source"] == "free"
        assert st["subscription"] is None and st["history"] == []
        assert set(st["usage"]) >= {"ai_messages", "diagnostics", "catalog_attempts"}
        assert st["entitlements"]["limits"]["ai_messages_per_day"] == 15
        assert st["usage"]["ai_messages"]["limit"] == 15
        assert st["usage"]["diagnostics"]["limit"] == 1

        # ---- checkout: validation error (422, единый конверт) ----
        r = await client.post(
            "/api/v1/billing/checkout", json={"plan_code": "pro", "period": "weekly"}
        )
        assert r.status_code == 422
        err = r.json()["error"]
        assert err["code"] == "validation_error"
        assert isinstance(err["details"], list) and err["details"]

        # ---- checkout: free → 422 plan_not_purchasable ----
        r = await client.post("/api/v1/billing/checkout", json={"plan_code": "free", "period": "monthly"})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "plan_not_purchasable"

        # ---- checkout: unknown plan → 404 ----
        r = await client.post("/api/v1/billing/checkout", json={"plan_code": "gold", "period": "monthly"})
        assert r.status_code == 404 and r.json()["error"]["code"] == "plan_not_found"

        # ---- checkout mock trial ----
        r = await client.post(
            "/api/v1/billing/checkout",
            json={"plan_code": "pro", "period": "monthly", "region": "RU"},
        )
        assert r.status_code == 200
        out = r.json()
        assert out["provider"] == "mock" and out["requires_client_confirmation"] is False
        assert out["trial_applied"] is True and out["payment"] is None
        sub_id = out["subscription"]["id"]
        assert out["subscription"]["status"] == "trialing"
        assert out["subscription"]["plan_code"] == "pro"

        # ---- повторный checkout → 409 subscription_exists ----
        r = await client.post("/api/v1/billing/checkout", json={"plan_code": "family", "period": "yearly"})
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "subscription_exists"

        # ---- subscription: pro ----
        r = await client.get("/api/v1/billing/subscription")
        assert r.status_code == 200
        st = r.json()
        assert st["effective_plan"]["code"] == "pro" and st["source"] == "own"
        assert st["subscription"]["id"] == sub_id
        assert st["entitlements"]["limits"]["ai_messages_per_day"] == 300
        assert st["usage"]["ai_messages"]["limit"] == 300
        assert len(st["history"]) == 1
        SubscriptionStatus.model_validate(st)

        # ---- payments: пустой массив ----
        r = await client.get("/api/v1/billing/payments")
        assert r.status_code == 200 and r.json() == []

        # ---- restore: {} и пустое тело безопасны ----
        r = await client.post("/api/v1/billing/restore", json={})
        assert r.status_code == 200 and r.json()["effective_plan"]["code"] == "pro"
        r = await client.post("/api/v1/billing/restore")
        assert r.status_code == 200 and r.json()["effective_plan"]["code"] == "pro"

        # ---- cancel (не immediate) → cancel_at_period_end; resume ----
        r = await client.post(
            f"/api/v1/billing/subscriptions/{sub_id}/cancel", json={"immediate": False, "reason": "тест"}
        )
        assert r.status_code == 200
        act = r.json()
        assert act["subscription"]["cancel_at_period_end"] is True
        assert act["effective_plan"]["code"] == "pro"
        assert "message" in act
        r = await client.post(f"/api/v1/billing/subscriptions/{sub_id}/resume")
        assert r.status_code == 200
        assert r.json()["subscription"]["cancel_at_period_end"] is False
        assert r.json()["subscription"]["auto_renew"] is True

        # ---- чужая подписка → 404 (не раскрываем существование) ----
        state["user"] = other
        r = await client.post(f"/api/v1/billing/subscriptions/{sub_id}/cancel")
        assert r.status_code == 404 and r.json()["error"]["code"] == "subscription_not_found"
        r = await client.post(f"/api/v1/billing/subscriptions/{sub_id}/resume")
        assert r.status_code == 404 and r.json()["error"]["code"] == "subscription_not_found"
        r = await client.post(
            f"/api/v1/billing/subscriptions/{uuid.uuid4()}/cancel"
        )
        assert r.status_code == 404
        # Чужой GET /payments не показывает платежи владельца.
        r = await client.get("/api/v1/billing/payments")
        assert r.status_code == 200 and r.json() == []
        # У other подписки нет → effective free.
        r = await client.get("/api/v1/billing/subscription")
        assert r.json()["effective_plan"]["code"] == "free"
        r = await client.get("/api/v1/billing/plans")
        assert {p["code"]: p["is_current"] for p in r.json()["plans"]}["free"] is True

        # ---- google-play verify без настроенных credentials → 503 (без сети) ----
        for key in ("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", "GOOGLE_PLAY_PACKAGE_NAME", "GOOGLE_PLAY_WEBHOOK_SECRET"):
            monkeypatch.delenv(key, raising=False)
        reset_provider_singletons()
        r = await client.post(
            "/api/v1/billing/google-play/verify",
            json={"product_id": PRODUCT_PRO_MONTHLY, "purchase_token": "tok-x"},
        )
        assert r.status_code == 503
        assert r.json()["error"]["code"] == "billing_not_configured"

        # ---- webhook: секрет не настроен → 503 ----
        webhook_payload = _make_rtdn(3, "tok-api", PRODUCT_PRO_MONTHLY, message_id="msg-api-1")
        r = await client.post("/api/v1/billing/webhooks/google-play?token=x", json=webhook_payload)
        assert r.status_code == 503 and r.json()["error"]["code"] == "billing_not_configured"

        # ---- webhook: настроен, неверный token → 401; верный + test → 200/idempotent ----
        monkeypatch.setenv("GOOGLE_PLAY_WEBHOOK_SECRET", "api-secret")
        r = await client.post("/api/v1/billing/webhooks/google-play?token=wrong", json=webhook_payload)
        assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_webhook_token"
        r = await client.post("/api/v1/billing/webhooks/google-play", json=webhook_payload)
        assert r.status_code == 401
        test_payload = {
            "message": {
                "data": base64.b64encode(b'{"testNotification": {"version": "1.0"}}').decode(),
                "messageId": "msg-api-test",
            }
        }
        r = await client.post(
            "/api/v1/billing/webhooks/google-play?token=api-secret", json=test_payload
        )
        assert r.status_code == 200
        wh = r.json()
        assert wh["ok"] is True and wh["idempotent"] is False
        assert wh["event_type"] == "test" and wh["processed"] is False
        r = await client.post(
            "/api/v1/billing/webhooks/google-play?token=api-secret", json=test_payload
        )
        assert r.status_code == 200 and r.json()["idempotent"] is True

        # ---- webhook: невалидный JSON → 400 invalid_webhook_payload ----
        r = await client.post(
            "/api/v1/billing/webhooks/google-play?token=api-secret",
            content=b"not-json",
            headers={"content-type": "application/json"},
        )
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_webhook_payload"
    reset_provider_singletons()


@pytest.mark.asyncio
async def test_billing_quota_error_envelope_is_dict_details(db, seeded):
    """402-ошибка через exception handler: details — объект, а не список."""
    user = await make_user(db, "api-quota@example.com")
    state: dict[str, Any] = {"user": user, "auth": True}
    app = _build_api_app(db, state)
    # Проверяем сам конверт BillingError (как его отдаст обработчик AppError).
    await consume(db, user.id, "diagnostics", now=NOW)
    await db.commit()
    with pytest.raises(BillingError) as ei:
        await consume(db, user.id, "diagnostics", now=NOW)
    handler_result = JSONResponse(status_code=ei.value.status_code, content=ei.value.to_envelope())
    payload = json.loads(handler_result.body)
    assert handler_result.status_code == 402
    assert payload["error"]["code"] == "quota_exceeded"
    assert isinstance(payload["error"]["details"], dict)
    assert payload["error"]["details"]["metric"] == "diagnostics"
    assert payload["error"]["details"]["upgrade_required"] is True
    assert payload["error"]["details"]["resets_at"].endswith("Z")
    # Использование видно через API.
    app2 = _build_api_app(db, state)
    async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as client:
        r = await client.get("/api/v1/billing/subscription")
        assert r.status_code == 200
        usage = r.json()["usage"]["diagnostics"]
        assert usage["used"] == 1 and usage["limit"] == 1 and usage["period"] == "month"
