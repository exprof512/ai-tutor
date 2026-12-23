"""Схемы пользователя и профиля."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.security import utcnow
from app.models.user import User, UserProfile


def _max_exam_date() -> date:
    today = utcnow().date()
    try:
        return today.replace(year=today.year + 2)
    except ValueError:  # 29 февраля
        return today.replace(year=today.year + 2, day=28)


class UserProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    exam_type: str
    subject_code: str
    target_score: int
    exam_date: date | None = None
    daily_minutes: int
    onboarding_completed: bool
    diagnostic_completed: bool
    updated_at: datetime


class UserMe(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    display_name: str
    role: str
    created_at: datetime
    profile: UserProfileOut | None = None

    @classmethod
    def from_orm_user(cls, user: User) -> "UserMe":
        profile: UserProfile | None = user.profile
        return cls(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=user.role,
            created_at=user.created_at,
            profile=UserProfileOut.model_validate(profile) if profile is not None else None,
        )


class UserUpdateRequest(BaseModel):
    """PATCH /users/me: все поля опциональны, но хотя бы одно."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=2, max_length=60)

    @field_validator("display_name", mode="before")
    @classmethod
    def _strip_display_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def _at_least_one(self) -> "UserUpdateRequest":
        if self.display_name is None:
            raise ValueError("Укажите хотя бы одно поле для изменения: display_name.")
        return self


class ProfileUpdateRequest(BaseModel):
    """PUT /users/me/profile: все поля обязательны, кроме exam_date."""

    model_config = ConfigDict(extra="forbid")

    exam_type: Literal["oge", "ege"]
    subject_code: str = Field(min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9_]*$")
    target_score: int
    exam_date: date | None = None
    daily_minutes: int

    @field_validator("subject_code", mode="before")
    @classmethod
    def _strip_subject(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("target_score")
    @classmethod
    def _check_target_score(cls, value: int, info) -> int:  # type: ignore[no-untyped-def]
        exam_type = info.data.get("exam_type")
        if exam_type == "oge" and not 4 <= value <= 31:
            raise ValueError("Для ОГЭ целевой балл должен быть от 4 до 31.")
        if exam_type == "ege" and not 7 <= value <= 32:
            raise ValueError("Для ЕГЭ (профиль) целевой балл должен быть от 7 до 32.")
        return value

    @field_validator("daily_minutes")
    @classmethod
    def _check_daily_minutes(cls, value: int) -> int:
        if not 15 <= value <= 240:
            raise ValueError("Ежедневная нагрузка должна быть от 15 до 240 минут.")
        return value

    @field_validator("exam_date")
    @classmethod
    def _check_exam_date(cls, value: date | None) -> date | None:
        if value is None:
            return None
        today = utcnow().date()
        if value <= today:
            raise ValueError("Дата экзамена должна быть в будущем.")
        if value > _max_exam_date():
            raise ValueError("Дата экзамена не может быть позже чем через два года.")
        return value


__all__ = ["ProfileUpdateRequest", "UserMe", "UserProfileOut", "UserUpdateRequest"]
