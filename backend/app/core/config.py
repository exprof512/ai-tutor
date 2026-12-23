"""Конфигурация ExamTutor backend.

Единый источник настроек — переменные окружения и ``.env`` (корень репозитория
и ``backend/.env``). Переменные окружения имеют приоритет над файлами.

В development допускаются безопасные значения по умолчанию; в production
обязателен явный JWT-секрет.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ROOT_DIR = BACKEND_DIR.parent

# Значение используется ТОЛЬКО в development/test. В production запрещено.
DEV_JWT_SECRET = "exam-tutor-dev-insecure-secret-change-me-32bytes"
DEV_ENVS = {"development", "dev", "local", "test", "testing", "ci"}
PRODUCTION_ENVS = {"production", "prod"}


class Settings(BaseSettings):
    """Настройки приложения (pydantic-settings, case-insensitive env)."""

    model_config = SettingsConfigDict(
        env_file=(str(BACKEND_DIR / ".env"), str(ROOT_DIR / ".env")),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    # --- Приложение ---
    app_env: str = "development"
    app_name: str = "exam-tutor-api"
    app_version: str = "0.1.0"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    log_json: bool = True

    # --- CORS ---
    cors_origins: str = "*"

    # --- Auth / JWT ---
    secret_key: str = ""
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "exam-tutor"
    jwt_audience: str = "exam-tutor-client"
    jwt_access_ttl_minutes: int = Field(default=60, ge=1, le=24 * 60)
    jwt_refresh_ttl_days: int = Field(default=30, ge=1, le=365)

    # --- Database ---
    database_url: str = "sqlite+aiosqlite:///./exam_tutor_dev.db"
    database_echo: bool = False
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_max_overflow: int = Field(default=10, ge=0, le=100)

    # --- Redis / rate limiting ---
    redis_url: str = ""
    redis_password: str = ""
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_anon_per_minute: int = Field(default=120, ge=1, le=1_000_000)
    rate_limit_auth_per_minute: int = Field(default=240, ge=1, le=1_000_000)
    ai_rate_limit_per_minute: int = Field(default=12, ge=1, le=10_000)
    max_body_bytes: int = Field(default=1024 * 1024, ge=1024)

    # --- Seed ---
    seed_on_startup: bool = False
    content_dir: str = str(BACKEND_DIR / "content")

    # --- AI (DeepSeek) ---
    ai_provider: Literal["deepseek", "scripted"] = "deepseek"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    deepseek_timeout_seconds: float = Field(default=40.0, ge=1.0, le=600.0)
    deepseek_connect_timeout_seconds: float = Field(default=5.0, ge=0.5, le=60.0)
    deepseek_max_retries: int = Field(default=2, ge=0, le=10)
    deepseek_max_attempts: int = Field(default=3, ge=1, le=10)
    deepseek_backoff_base_seconds: float = Field(default=1.0, ge=0.0, le=60.0)
    deepseek_backoff_max_seconds: float = Field(default=8.0, ge=0.0, le=300.0)
    deepseek_max_concurrency: int = Field(default=8, ge=1, le=64)
    ai_timeout_seconds: float = Field(default=40.0, ge=1.0, le=600.0)
    ai_max_retries: int = Field(default=2, ge=0, le=10)
    ai_max_tokens: int = Field(default=1024, ge=64, le=8192)
    ai_temperature: float = Field(default=0.4, ge=0.0, le=1.0)
    ai_json_max_retries: int = Field(default=1, ge=0, le=2)
    ai_usage_log_enabled: bool = True
    deepseek_input_cache_miss_usd_per_1m: float = Field(default=0.30, ge=0.0)
    deepseek_input_cache_hit_usd_per_1m: float = Field(default=0.006, ge=0.0)
    deepseek_output_usd_per_1m: float = Field(default=1.20, ge=0.0)

    # --- Embeddings / RAG / Qdrant ---
    embedding_provider: Literal["fastembed", "hash"] = "hash"
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_dimension: int = Field(default=384, ge=8, le=4096)
    qdrant_url: str = ""
    qdrant_path: str = ".qdrant_local"
    qdrant_api_key: str = ""
    qdrant_collection: str = "exam_tutor_knowledge"
    rag_top_k: int = Field(default=4, ge=1, le=20)
    rag_score_threshold: float = Field(default=0.2, ge=0.0, le=1.0)
    rag_batch_size: int = Field(default=32, ge=1, le=256)

    # ------------------------------------------------------------------
    # Валидаторы
    # ------------------------------------------------------------------
    @field_validator("cors_origins", mode="before")
    @classmethod
    def _normalize_cors(cls, value: Any) -> str:
        if value is None:
            return "*"
        if isinstance(value, (list, tuple)):
            return ",".join(str(item) for item in value)
        return str(value)

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> str:
        level = str(value or "INFO").strip().upper()
        return level if level in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"} else "INFO"

    @field_validator("app_env", mode="before")
    @classmethod
    def _normalize_env(cls, value: Any) -> str:
        return str(value or "development").strip().lower()

    @field_validator("qdrant_path", mode="before")
    @classmethod
    def _normalize_qdrant_path(cls, value: Any) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return str(path.resolve())

    @model_validator(mode="after")
    def _validate_security(self) -> "Settings":
        if self.is_production:
            explicit = self.jwt_secret or self.secret_key
            if not explicit or explicit == DEV_JWT_SECRET or len(explicit) < 32:
                raise ValueError(
                    "В production требуется явный JWT_SECRET (или SECRET_KEY) длиной не менее 32 символов."
                )
            if "*" in self.cors_origins_list:
                raise ValueError("В production CORS_ORIGINS не может быть '*'.")
        if self.app_env in {"test", "testing"}:
            # Тестовое окружение не должно случайно подключаться к боевой БД.
            pass
        return self

    # ------------------------------------------------------------------
    # Производные свойства
    # ------------------------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.app_env in PRODUCTION_ENVS

    @property
    def is_test(self) -> bool:
        return self.app_env in {"test", "testing"}

    @property
    def signing_key(self) -> str:
        """Ключ подписи JWT: JWT_SECRET → SECRET_KEY → dev-дефолт."""
        return self.jwt_secret or self.secret_key or DEV_JWT_SECRET

    @property
    def access_ttl_seconds(self) -> int:
        return int(self.jwt_access_ttl_minutes * 60)

    @property
    def refresh_ttl_seconds(self) -> int:
        return int(self.jwt_refresh_ttl_days * 24 * 3600)

    @property
    def cors_origins_list(self) -> list[str]:
        raw = self.cors_origins.strip()
        if not raw:
            return ["*"]
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            except (ValueError, TypeError):
                pass
        return [item.strip() for item in raw.split(",") if item.strip()]

    @property
    def ai_configured(self) -> bool:
        """Настроен ли AI-провайдер (scripted считается настроенным для E2E)."""
        if self.ai_provider == "scripted":
            return True
        return bool(self.deepseek_api_key.strip())

    @property
    def redis_configured(self) -> bool:
        return bool(self.redis_url.strip())

    def content_path(self) -> Path:
        path = Path(self.content_dir).expanduser()
        if not path.is_absolute():
            path = (BACKEND_DIR / path).resolve()
        return path

    def safe_summary(self) -> dict[str, Any]:
        """Безопасная сводка конфигурации для логов (без секретов)."""
        return {
            "app_env": self.app_env,
            "app_version": self.app_version,
            "ai_provider": self.ai_provider,
            "ai_configured": self.ai_configured,
            "embedding_provider": self.embedding_provider,
            "database_driver": self.database_url.split(":", 1)[0],
            "redis_configured": self.redis_configured,
            "qdrant_url_configured": bool(self.qdrant_url),
            "rate_limit_enabled": self.rate_limit_enabled,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Кэшированный экземпляр настроек."""
    return Settings()


def reset_settings_cache() -> None:
    """Сбросить кэш (используется в тестах)."""
    get_settings.cache_clear()


__all__ = [
    "BACKEND_DIR",
    "ROOT_DIR",
    "Settings",
    "get_settings",
    "reset_settings_cache",
    "DEV_JWT_SECRET",
]
