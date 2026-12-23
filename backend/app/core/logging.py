"""Структурное логирование с редактированием секретов.

Все логи приложения — JSON-строки (``LOG_JSON=true``). Перед записью из
сообщения и полей удаляются JWT, Bearer-токены, пароли, API-ключи и
частично маскируются email-адреса. Сырые тела запросов и заголовки
никогда не логируются.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any

REDACTED = "[REDACTED]"

_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=\-]+")
_SECRET_KV_RE = re.compile(
    r"""(?i)(["']?(?:password|passwd|pwd|secret|token|access_token|refresh_token"""
    r"""|authorization|api_key|jwt_secret|secret_key|client_secret)["']?\s*[:=]\s*["']?)"""
    r"""([^"'\s,;&}]+)"""
)
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}")
_QUERY_TOKEN_RE = re.compile(r"(?i)([?&](?:token|access_token|refresh_token|key|api_key)=)[^&\s]+")
_EMAIL_RE = re.compile(r"([A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]*(@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})")

# Ключи, значения которых вырезаются целиком (даже если значение не похоже на токен).
_SENSITIVE_KEYS = {
    "password",
    "passwd",
    "password_hash",
    "hashed_password",
    "secret",
    "secret_key",
    "jwt_secret",
    "token",
    "access_token",
    "refresh_token",
    "authorization",
    "api_key",
    "deepseek_api_key",
    "qdrant_api_key",
    "redis_password",
    "client_secret",
    "cookie",
    "set-cookie",
}


def redact_text(text: str) -> str:
    """Замаскировать секреты в произвольной строке."""
    if not text:
        return text
    try:
        result = _JWT_RE.sub(REDACTED, text)
        result = _BEARER_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", result)
        result = _SECRET_KV_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", result)
        result = _SK_RE.sub(REDACTED, result)
        result = _QUERY_TOKEN_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", result)
        # email: оставляем первый символ локальной части и домен
        result = _EMAIL_RE.sub(lambda m: f"{m.group(1)}***{m.group(2)}", result)
        return result
    except Exception:  # pragma: no cover - защитный fallback
        return REDACTED


def redact_value(value: Any, *, _depth: int = 0) -> Any:
    """Рекурсивно замаскировать значения чувствительных ключей."""
    if _depth > 6:
        return "[TRUNCATED]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if key_str.lower() in _SENSITIVE_KEYS:
                result[key_str] = REDACTED
            else:
                result[key_str] = redact_value(item, _depth=_depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        return [redact_value(item, _depth=_depth + 1) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    """JSON-формат для структурных логов."""

    _RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()) | {
        "message",
        "asctime",
        "taskName",
    }

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }
        for key, value in record.__dict__.items():
            if key in self._RESERVED or key.startswith("_"):
                continue
            payload[key] = redact_value(value)
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        try:
            return json.dumps(payload, ensure_ascii=False, default=str)
        except Exception:  # pragma: no cover
            return json.dumps(
                {"ts": payload["ts"], "level": record.levelname, "message": "[unserializable log record]"}
            )


class RedactingTextFormatter(logging.Formatter):
    """Текстовый формат (для локальной отладки) с тем же редактированием."""

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        message = redact_text(super().format(record))
        return message


def configure_logging(level: str = "INFO", *, json_logs: bool = True) -> None:
    """Настроить корневой логгер и перенаправить uvicorn в общий поток."""
    root = logging.getLogger()
    numeric_level = getattr(logging, str(level).upper(), logging.INFO)
    root.setLevel(numeric_level)

    for handler in list(root.handlers):
        root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        JsonFormatter()
        if json_logs
        else RedactingTextFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root.addHandler(handler)

    # uvicorn по умолчанию ставит собственные обработчики; направляем их в root,
    # чтобы все строки были JSON и проходили редактирование.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
        logger.setLevel(numeric_level)

    # Шумные HTTP-клиенты — предупреждения и выше.
    for name in ("httpx", "httpcore", "qdrant_client", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)


def get_logger(name: str = "exam_tutor") -> logging.Logger:
    return logging.getLogger(name)


__all__ = [
    "JsonFormatter",
    "RedactingTextFormatter",
    "configure_logging",
    "get_logger",
    "redact_text",
    "redact_value",
]
