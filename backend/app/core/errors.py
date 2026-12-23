"""Единый формат ошибок API и доменные исключения.

Все ошибки возвращаются как ``{"error": {"code", "message", "details"?}}``.
Коды и статусы — из docs/API.md.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

# Человекочитаемые сообщения для типов ошибок Pydantic v2.
_PYDANTIC_MESSAGES: dict[str, str] = {
    "missing": "Обязательное поле.",
    "extra_forbidden": "Лишнее поле.",
    "string_type": "Ожидается строка.",
    "int_type": "Ожидается целое число.",
    "int_parsing": "Ожидается целое число.",
    "int_from_float": "Ожидается целое число.",
    "float_type": "Ожидается число.",
    "float_parsing": "Ожидается число.",
    "bool_type": "Ожидается логическое значение.",
    "bool_parsing": "Ожидается логическое значение.",
    "literal_error": "Недопустимое значение.",
    "enum": "Недопустимое значение.",
    "uuid_type": "Некорректный идентификатор.",
    "uuid_parsing": "Некорректный идентификатор.",
    "uuid_version": "Некорректный идентификатор.",
    "date_type": "Ожидается дата в формате YYYY-MM-DD.",
    "date_parsing": "Ожидается дата в формате YYYY-MM-DD.",
    "date_from_datetime_parsing": "Ожидается дата в формате YYYY-MM-DD.",
    "datetime_parsing": "Ожидается дата и время в формате ISO 8601.",
    "list_type": "Ожидается список.",
    "dict_type": "Ожидается объект.",
    "json_invalid": "Некорректный JSON.",
    "json_type": "Некорректный JSON.",
    "string_unicode": "Некорректная строка.",
    "too_long": "Слишком длинное значение.",
    "too_short": "Слишком короткое значение.",
}


class AppError(Exception):
    """Доменная ошибка с кодом из контракта."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: Sequence[Mapping[str, Any]] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code)
        self.details = [dict(item) for item in details] if details else None
        self.headers = dict(headers) if headers else None

    def to_envelope(self) -> dict[str, Any]:
        return error_envelope(self.code, self.message, self.details)


def error_envelope(
    code: str,
    message: str,
    details: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Собрать тело ответа-ошибки."""
    error: dict[str, Any] = {"code": code, "message": message}
    if details:
        error["details"] = [dict(item) for item in details]
    return {"error": error}


# ---------------------------------------------------------------------------
# Хелперы для частых ошибок
# ---------------------------------------------------------------------------
def bad_request(message: str = "Некорректный запрос.", details: Sequence[Mapping[str, Any]] | None = None) -> AppError:
    return AppError("bad_request", message, 400, details=details)


def unauthorized(message: str = "Требуется авторизация.", code: str = "unauthorized") -> AppError:
    return AppError(code, message, 401, headers={"WWW-Authenticate": "Bearer"})


def invalid_credentials() -> AppError:
    return AppError("invalid_credentials", "Неверный email или пароль.", 401)


def invalid_refresh_token() -> AppError:
    return AppError("invalid_refresh_token", "Refresh-токен недействителен или истёк. Войдите снова.", 401)


def forbidden(message: str = "Доступ запрещён.") -> AppError:
    return AppError("forbidden", message, 403)


def not_found(code: str = "not_found", message: str = "Ресурс не найден.") -> AppError:
    return AppError(code, message, 404)


def conflict(code: str, message: str) -> AppError:
    return AppError(code, message, 409)


def validation_error(
    message: str = "Проверьте правильность заполнения полей.",
    details: Sequence[Mapping[str, Any]] | None = None,
) -> AppError:
    return AppError("validation_error", message, 422, details=details)


def rate_limited(retry_after: int, message: str = "Слишком много запросов. Попробуйте позже.") -> AppError:
    return AppError(
        "rate_limited",
        message,
        429,
        headers={"Retry-After": str(max(1, int(retry_after)))},
    )


# ---------------------------------------------------------------------------
# Локализация ошибок Pydantic
# ---------------------------------------------------------------------------
def _field_name(loc: Iterable[Any]) -> str:
    return ".".join(str(part) for part in loc)


def localized_validation_message(err: Mapping[str, Any]) -> str:
    """Русское сообщение для одной ошибки Pydantic."""
    err_type = str(err.get("type", ""))
    ctx = err.get("ctx") or {}
    loc = list(err.get("loc") or [])
    field = str(loc[-1]) if loc else ""

    if err_type in {"string_too_short", "too_short"}:
        minimum = ctx.get("min_length", ctx.get("min_length", ctx.get("limit_value")))
        return f"Слишком короткая строка (минимум {minimum} симв.)." if minimum is not None else "Слишком короткая строка."
    if err_type in {"string_too_long", "too_long"}:
        maximum = ctx.get("max_length", ctx.get("limit_value"))
        return f"Слишком длинная строка (максимум {maximum} симв.)." if maximum is not None else "Слишком длинная строка."
    if err_type in {"greater_than_equal", "greater_than"}:
        limit = ctx.get("ge", ctx.get("gt"))
        return f"Значение должно быть не меньше {limit}."
    if err_type in {"less_than_equal", "less_than"}:
        limit = ctx.get("le", ctx.get("lt"))
        return f"Значение должно быть не больше {limit}."
    if err_type == "value_error":
        if field in {"email", "login_email"}:
            return "Некорректный email."
        if field == "password" and "email" in str(ctx.get("error", "")).lower():
            return "Некорректный email."
        error = ctx.get("error")
        if error is not None:
            text = str(error)
            # ValueError("...") → "..."
            if text.startswith("Value error, "):
                text = text[len("Value error, ") :]
            return text
        msg = str(err.get("msg", "Некорректное значение."))
        return msg[len("Value error, ") :] if msg.startswith("Value error, ") else msg
    if err_type == "string_pattern_mismatch":
        return "Некорректный формат значения."
    if err_type == "finite_number":
        return "Ожидается конечное число."
    message = _PYDANTIC_MESSAGES.get(err_type)
    if message:
        return message
    msg = str(err.get("msg") or "Некорректное значение.")
    if msg.startswith("Value error, "):
        msg = msg[len("Value error, ") :]
    return msg


def validation_details(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Преобразовать ошибки Pydantic в список ``{field, message}``."""
    details: list[dict[str, str]] = []
    for err in errors:
        loc = list(err.get("loc") or [])
        field = _field_name(loc) or "body"
        details.append({"field": field, "message": localized_validation_message(err)})
    return details


__all__ = [
    "AppError",
    "bad_request",
    "conflict",
    "error_envelope",
    "forbidden",
    "invalid_credentials",
    "invalid_refresh_token",
    "localized_validation_message",
    "not_found",
    "rate_limited",
    "unauthorized",
    "validation_details",
    "validation_error",
]
