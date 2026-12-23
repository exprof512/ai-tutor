"""Pydantic-схемы административной панели: запросы и ответы входа/аудита."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import ORMModel
from app.schemas.feedback import (
    AiReportStatus,
    QualityEventStatus,
    TicketPriority,
    TicketStatus,
)

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
AdminRole = Literal["superadmin", "support", "analyst", "content_manager"]


class AdminLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        email = value.strip().lower()
        if "@" not in email or email.startswith("@") or email.endswith("@"):
            raise ValueError("Некорректный email.")
        return email


class AdminOut(ORMModel):
    id: UUID
    email: str
    display_name: str
    role: str
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime


class AdminLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    admin: AdminOut


class AdminAuditLogOut(ORMModel):
    id: UUID
    admin_id: UUID | None = None
    admin_email: str
    action: str
    entity_type: str
    entity_id: str | None = None
    details: Any | None = None
    ip_address: str | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------
class AdminTicketReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=4000)
    status: TicketStatus | None = None
    is_internal_note: bool = False


class AdminTicketPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: TicketStatus
    priority: TicketPriority | None = None


# ---------------------------------------------------------------------------
# Reviews / feedback / AI reports / quality events
# ---------------------------------------------------------------------------
class AdminReviewPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["published", "hidden"]
    moderation_note: str | None = Field(default=None, max_length=1000)


class AdminFeedbackPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["reviewed", "archived"]
    admin_note: str | None = Field(default=None, max_length=2000)


class AdminAiReportPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["reviewed", "resolved", "dismissed"]
    admin_note: str | None = Field(default=None, max_length=2000)


class AdminQualityEventPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["reviewed", "resolved"]


# ---------------------------------------------------------------------------
# Billing administration
# ---------------------------------------------------------------------------
class RegionPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: str = Field(default="RUB", min_length=3, max_length=8)
    monthly_cents: int | None = Field(default=None, ge=0, le=10**12)
    yearly_cents: int | None = Field(default=None, ge=0, le=10**12)

    @field_validator("currency")
    @classmethod
    def _normalize_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not (3 <= len(cleaned) <= 8) or not cleaned.isalpha():
            raise ValueError("Валюта — код ISO-4217 из 3–8 латинских букв.")
        return cleaned


_PLAN_NULLABLE_FIELDS = {
    "price_monthly_cents",
    "price_yearly_cents",
    "region_prices",
    "google_play_product_monthly",
    "google_play_product_yearly",
    "description",
}
_FEATURE_KEY_MAX = 64
_LIMIT_KEY_MAX = 64
_PLAN_MAX_MAP_KEYS = 50
_PLAN_JSON_MAX_BYTES = 32_768


class AdminPlanPatchRequest(BaseModel):
    """PATCH тарифа. ``code`` не меняется (extra=forbid)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=4000)
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    price_monthly_cents: int | None = Field(default=None, ge=0, le=10**12)
    price_yearly_cents: int | None = Field(default=None, ge=0, le=10**12)
    trial_days: int | None = Field(default=None, ge=0, le=365)
    features: dict[str, bool] | None = None
    limits: dict[str, int | float] | None = None
    region_prices: dict[str, RegionPrice] | None = None
    sort_order: int | None = Field(default=None, ge=0, le=10_000)
    is_active: bool | None = None
    is_placeholder_pricing: bool | None = None
    google_play_product_monthly: str | None = Field(default=None, max_length=100)
    google_play_product_yearly: str | None = Field(default=None, max_length=100)

    @field_validator("name", "currency")
    @classmethod
    def _strip_required_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Поле не может быть пустым.")
        return cleaned

    @field_validator("currency")
    @classmethod
    def _upper_currency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip().upper()

    @field_validator("google_play_product_monthly", "google_play_product_yearly")
    @classmethod
    def _strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("features", mode="before")
    @classmethod
    def _validate_features(cls, value: Any) -> Any:
        """Строгая проверка до lax-коэрции Pydantic (\"yes\" не станет True)."""
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("features должен быть объектом {признак: true/false}.")
        if len(value) > _PLAN_MAX_MAP_KEYS:
            raise ValueError("Слишком много признаков (features).")
        for key, flag in value.items():
            if not isinstance(key, str) or not key.strip() or len(key) > _FEATURE_KEY_MAX:
                raise ValueError(f"Некорректный ключ признака: {key!r}.")
            if not isinstance(flag, bool):
                raise ValueError(f"Признак '{key}' должен быть true/false.")
        return value

    @field_validator("limits", mode="before")
    @classmethod
    def _validate_limits(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("limits должен быть объектом {лимит: число}.")
        if len(value) > _PLAN_MAX_MAP_KEYS:
            raise ValueError("Слишком много лимитов (limits).")
        for key, raw in value.items():
            if not isinstance(key, str) or not key.strip() or len(key) > _LIMIT_KEY_MAX:
                raise ValueError(f"Некорректный ключ лимита: {key!r}.")
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValueError(f"Лимит '{key}' должен быть числом.")
            if not math.isfinite(float(raw)) or float(raw) < 0:
                raise ValueError(f"Лимит '{key}' должен быть неотрицательным числом.")
        return value

    @field_validator("region_prices")
    @classmethod
    def _validate_regions(cls, value: dict[str, RegionPrice] | None) -> dict[str, RegionPrice] | None:
        if value is None:
            return None
        if len(value) > _PLAN_MAX_MAP_KEYS:
            raise ValueError("Слишком много регионов (region_prices).")
        for code, price in value.items():
            if (
                not isinstance(code, str)
                or not (2 <= len(code) <= 8)
                or not code.replace("-", "").isalnum()
                or code != code.upper()
            ):
                raise ValueError(
                    f"Код региона — 2–8 заглавных латинских букв/цифр (например RU): {code!r}."
                )
            currency = price.currency.strip().upper()
            if len(currency) < 3 or not currency.isalpha():
                raise ValueError(f"Некорректная валюта для региона {code}.")
        return value

    @field_validator("region_prices", mode="before")
    @classmethod
    def _normalize_region_prices(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("region_prices должен быть объектом.")
        normalized: dict[str, Any] = {}
        for code, raw in value.items():
            if not isinstance(raw, dict):
                raise ValueError(f"region_prices.{code} должен быть объектом.")
            item = dict(raw)
            if "currency" in item:
                if not isinstance(item["currency"], str):
                    raise ValueError(f"region_prices.{code}.currency должен быть строкой.")
                item["currency"] = item["currency"].strip().upper()
            for money_key in ("monthly_cents", "yearly_cents"):
                if money_key in item and item[money_key] is not None:
                    money = item[money_key]
                    if isinstance(money, bool) or not isinstance(money, int):
                        raise ValueError(
                            f"region_prices.{code}.{money_key} должен быть целым числом или null."
                        )
                    if money < 0:
                        raise ValueError(
                            f"region_prices.{code}.{money_key} не может быть отрицательным."
                        )
            normalized[str(code).strip()] = item
        return normalized

    @model_validator(mode="after")
    def _validate_patch(self) -> "AdminPlanPatchRequest":
        if not self.model_fields_set:
            raise ValueError("Нет полей для обновления.")
        for field in self.model_fields_set:
            if field not in _PLAN_NULLABLE_FIELDS and getattr(self, field) is None:
                raise ValueError(f"Поле '{field}' не может быть null.")
        payload = self.model_dump(mode="json", exclude_unset=True)
        total = 0
        for key in ("features", "limits", "region_prices"):
            if payload.get(key) is not None:
                total += len(str(payload[key]).encode("utf-8"))
        if total > _PLAN_JSON_MAX_BYTES:
            raise ValueError("Слишком большой объём JSON-настроек тарифа.")
        return self


class AdminSubscriptionCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    immediate: bool = False
    reason: str | None = Field(default=None, max_length=500)


class AdminSubscriptionRefundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str | None = Field(default=None, max_length=500)
    amount_cents: int | None = Field(default=None, ge=0, le=10**12)


# ---------------------------------------------------------------------------
# Materials / verification
# ---------------------------------------------------------------------------
_MATERIAL_NULLABLE_FIELDS = {"criteria"}


class AdminMaterialTaskPatchRequest(BaseModel):
    """PATCH задания: только разрешённые поля; остальное — extra=forbid."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: str | None = Field(default=None, min_length=1, max_length=10_000)
    solution: str | None = Field(default=None, min_length=1, max_length=20_000)
    concept_explanation: str | None = Field(default=None, min_length=1, max_length=20_000)
    hint_ladder: list[str] | None = Field(default=None, min_length=1, max_length=8)
    correct_answer: str | None = Field(default=None, min_length=1, max_length=255)
    is_verified: bool | None = None
    criteria: dict[str, Any] | None = None

    @field_validator("hint_ladder")
    @classmethod
    def _validate_hints(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned: list[str] = []
        for hint in value:
            text = (hint or "").strip()
            if not text:
                raise ValueError("Подсказка не может быть пустой.")
            if len(text) > 1000:
                raise ValueError("Подсказка слишком длинная (максимум 1000 симв.).")
            cleaned.append(text)
        if not cleaned:
            raise ValueError("Нужна хотя бы одна подсказка.")
        return cleaned

    @field_validator("criteria")
    @classmethod
    def _validate_criteria(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        if len(str(value).encode("utf-8")) > 10_000:
            raise ValueError("Слишком большой объём criteria.")
        if "max_score" in value and value["max_score"] is not None:
            max_score = value["max_score"]
            if isinstance(max_score, bool) or not isinstance(max_score, (int, float)):
                raise ValueError("criteria.max_score должен быть числом.")
            if not math.isfinite(float(max_score)) or float(max_score) < 0:
                raise ValueError("criteria.max_score должен быть неотрицательным числом.")
        if "levels" in value and value["levels"] is not None:
            levels = value["levels"]
            if not isinstance(levels, list):
                raise ValueError("criteria.levels должен быть массивом.")
            for level in levels:
                if not isinstance(level, dict):
                    raise ValueError("criteria.levels[] должен быть объектом.")
                score = level.get("score")
                if score is not None and (
                    isinstance(score, bool) or not isinstance(score, (int, float))
                ):
                    raise ValueError("criteria.levels[].score должен быть числом.")
                text = level.get("text")
                if text is not None and not isinstance(text, str):
                    raise ValueError("criteria.levels[].text должен быть строкой.")
        return value

    @model_validator(mode="after")
    def _validate_patch(self) -> "AdminMaterialTaskPatchRequest":
        if not self.model_fields_set:
            raise ValueError("Нет полей для обновления.")
        for field in self.model_fields_set:
            if field not in _MATERIAL_NULLABLE_FIELDS and getattr(self, field) is None:
                raise ValueError(f"Поле '{field}' не может быть null.")
        return self


_RULE_TYPES = {
    "sympy_expression",
    "equation_roots",
    "symbolic_equivalence",
    "numeric_tolerance",
    "criteria_check",
    "domain_check",
}
_RULE_NULLABLE_FIELDS = {"expression", "variable", "expected", "config", "description"}


class AdminVerificationRulePatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    is_active: bool | None = None
    expression: str | None = Field(default=None, max_length=10_000)
    variable: str | None = Field(default=None, max_length=16)
    expected: Any | None = None
    config: dict[str, Any] | None = None
    description: str | None = Field(default=None, max_length=2000)
    source: Literal["authored", "official", "admin"] | None = None
    rule_type: Literal[
        "sympy_expression",
        "equation_roots",
        "symbolic_equivalence",
        "numeric_tolerance",
        "criteria_check",
        "domain_check",
    ] | None = None
    subject_code: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator("expression", "variable", "description")
    @classmethod
    def _blank_to_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @field_validator("expected")
    @classmethod
    def _validate_expected(cls, value: Any | None) -> Any | None:
        if value is not None:
            try:
                encoded = str(value)
            except Exception as exc:  # pragma: no cover
                raise ValueError("Некорректное значение expected.") from exc
            if len(encoded.encode("utf-8")) > 32_768:
                raise ValueError("Слишком большой объём expected.")
        return value

    @field_validator("config")
    @classmethod
    def _validate_config(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is not None and len(str(value).encode("utf-8")) > 32_768:
            raise ValueError("Слишком большой объём config.")
        return value

    @model_validator(mode="after")
    def _validate_patch(self) -> "AdminVerificationRulePatchRequest":
        if not self.model_fields_set:
            raise ValueError("Нет полей для обновления.")
        for field in self.model_fields_set:
            if field not in _RULE_NULLABLE_FIELDS and getattr(self, field) is None:
                raise ValueError(f"Поле '{field}' не может быть null.")
        return self


class AdminManualReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    is_correct: bool
    note: str | None = Field(default=None, max_length=2000)


__all__ = [
    "AdminAiReportPatchRequest",
    "AdminAuditLogOut",
    "AdminFeedbackPatchRequest",
    "AdminLoginRequest",
    "AdminLoginResponse",
    "AdminManualReviewRequest",
    "AdminMaterialTaskPatchRequest",
    "AdminOut",
    "AdminPlanPatchRequest",
    "AdminQualityEventPatchRequest",
    "AdminReviewPatchRequest",
    "AdminRole",
    "AdminSubscriptionCancelRequest",
    "AdminSubscriptionRefundRequest",
    "AdminTicketPatchRequest",
    "AdminTicketReplyRequest",
    "AdminVerificationRulePatchRequest",
    "AiReportStatus",
    "QualityEventStatus",
    "RegionPrice",
    "TicketStatus",
]
