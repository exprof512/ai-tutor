"""Абстракция LLM-провайдера.

Бизнес-логика (роли, схемы, guard-ы) не знает про DeepSeek. Провайдер
получает сообщения и параметры, возвращает ``LLMResponse`` с usage.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class LLMUsage:
    """Токены одного вызова. Поля cache-hit/miss — из usage DeepSeek."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    prompt_cache_hit_tokens: int = 0
    prompt_cache_miss_tokens: int = 0

    def __post_init__(self) -> None:
        if not self.total_tokens and (self.prompt_tokens or self.completion_tokens):
            self.total_tokens = self.prompt_tokens + self.completion_tokens
        if not self.prompt_cache_miss_tokens and self.prompt_tokens:
            miss = self.prompt_tokens - self.prompt_cache_hit_tokens
            self.prompt_cache_miss_tokens = max(0, miss)

    @classmethod
    def from_provider(cls, usage: dict[str, Any] | None) -> "LLMUsage":
        usage = usage or {}
        prompt = _as_int(usage.get("prompt_tokens"))
        completion = _as_int(usage.get("completion_tokens"))
        total = _as_int(usage.get("total_tokens")) or (prompt + completion)
        details = usage.get("prompt_tokens_details") or {}
        hit = _as_int(usage.get("prompt_cache_hit_tokens"))
        if not hit:
            hit = _as_int(details.get("cached_tokens"))
        miss = _as_int(usage.get("prompt_cache_miss_tokens"))
        if not miss and prompt:
            miss = max(0, prompt - hit)
        return cls(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
            prompt_cache_hit_tokens=max(0, min(hit, prompt or hit)),
            prompt_cache_miss_tokens=max(0, miss),
        )

    def add(self, other: "LLMUsage") -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.total_tokens += other.total_tokens
        self.prompt_cache_hit_tokens += other.prompt_cache_hit_tokens
        self.prompt_cache_miss_tokens += other.prompt_cache_miss_tokens

    def as_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "prompt_cache_hit_tokens": self.prompt_cache_hit_tokens,
            "prompt_cache_miss_tokens": self.prompt_cache_miss_tokens,
        }


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


@dataclass(slots=True)
class LLMRequest:
    """Запрос к провайдеру.

    ``role`` и ``context`` нужны только детерминированному scripted-провайдеру;
    реальные провайдеры видят только ``messages``/параметры.
    """

    messages: list[dict[str, str]]
    role: str
    temperature: float | None = None
    max_tokens: int | None = None
    json_mode: bool = True
    thinking: str = "disabled"
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class LLMResponse:
    content: str
    usage: LLMUsage
    model: str
    request_id: str | None = None
    finish_reason: str | None = None
    latency_ms: int = 0
    provider: str = "deepseek"


class LLMProvider(ABC):
    """Интерфейс провайдера. Провайдер не пишет в БД и не знает про роли."""

    name: str = "abstract"

    @abstractmethod
    async def complete(self, request: LLMRequest) -> LLMResponse:
        """Выполнить один вызов (с внутренними retry для HTTP-ошибок)."""

    async def aclose(self) -> None:  # pragma: no cover - опционально
        return None


__all__ = [
    "LLMProvider",
    "LLMRequest",
    "LLMResponse",
    "LLMUsage",
]
