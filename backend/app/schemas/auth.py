"""Схемы аутентификации."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.users import UserMe


def _normalize_email(value: object) -> object:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if len(normalized) > 254:
            raise ValueError("Email слишком длинный (максимум 254 символа).")
        return normalized
    return value


def _check_password_strength(value: str) -> str:
    has_letter = any(ch.isalpha() for ch in value)
    has_digit = any(ch.isdigit() for ch in value)
    if not (has_letter and has_digit):
        raise ValueError("Пароль должен содержать хотя бы одну букву и одну цифру.")
    return value


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=2, max_length=60)
    # Extension v2: публичная регистрация — только ученик или родитель.
    # Администраторы живут в отдельной таблице admin_users; роль admin здесь
    # запрещена (Literal → 422 validation_error).
    role: Literal["student", "parent"] = "student"

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, value: object) -> object:
        return _normalize_email(value)

    @field_validator("display_name", mode="before")
    @classmethod
    def _display_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return _check_password_strength(value)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, value: object) -> object:
        return _normalize_email(value)


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1, max_length=4096)


class LogoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1, max_length=4096)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class AuthResponse(TokenPair):
    user: UserMe


__all__ = [
    "AuthResponse",
    "LoginRequest",
    "LogoutRequest",
    "RefreshRequest",
    "RegisterRequest",
    "TokenPair",
]
