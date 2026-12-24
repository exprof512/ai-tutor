"""Ошибки AI-слоя.

Иерархия намеренно простая: сервис тьютора/интеграции ловит ``AIError`` и
маппит его в единый error-envelope API (``ai_not_configured`` -> 503,
``ai_unavailable`` -> 503, ``ai_invalid_response`` -> 502).

Важно: сообщения об ошибках никогда не содержат API-ключ и не включают
сырой ответ модели/провайдера целиком.
"""

from __future__ import annotations


class AIError(Exception):
    """Базовая ошибка AI-слоя."""

    code: str = "ai_unavailable"
    http_status: int = 503
    retryable: bool = True

    def __init__(
        self,
        message: str = "ИИ-сервис временно недоступен.",
        *,
        code: str | None = None,
        http_status: int | None = None,
        detail: str | None = None,
        provider_status: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        # ``detail`` — короткая техническая метка для логов (не для клиента).
        self.detail = detail
        self.provider_status = provider_status
        self.retry_after_seconds = retry_after_seconds


class AINotConfigured(AIError):
    """Провайдер/ключ не настроены (или ключ отклонён провайдером)."""

    code = "ai_not_configured"
    http_status = 503
    retryable = False


class AIUnavailable(AIError):
    """Провайдер недоступен после всех повторов (сеть/таймаут/5xx/429)."""

    code = "ai_unavailable"
    http_status = 503
    retryable = True


class AIInvalidResponse(AIError):
    """Модель вернула пустой/невалидный JSON или ответ не прошёл схему."""

    code = "ai_invalid_response"
    http_status = 502
    retryable = False


class AIResponseGuardError(AIError):
    """Структурно валидный ответ нарушил серверное правило (например, утечка ответа).

    Используется внутри агентов; наружу обычно не выходит — агент делает
    безопасный fallback. Наследуется от AIError для единообразия.
    """

    code = "ai_invalid_response"
    http_status = 502
    retryable = False


__all__ = [
    "AIError",
    "AINotConfigured",
    "AIUnavailable",
    "AIInvalidResponse",
    "AIResponseGuardError",
]
