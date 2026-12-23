"""Учёт токенов и стоимости AI-вызовов.

Стоимость считается по конфигурируемым ставкам за 1M токенов:
вход cache-miss, вход cache-hit, выход. По умолчанию — peak-ставки
DeepSeek (проверено по api-docs.deepseek.com 2026-12-23):
$0.30 / $0.006 / $1.20 за 1M токенов. Ставки — только оценка, не биллинг.

Запись в ``ai_usage_logs`` идёт через отдельную async-сессию, чтобы
падение/откат основной транзакции тьютора не терял usage и наоборот.
Ошибка записи usage не должна ломать пользовательский запрос.

Мы НЕ сохраняем промпты, ответы модели, chain-of-thought и
``reasoning_content`` — только метаданные и токены.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

from app.services.ai.config import AISettings
from app.services.ai.providers.base import LLMUsage

logger = logging.getLogger("app.ai.usage")


def estimate_cost_usd(usage: LLMUsage, settings: AISettings) -> float:
    """Оценка стоимости вызова в USD (округление до 8 знаков)."""
    hit = max(0, int(usage.prompt_cache_hit_tokens))
    miss = max(0, int(usage.prompt_cache_miss_tokens))
    prompt = max(0, int(usage.prompt_tokens))
    # Если провайдер не прислал разбивку cache hit/miss — все prompt-токены
    # считаем cache-miss (консервативно, дороже).
    if not hit and not miss:
        miss = prompt
    elif hit + miss < prompt:
        miss += prompt - hit - miss
    completion = max(0, int(usage.completion_tokens))
    cost = (
        hit / 1_000_000 * settings.input_cache_hit_usd_per_1m
        + miss / 1_000_000 * settings.input_cache_miss_usd_per_1m
        + completion / 1_000_000 * settings.output_usd_per_1m
    )
    return round(max(0.0, cost), 8)


@dataclass(slots=True)
class UsageRecord:
    role: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    latency_ms: int
    status: str  # "success" | "error"
    error_code: str | None = None
    user_id: Any | None = None
    tutor_session_id: Any | None = None
    request_id: str | None = None
    prompt_cache_hit_tokens: int = 0
    prompt_cache_miss_tokens: int = 0


@runtime_checkable
class UsageRecorder(Protocol):
    async def record(self, record: UsageRecord) -> None: ...


class NullUsageRecorder:
    """Ничего не пишет (например, для unit-тестов провайдера)."""

    async def record(self, record: UsageRecord) -> None:
        return None


class InMemoryUsageRecorder:
    """Копит записи в памяти — удобно для тестов/скриптов."""

    def __init__(self) -> None:
        self.records: list[UsageRecord] = []

    async def record(self, record: UsageRecord) -> None:
        self.records.append(record)


def _resolve_session_factory() -> Any | None:
    try:
        from app.db import session as db_session  # type: ignore
    except Exception:  # pragma: no cover - зависит от backend-core
        return None
    for name in (
        "async_session_factory",
        "AsyncSessionLocal",
        "async_session_maker",
        "SessionLocal",
    ):
        factory = getattr(db_session, name, None)
        if callable(factory):
            return factory
    return None


class DbUsageRecorder:
    """Пишет строку в ``ai_usage_logs`` через отдельную async-сессию."""

    def __init__(self, session_factory: Any | None = None, *, enabled: bool = True) -> None:
        self._session_factory = session_factory
        self._enabled = enabled

    async def record(self, record: UsageRecord) -> None:
        if not self._enabled:
            return
        factory = self._session_factory or _resolve_session_factory()
        if factory is None:
            logger.debug("ai_usage_logs: session factory не найден, запись пропущена")
            return
        try:
            from app.models import AiUsageLog  # type: ignore
        except Exception:
            logger.debug("ai_usage_logs: модель AiUsageLog недоступна, запись пропущена")
            return
        try:
            async with factory() as session:
                values: dict[str, Any] = {
                    "user_id": record.user_id,
                    "tutor_session_id": record.tutor_session_id,
                    "role": record.role[:32],
                    "provider": record.provider[:32],
                    "model": record.model[:64],
                    "prompt_tokens": int(record.prompt_tokens),
                    "completion_tokens": int(record.completion_tokens),
                    "total_tokens": int(record.total_tokens),
                    "estimated_cost_usd": Decimal(str(round(record.estimated_cost_usd, 8))),
                    "latency_ms": int(record.latency_ms),
                    "status": record.status[:16],
                    "error_code": (record.error_code or None),
                }
                # request_id появился в модели позже — пишем, только если колонка есть.
                columns = getattr(AiUsageLog, "__table__", None)
                column_names = set(columns.columns.keys()) if columns is not None else set()
                if "request_id" in column_names and record.request_id:
                    values["request_id"] = record.request_id[:128]
                allowed = {k: v for k, v in values.items() if k in column_names} if column_names else values
                session.add(AiUsageLog(**allowed))
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - usage не должен ломать запрос
            logger.warning("Не удалось записать ai_usage_logs: %s", type(exc).__name__)


def usage_record_from(
    *,
    role: str,
    provider: str,
    model: str,
    usage: LLMUsage,
    estimated_cost_usd: float,
    latency_ms: int,
    status: str,
    error_code: str | None = None,
    user_id: Any | None = None,
    tutor_session_id: Any | None = None,
    request_id: str | None = None,
) -> UsageRecord:
    return UsageRecord(
        role=role,
        provider=provider,
        model=model,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
        estimated_cost_usd=estimated_cost_usd,
        latency_ms=latency_ms,
        status=status,
        error_code=error_code,
        user_id=user_id,
        tutor_session_id=tutor_session_id,
        request_id=request_id,
        prompt_cache_hit_tokens=usage.prompt_cache_hit_tokens,
        prompt_cache_miss_tokens=usage.prompt_cache_miss_tokens,
    )


__all__ = [
    "DbUsageRecorder",
    "InMemoryUsageRecorder",
    "NullUsageRecorder",
    "UsageRecord",
    "UsageRecorder",
    "estimate_cost_usd",
    "usage_record_from",
]
