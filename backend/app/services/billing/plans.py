"""Тарифы (subscription_plans): чтение, регионализация цен, обновление, seed.

Источник контента — ``backend/content/plans.json``; после seed источник истины —
таблица ``subscription_plans``. Все цены/лимиты/признаки меняются через БД/админку
без изменения кода: эффективные права всегда вычисляются из актуальной строки
тарифа.
"""

from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BACKEND_DIR
from app.core.errors import validation_error
from app.models import SubscriptionPlan
from app.services.billing.errors import BillingError, plan_not_found

DEFAULT_PLANS_PATH = BACKEND_DIR / "content" / "plans.json"
PLAN_CODES = ("free", "pro", "family")
PLAN_RANK: dict[str, int] = {"free": 0, "pro": 1, "family": 2}
POPULAR_PLAN_CODES = frozenset({"pro"})
DEFAULT_REGION = "RU"
DEFAULT_CURRENCY = "RUB"

# Стабильные UUID тарифов (uuid5) — чтобы seed был идемпотентным и предсказуемым.
PLAN_NAMESPACE = uuid.NAMESPACE_URL
PLAN_UUID_PREFIX = "https://exam-tutor.local/plans/"
# Префикс для seed-проверки: content-файл должен покрывать ровно эти коды.
PLAN_FEATURE_KEYS = (
    "advanced_analytics",
    "priority_support",
    "family_reports",
    "all_subjects",
    "full_ai_tutor",
)
PLAN_LIMIT_KEYS = (
    "ai_messages_per_day",
    "ai_messages_per_month",
    "diagnostics_per_month",
    "catalog_attempts_per_day",
    "max_children",
    "history_days",
    "max_subjects",
    "ai_cost_per_day_usd",
)

PLAN_UPDATABLE_FIELDS = frozenset(
    {
        "name",
        "description",
        "sort_order",
        "is_active",
        "currency",
        "price_monthly_cents",
        "price_yearly_cents",
        "trial_days",
        "features",
        "limits",
        "region_prices",
        "google_play_product_monthly",
        "google_play_product_yearly",
        "is_placeholder_pricing",
    }
)


# ---------------------------------------------------------------------------
# Нормализация / валидация
# ---------------------------------------------------------------------------
def normalize_region(region: str | None) -> str:
    """Регион в верхнем регистре; пустой → ``RU``; невалидный → 422."""
    raw = (region or "").strip().upper()
    if not raw:
        return DEFAULT_REGION
    if len(raw) > 8 or not raw.replace("-", "").isalnum():
        raise validation_error(
            "Некорректный регион.",
            details=[{"field": "region", "message": "Регион — код из 2–8 латинских букв/цифр, например RU."}],
        )
    return raw


def plan_rank(plan_or_code: Any) -> int:
    """Ранг тарифа: free < pro < family (неизвестный — по sort_order/0)."""
    code = plan_or_code if isinstance(plan_or_code, str) else getattr(plan_or_code, "code", "")
    if code in PLAN_RANK:
        return PLAN_RANK[code]
    sort_order = getattr(plan_or_code, "sort_order", 0) if not isinstance(plan_or_code, str) else 0
    try:
        return int(sort_order)
    except (TypeError, ValueError):
        return 0


def plan_uuid(code: str) -> uuid.UUID:
    return uuid.uuid5(PLAN_NAMESPACE, f"{PLAN_UUID_PREFIX}{code}")


def plan_currency(plan: Any, region: str | None = None) -> str:
    """Валюта тарифа с учётом region_prices (или currency тарифа)."""
    norm = (region or "").strip().upper() or DEFAULT_REGION
    prices = getattr(plan, "region_prices", None) or {}
    entry = prices.get(norm) if isinstance(prices, dict) else None
    if isinstance(entry, dict) and entry.get("currency"):
        return str(entry["currency"])[:8]
    return str(getattr(plan, "currency", None) or DEFAULT_CURRENCY)[:8]


def resolve_price(
    plan: Any, period: str, region: str | None = None
) -> tuple[int | None, str]:
    """Цена тарифа за период в минимальных единицах с учётом региона.

    Приоритет: ``region_prices[REGION][monthly_cents|yearly_cents]`` → цена тарифа
    → ``None`` (placeholder, не выдумываем). Валюта — из региональной записи
    (если цена взята оттуда) либо ``plan.currency``.
    """
    if period not in {"monthly", "yearly"}:
        raise validation_error(
            "Некорректный период подписки.",
            details=[{"field": "period", "message": "Допустимо: monthly или yearly."}],
        )
    key = "monthly_cents" if period == "monthly" else "yearly_cents"
    norm = (region or "").strip().upper() or DEFAULT_REGION
    prices = getattr(plan, "region_prices", None) or {}
    entry = prices.get(norm) if isinstance(prices, dict) else None
    if isinstance(entry, dict) and entry.get(key) is not None:
        try:
            return int(entry[key]), str(entry.get("currency") or plan_currency(plan, norm))[:8]
        except (TypeError, ValueError):
            pass
    fallback = getattr(plan, "price_monthly_cents" if period == "monthly" else "price_yearly_cents", None)
    if fallback is not None:
        try:
            return int(fallback), str(getattr(plan, "currency", None) or DEFAULT_CURRENCY)[:8]
        except (TypeError, ValueError):
            return None, str(getattr(plan, "currency", None) or DEFAULT_CURRENCY)[:8]
    return None, plan_currency(plan, norm)


def is_pricing_configured(plan: Any, region: str | None = None) -> bool:
    """Есть ли хотя бы одна заданная (не-null) цена для региона; иначе placeholder."""
    monthly, _ = resolve_price(plan, "monthly", region)
    yearly, _ = resolve_price(plan, "yearly", region)
    return monthly is not None or yearly is not None


def _google_play_available(plan: Any) -> bool:
    """План можно купить через Google Play: есть product ID и настроен провайдер.

    Без credentials (service account + package + google-auth) ``false`` — честный
    сигнал клиенту, что Play-покупка недоступна (verify вернёт 503).
    """
    if not (plan.google_play_product_monthly or plan.google_play_product_yearly):
        return False
    try:  # локальный импорт, чтобы не создавать цикл plans ↔ providers
        from app.services.billing.providers.google_play import is_google_play_configured

        return bool(is_google_play_configured())
    except Exception:  # noqa: BLE001 - при любой проблеме считаем, что не настроено
        return False


def plan_public_dict(plan: Any, region: str | None = None, *, is_current: bool = False) -> dict[str, Any]:
    """Элемент ответа ``GET /billing/plans`` (см. EXTENSION_SPEC §2.4)."""
    norm = (region or "").strip().upper() or DEFAULT_REGION
    monthly, monthly_currency = resolve_price(plan, "monthly", norm)
    yearly, yearly_currency = resolve_price(plan, "yearly", norm)
    currency = monthly_currency if monthly is not None else yearly_currency
    return {
        "code": plan.code,
        "name": plan.name,
        "description": plan.description or "",
        "is_current": bool(is_current),
        "sort_order": int(plan.sort_order or 0),
        "price_monthly_cents": monthly,
        "price_yearly_cents": yearly,
        "currency": currency,
        "trial_days": int(plan.trial_days or 0),
        "features": dict(plan.features or {}),
        "limits": dict(plan.limits or {}),
        "pricing_configured": monthly is not None or yearly is not None,
        "google_play_available": _google_play_available(plan),
        "is_popular": plan.code in POPULAR_PLAN_CODES,
    }


# ---------------------------------------------------------------------------
# Чтение
# ---------------------------------------------------------------------------
async def list_plans(db: AsyncSession, *, include_inactive: bool = False) -> list[SubscriptionPlan]:
    stmt = select(SubscriptionPlan)
    if not include_inactive:
        stmt = stmt.where(SubscriptionPlan.is_active.is_(True))
    stmt = stmt.order_by(SubscriptionPlan.sort_order.asc(), SubscriptionPlan.code.asc())
    return list((await db.scalars(stmt)).all())


async def get_plan(db: AsyncSession, code: str) -> SubscriptionPlan | None:
    return await db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == str(code).strip().lower()))


async def get_plan_map(db: AsyncSession, *, include_inactive: bool = True) -> dict[str, SubscriptionPlan]:
    """``code → SubscriptionPlan`` (включая неактивные: старые подписки чтятся)."""
    rows = await list_plans(db, include_inactive=include_inactive)
    return {plan.code: plan for plan in rows}


async def require_plan(db: AsyncSession, code: str) -> SubscriptionPlan:
    plan = await get_plan(db, code)
    if plan is None:
        raise plan_not_found()
    return plan


async def list_plan_dicts(db: AsyncSession, *, include_inactive: bool = True) -> list[dict[str, Any]]:
    """Сериализованные тарифы для админки (включая неактивные)."""
    plans = await list_plans(db, include_inactive=include_inactive)
    return [plan_to_dict(plan) for plan in plans]


def plan_to_dict(plan: Any) -> dict[str, Any]:
    """Полное представление тарифа для админки (включая служебные поля)."""
    return {
        "id": str(plan.id),
        "code": plan.code,
        "name": plan.name,
        "description": plan.description or "",
        "sort_order": int(plan.sort_order or 0),
        "is_active": bool(plan.is_active),
        "currency": plan.currency,
        "price_monthly_cents": plan.price_monthly_cents,
        "price_yearly_cents": plan.price_yearly_cents,
        "trial_days": int(plan.trial_days or 0),
        "features": dict(plan.features or {}),
        "limits": dict(plan.limits or {}),
        "region_prices": plan.region_prices,
        "google_play_product_monthly": plan.google_play_product_monthly,
        "google_play_product_yearly": plan.google_play_product_yearly,
        "is_placeholder_pricing": bool(plan.is_placeholder_pricing),
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }


async def plans_response(
    db: AsyncSession, *, region: str | None = None, current_plan_code: str | None = None
) -> dict[str, Any]:
    """Ответ ``GET /billing/plans``: активные тарифы, цены с учётом региона."""
    norm = normalize_region(region)
    plans = await list_plans(db, include_inactive=False)
    out = [
        plan_public_dict(plan, norm, is_current=(current_plan_code is not None and plan.code == current_plan_code))
        for plan in plans
    ]
    # Валюта верхнего уровня: валюта первой реально заданной цены (region → plan),
    # иначе — валюта региона/первого тарифа (placeholder-режим).
    currency = DEFAULT_CURRENCY
    found_price_currency = False
    for plan in plans:
        for period in ("monthly", "yearly"):
            amount, cur = resolve_price(plan, period, norm)
            if amount is not None:
                currency = cur
                found_price_currency = True
                break
        if found_price_currency:
            break
    if not found_price_currency:
        for plan in plans:
            entry = (plan.region_prices or {}).get(norm) if isinstance(plan.region_prices, dict) else None
            if isinstance(entry, dict) and entry.get("currency"):
                currency = str(entry["currency"])[:8]
                break
            if plan.currency:
                currency = str(plan.currency)[:8]
                break
    return {"region": norm, "currency": currency, "plans": out}


# ---------------------------------------------------------------------------
# Валидация и обновление (админка)
# ---------------------------------------------------------------------------
def _err(field: str, message: str) -> BillingError:
    return validation_error(message, details=[{"field": field, "message": message}])


def _as_int(value: Any, field: str, *, minimum: int = 0, maximum: int = 2_000_000_000) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _err(field, "Ожидается целое число.")
    if value < minimum or value > maximum:
        raise _err(field, f"Допустимое значение: от {minimum} до {maximum}.")
    return value


def _as_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise _err(field, "Ожидается логическое значение (true/false).")
    return value


def _as_price(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _as_int(value, field, minimum=0)


def _as_str(value: Any, field: str, *, minimum: int = 1, maximum: int = 4000, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise _err(field, "Ожидается строка.")
    text = value.strip()
    if not text and not allow_empty:
        raise _err(field, "Значение не может быть пустым.")
    if len(text) > maximum:
        raise _err(field, f"Слишком длинное значение (максимум {maximum} симв.).")
    if len(text) < minimum and not allow_empty:
        raise _err(field, f"Слишком короткое значение (минимум {minimum} симв.).")
    return text


def _validate_features(value: Any) -> dict[str, bool]:
    if not isinstance(value, dict):
        raise _err("features", "Ожидается объект {признак: true/false}.")
    if len(value) > 50:
        raise _err("features", "Слишком много признаков (максимум 50).")
    out: dict[str, bool] = {}
    for key, flag in value.items():
        if not isinstance(key, str) or not key.strip() or len(key) > 64:
            raise _err("features", "Имя признака — строка до 64 символов.")
        if not isinstance(flag, bool):
            raise _err(f"features.{key}", "Значение признака должно быть true/false.")
        out[key.strip()] = flag
    return out


def _validate_limits(value: Any) -> dict[str, int | float]:
    if not isinstance(value, dict):
        raise _err("limits", "Ожидается объект {лимит: число}.")
    if len(value) > 50:
        raise _err("limits", "Слишком много лимитов (максимум 50).")
    int_keys = {
        "ai_messages_per_day",
        "ai_messages_per_month",
        "diagnostics_per_month",
        "catalog_attempts_per_day",
        "max_children",
        "history_days",
        "max_subjects",
    }
    out: dict[str, int | float] = {}
    for key, raw in value.items():
        if not isinstance(key, str) or not key.strip() or len(key) > 64:
            raise _err("limits", "Имя лимита — строка до 64 символов.")
        name = key.strip()
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise _err(f"limits.{name}", "Значение лимита должно быть числом.")
        if isinstance(raw, float) and (math.isnan(raw) or math.isinf(raw)):
            raise _err(f"limits.{name}", "Значение лимита должно быть конечным числом.")
        if raw < 0:
            raise _err(f"limits.{name}", "Значение лимита не может быть отрицательным.")
        if name in int_keys:
            if isinstance(raw, float) and not raw.is_integer():
                raise _err(f"limits.{name}", "Ожидается целое число.")
            out[name] = int(raw)
        else:
            out[name] = raw
    return out


def _validate_region_prices(value: Any, *, default_currency: str = DEFAULT_CURRENCY) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _err("region_prices", "Ожидается объект {регион: {currency, monthly_cents, yearly_cents}}.")
    out: dict[str, Any] = {}
    for region, entry in value.items():
        norm = str(region).strip().upper()
        if not norm or len(norm) > 8 or not norm.replace("-", "").isalnum():
            raise _err("region_prices", "Код региона — 2–8 латинских букв/цифр.")
        if not isinstance(entry, dict):
            raise _err(f"region_prices.{norm}", "Ожидается объект с ценами региона.")
        unknown = set(entry) - {"currency", "monthly_cents", "yearly_cents"}
        if unknown:
            raise _err(
                f"region_prices.{norm}",
                "Допустимые поля: currency, monthly_cents, yearly_cents.",
            )
        currency = entry.get("currency") or default_currency
        if not isinstance(currency, str) or not (1 <= len(currency.strip()) <= 8):
            raise _err(f"region_prices.{norm}.currency", "Валюта — код ISO-4217 до 8 символов.")
        out[norm] = {
            "currency": currency.strip().upper(),
            "monthly_cents": _as_price(entry.get("monthly_cents"), f"region_prices.{norm}.monthly_cents"),
            "yearly_cents": _as_price(entry.get("yearly_cents"), f"region_prices.{norm}.yearly_cents"),
        }
    return out


def validate_plan_update(data: Any) -> dict[str, Any]:
    """Провалидировать PATCH-данные тарифа → нормализованный dict для setattr."""
    if not isinstance(data, dict) or not data:
        raise validation_error(
            "Нужно хотя бы одно поле тарифа для изменения.",
            details=[{"field": "body", "message": "Передайте хотя бы одно поле."}],
        )
    unknown = sorted(set(data) - PLAN_UPDATABLE_FIELDS)
    if unknown:
        raise validation_error(
            "Некорректные поля тарифа.",
            details=[{"field": key, "message": "Поле нельзя изменить через этот эндпоинт."} for key in unknown],
        )
    clean: dict[str, Any] = {}
    if "name" in data:
        clean["name"] = _as_str(data["name"], "name", minimum=1, maximum=80)
    if "description" in data:
        raw = data["description"]
        if raw is None:
            raw = ""
        clean["description"] = _as_str(raw, "description", maximum=4000, allow_empty=True)
    if "sort_order" in data:
        clean["sort_order"] = _as_int(data["sort_order"], "sort_order", maximum=10000)
    if "is_active" in data:
        clean["is_active"] = _as_bool(data["is_active"], "is_active")
    if "currency" in data:
        currency = _as_str(data["currency"], "currency", maximum=8).upper()
        clean["currency"] = currency
    if "price_monthly_cents" in data:
        clean["price_monthly_cents"] = _as_price(data["price_monthly_cents"], "price_monthly_cents")
    if "price_yearly_cents" in data:
        clean["price_yearly_cents"] = _as_price(data["price_yearly_cents"], "price_yearly_cents")
    if "trial_days" in data:
        clean["trial_days"] = _as_int(data["trial_days"], "trial_days", maximum=365)
    if "features" in data:
        clean["features"] = _validate_features(data["features"])
    if "limits" in data:
        clean["limits"] = _validate_limits(data["limits"])
    if "region_prices" in data:
        clean["region_prices"] = _validate_region_prices(data["region_prices"])
    for field in ("google_play_product_monthly", "google_play_product_yearly"):
        if field in data:
            raw = data[field]
            if raw is None or raw == "":
                clean[field] = None
            else:
                clean[field] = _as_str(raw, field, maximum=100)
    if "is_placeholder_pricing" in data:
        clean["is_placeholder_pricing"] = _as_bool(data["is_placeholder_pricing"], "is_placeholder_pricing")
    if not clean:
        raise validation_error(
            "Нужно хотя бы одно поле тарифа для изменения.",
            details=[{"field": "body", "message": "Передайте хотя бы одно поле."}],
        )
    return clean


async def update_plan(db: AsyncSession, code: str, data: dict[str, Any], *, commit: bool = True) -> SubscriptionPlan:
    """PATCH тарифа: валидация + сохранение. Неизвестный код → 404."""
    plan = await get_plan(db, code)
    if plan is None:
        raise plan_not_found()
    clean = validate_plan_update(data)
    for field, value in clean.items():
        setattr(plan, field, value)
    await db.flush()
    if commit:
        await db.commit()
        await db.refresh(plan)
    return plan


# ---------------------------------------------------------------------------
# Content / seed
# ---------------------------------------------------------------------------
def load_plans_content(path: str | Path | None = None) -> dict[str, Any]:
    """Прочитать и минимально провалидировать ``content/plans.json``."""
    file_path = Path(path) if path is not None else DEFAULT_PLANS_PATH
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Файл тарифов не найден: {file_path}") from exc
    except ValueError as exc:
        raise ValueError(f"Некорректный JSON тарифов: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("plans"), list):
        raise ValueError("plans.json: ожидается объект с массивом plans.")
    codes = [str(item.get("code") or "") for item in data["plans"] if isinstance(item, dict)]
    if set(codes) != set(PLAN_CODES) or len(codes) != len(PLAN_CODES):
        raise ValueError("plans.json: должны быть ровно тарифы free, pro и family.")
    for item in data["plans"]:
        if not isinstance(item, dict):
            raise ValueError("plans.json: элемент plans должен быть объектом.")
        code = item.get("code")
        if not item.get("name"):
            raise ValueError(f"plans.json: у тарифа {code} нет name.")
        features = item.get("features")
        limits = item.get("limits")
        if not isinstance(features, dict) or set(features) != set(PLAN_FEATURE_KEYS):
            raise ValueError(f"plans.json: у тарифа {code} неполный/некорректный набор features.")
        if not isinstance(limits, dict) or set(limits) != set(PLAN_LIMIT_KEYS):
            raise ValueError(f"plans.json: у тарифа {code} неполный/некорректный набор limits.")
    return data


def _plan_row_from_content(raw: dict[str, Any], defaults: dict[str, Any]) -> SubscriptionPlan:
    """Собрать строку SubscriptionPlan из элемента content (без валидации полей БД)."""
    code = str(raw["code"]).strip().lower()
    features = _validate_features(raw.get("features") or {})
    limits = _validate_limits(raw.get("limits") or {})
    region_prices = _validate_region_prices(raw.get("region_prices"))
    return SubscriptionPlan(
        id=plan_uuid(code),
        code=code,
        name=str(raw.get("name") or code)[:80],
        description=str(raw.get("description") or ""),
        sort_order=int(raw.get("sort_order", defaults.get("sort_order", 0)) or 0),
        is_active=bool(raw.get("is_active", True)),
        currency=str(raw.get("currency") or defaults.get("currency") or DEFAULT_CURRENCY)[:8],
        price_monthly_cents=raw.get("price_monthly_cents"),
        price_yearly_cents=raw.get("price_yearly_cents"),
        trial_days=int(raw.get("trial_days", 0) or 0),
        features=features,
        limits=limits,
        region_prices=region_prices,
        google_play_product_monthly=raw.get("google_play_product_monthly") or None,
        google_play_product_yearly=raw.get("google_play_product_yearly") or None,
        is_placeholder_pricing=bool(
            raw.get("is_placeholder_pricing", defaults.get("is_placeholder_pricing", True))
        ),
    )


async def seed_plans(
    db: AsyncSession,
    *,
    content_path: str | Path | None = None,
    commit: bool = False,
) -> dict[str, Any]:
    """Идемпотентно добавить отсутствующие тарифы из content (insert missing only).

    Существующие строки НЕ перезаписываются: правки цен/лимитов через админку
    сохраняются при повторном seed. ``flush``/``commit`` — по флагу ``commit``
    (db.seed вызывает с ``commit=False`` и коммитит сам).
    """
    data = load_plans_content(content_path)
    defaults = {k: v for k, v in data.items() if k != "plans"}
    existing = {plan.code for plan in await list_plans(db, include_inactive=True)}
    inserted: list[str] = []
    skipped: list[str] = []
    for raw in data["plans"]:
        code = str(raw["code"]).strip().lower()
        if code in existing:
            skipped.append(code)
            continue
        db.add(_plan_row_from_content(raw, defaults))
        inserted.append(code)
    if inserted:
        await db.flush()
    if commit:
        await db.commit()
    return {
        "inserted": len(inserted),
        "existing": len(skipped),
        "inserted_codes": inserted,
        "skipped_codes": skipped,
        "total": len(data["plans"]),
    }


__all__ = [
    "DEFAULT_PLANS_PATH",
    "PLAN_CODES",
    "PLAN_FEATURE_KEYS",
    "PLAN_LIMIT_KEYS",
    "PLAN_RANK",
    "POPULAR_PLAN_CODES",
    "PLAN_UPDATABLE_FIELDS",
    "get_plan",
    "get_plan_map",
    "is_pricing_configured",
    "list_plan_dicts",
    "list_plans",
    "load_plans_content",
    "normalize_region",
    "plan_currency",
    "plan_public_dict",
    "plan_rank",
    "plan_to_dict",
    "plan_uuid",
    "plans_response",
    "require_plan",
    "resolve_price",
    "seed_plans",
    "update_plan",
    "validate_plan_update",
]
