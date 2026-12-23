"""Общие OpenAPI-описания ошибок для роутеров."""

from __future__ import annotations

from app.schemas.common import ErrorResponse

UNAUTHORIZED_RESPONSE = {
    401: {"model": ErrorResponse, "description": "Неавторизован: нет/просрочен/некорректен access-токен."},
    429: {"model": ErrorResponse, "description": "Превышен лимит запросов (заголовок Retry-After)."},
}

PROTECTED_RESPONSES = {
    401: {"model": ErrorResponse, "description": "Неавторизован: нет/просрочен/некорректен access-токен."},
    422: {"model": ErrorResponse, "description": "Ошибка валидации (единый формат error)."},
    429: {"model": ErrorResponse, "description": "Превышен лимит запросов (заголовок Retry-After)."},
}

AUTH_RESPONSES = {
    422: {"model": ErrorResponse, "description": "Ошибка валидации (единый формат error)."},
    429: {"model": ErrorResponse, "description": "Превышен лимит запросов (заголовок Retry-After)."},
}

__all__ = ["AUTH_RESPONSES", "PROTECTED_RESPONSES", "UNAUTHORIZED_RESPONSE"]
