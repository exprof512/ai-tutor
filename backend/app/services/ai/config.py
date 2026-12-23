"""Настройки AI-слоя.

Единый источник — переменные окружения и ``app.core.config.Settings``.
Чтобы AI-слой можно было разрабатывать и тестировать независимо от
backend-core, значения читаются так:

1. ``app.core.config.get_settings()`` (если поле есть и не None);
2. иначе ``os.environ[ENV_NAME]``;
3. иначе значение по умолчанию.

Это не второй конфиг: имена env совпадают с ``.env.example`` и
``Settings``. Дублирование нужно только как fallback на случай, если
поле ещё не добавлено в ``Settings``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any


def _core_settings() -> Any | None:
    try:  # pragma: no cover - зависит от backend-core
        from app.core.config import get_settings  # type: ignore

        return get_settings()
    except Exception:
        return None


def _lookup(name: str, default: Any, *, cast: type = str) -> Any:
    """Достаёт значение из core Settings или env с приведением типа."""
    settings = _core_settings()
    candidates = (name, name.lower())
    if settings is not None:
        for attr in candidates:
            if hasattr(settings, attr):
                value = getattr(settings, attr)
                if value is not None:
                    return _cast(value, cast)
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return _cast(raw, cast)


def _cast(value: Any, cast: type) -> Any:
    if cast is str:
        return str(value)
    if cast is bool:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}
    if cast is int:
        return int(value)
    if cast is float:
        return float(value)
    return cast(value)


def _env_alias(names: tuple[str, ...], default: Any, *, cast: type = str) -> Any:
    """Первый заданный env из списка алиасов (для ставок стоимости и т.п.)."""
    for name in names:
        raw = os.environ.get(name)
        if raw is not None and raw != "":
            return _cast(raw, cast)
    return default


@dataclass(frozen=True, slots=True)
class AISettings:
    """AI-настройки (валидируются при загрузке)."""

    provider: str
    api_key: str
    base_url: str
    model: str
    timeout_seconds: float
    connect_timeout_seconds: float
    max_attempts: int
    backoff_base_seconds: float
    backoff_max_seconds: float
    max_concurrency: int
    temperature: float
    json_max_retries: int
    usage_logging_enabled: bool
    input_cache_miss_usd_per_1m: float
    input_cache_hit_usd_per_1m: float
    output_usd_per_1m: float

    def public_dict(self) -> dict[str, Any]:
        """Безопасное представление для логов/health (без ключа и base_url с токеном)."""
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "timeout_seconds": self.timeout_seconds,
            "max_attempts": self.max_attempts,
            "max_concurrency": self.max_concurrency,
            "json_max_retries": self.json_max_retries,
            "usage_logging_enabled": self.usage_logging_enabled,
            "api_key_configured": bool(self.api_key),
        }


def _load() -> AISettings:
    provider = str(_lookup("AI_PROVIDER", "deepseek")).strip().lower() or "deepseek"
    api_key = str(_lookup("DEEPSEEK_API_KEY", "")).strip()
    base_url = str(_lookup("DEEPSEEK_BASE_URL", "https://api.deepseek.com")).strip().rstrip("/")
    model = str(_lookup("DEEPSEEK_MODEL", "deepseek-flash")).strip() or "deepseek-flash"

    timeout_seconds = float(_lookup("DEEPSEEK_TIMEOUT_SECONDS", 40.0, cast=float))
    connect_timeout_seconds = float(
        _lookup("DEEPSEEK_CONNECT_TIMEOUT_SECONDS", 5.0, cast=float)
    )

    # DEEPSEEK_MAX_RETRIES = число ПОВТОРОВ (как в requests/urllib3);
    # DEEPSEEK_MAX_ATTEMPTS = общее число попыток. Приоритет у MAX_ATTEMPTS.
    env_attempts = os.environ.get("DEEPSEEK_MAX_ATTEMPTS")
    if env_attempts:
        max_attempts = int(env_attempts)
    elif os.environ.get("DEEPSEEK_MAX_RETRIES"):
        max_attempts = int(os.environ["DEEPSEEK_MAX_RETRIES"]) + 1
    else:
        max_attempts = int(_lookup("DEEPSEEK_MAX_RETRIES", 2, cast=int)) + 1
    max_attempts = max(1, min(max_attempts, 6))

    return AISettings(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        model=model,
        timeout_seconds=max(5.0, timeout_seconds),
        connect_timeout_seconds=max(1.0, connect_timeout_seconds),
        max_attempts=max_attempts,
        backoff_base_seconds=max(0.0, float(_lookup("DEEPSEEK_BACKOFF_BASE_SECONDS", 1.0, cast=float))),
        backoff_max_seconds=max(0.0, float(_lookup("DEEPSEEK_BACKOFF_MAX_SECONDS", 8.0, cast=float))),
        max_concurrency=max(1, int(_lookup("DEEPSEEK_MAX_CONCURRENCY", 8, cast=int))),
        temperature=min(1.0, max(0.0, float(_lookup("AI_TEMPERATURE", 0.4, cast=float)))),
        json_max_retries=max(0, min(2, int(_lookup("AI_JSON_MAX_RETRIES", 1, cast=int)))),
        usage_logging_enabled=bool(_lookup("AI_USAGE_LOG_ENABLED", True, cast=bool)),
        input_cache_miss_usd_per_1m=_env_alias(
            (
                "DEEPSEEK_INPUT_CACHE_MISS_USD_PER_1M",
                "DEEPSEEK_INPUT_COST_PER_1M_USD",
                "AI_COST_INPUT_PER_1M_USD",
            ),
            0.30,
            cast=float,
        ),
        input_cache_hit_usd_per_1m=_env_alias(
            (
                "DEEPSEEK_INPUT_CACHE_HIT_USD_PER_1M",
                "DEEPSEEK_CACHE_HIT_COST_PER_1M_USD",
                "AI_COST_CACHE_HIT_PER_1M_USD",
            ),
            0.006,
            cast=float,
        ),
        output_usd_per_1m=_env_alias(
            (
                "DEEPSEEK_OUTPUT_USD_PER_1M",
                "DEEPSEEK_OUTPUT_COST_PER_1M_USD",
                "AI_COST_OUTPUT_PER_1M_USD",
            ),
            1.20,
            cast=float,
        ),
    )


@lru_cache(maxsize=1)
def get_ai_settings() -> AISettings:
    return _load()


def reset_ai_settings_cache() -> None:
    """Для тестов: перечитать env/core Settings."""
    get_ai_settings.cache_clear()


__all__ = ["AISettings", "get_ai_settings", "reset_ai_settings_cache"]
