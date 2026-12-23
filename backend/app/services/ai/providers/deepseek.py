"""DeepSeek Chat Completions provider (OpenAI-совместимый API).

Проверенные факты (api-docs.deepseek.com, 2026-12-23):
* base URL ``https://api.deepseek.com``, ``POST /chat/completions``,
  ``Authorization: Bearer <key>``;
* модели ``deepseek-flash`` (default; быстрая) и ``deepseek-v4-pro``;
  ``deepseek-chat`` устарела и не используется;
* thinking mode включён по умолчанию; для низкой задержки тьютора передаём
  ``"thinking": {"type": "disabled"}`` (сырое поле JSON) и temperature;
* JSON Output: ``response_format={"type": "json_object"}`` + слово JSON и
  пример схемы в промпте (см. prompts/);
* usage содержит ``prompt_cache_hit_tokens`` / ``prompt_cache_miss_tokens``.

Слои retry:
* HTTP-уровень (здесь): сеть/таймаут и 408, 409, 429, 500, 502, 503, 504 —
  экспоненциальный backoff + jitter, учитываем ``Retry-After``;
* 400/401/402/403/404/422 — не ретраим (ошибка конфигурации/запроса);
* JSON/схема (в ``AIService``): отдельный ограниченный повтор.

Провайдер не логирует промпты, ответы модели и ``reasoning_content``.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable

import httpx

from app.services.ai.errors import (
    AIError,
    AIInvalidResponse,
    AINotConfigured,
    AIUnavailable,
)
from app.services.ai.providers.base import (
    LLMProvider,
    LLMRequest,
    LLMResponse,
    LLMUsage,
)

logger = logging.getLogger("app.ai.deepseek")

RETRYABLE_STATUSES = frozenset({408, 409, 429, 500, 502, 503, 504})
NON_RETRYABLE_CLIENT_STATUSES = frozenset({400, 401, 402, 403, 404, 405, 409, 422})


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Retry-After: секунды или HTTP-дата → секунды (>=0)."""
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
        return max(0.0, seconds)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return max(0.0, (dt - now).total_seconds())


class DeepSeekProvider(LLMProvider):
    """httpx-клиент DeepSeek с retry, таймаутом, JSON mode и usage."""

    name = "deepseek"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-flash",
        timeout_seconds: float = 40.0,
        connect_timeout_seconds: float = 5.0,
        max_attempts: int = 3,
        backoff_base_seconds: float = 1.0,
        backoff_max_seconds: float = 8.0,
        max_concurrency: int = 8,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[Any]] | None = None,
        rng: random.Random | None = None,
        retry_after_cap_seconds: float = 60.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise AINotConfigured(
                "AI-провайдер DeepSeek не настроен: не задан DEEPSEEK_API_KEY."
            )
        self._api_key = api_key.strip()
        self._model = model or "deepseek-flash"
        self._base_url = (base_url or "https://api.deepseek.com").rstrip("/") + "/"
        self._timeout_seconds = float(timeout_seconds)
        self._connect_timeout_seconds = float(connect_timeout_seconds)
        self._max_attempts = max(1, int(max_attempts))
        self._backoff_base = max(0.0, float(backoff_base_seconds))
        self._backoff_max = max(0.0, float(backoff_max_seconds))
        self._retry_after_cap = max(0.0, float(retry_after_cap_seconds))
        self._semaphore = asyncio.Semaphore(max(1, int(max_concurrency)))
        self._sleep = sleep or asyncio.sleep
        self._rng = rng or random.Random()
        self._owns_client = client is None
        if client is not None:
            self._client = client
        else:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(
                    self._timeout_seconds, connect=self._connect_timeout_seconds
                ),
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                transport=transport,
            )

    # ------------------------------------------------------------------ public
    async def complete(self, request: LLMRequest) -> LLMResponse:
        payload = self._build_payload(request)
        started = time.perf_counter()
        last_error: AIError | None = None

        for attempt in range(1, self._max_attempts + 1):
            try:
                async with self._semaphore:
                    response = await self._client.post("chat/completions", json=payload)
            except httpx.TimeoutException as exc:
                last_error = AIUnavailable(
                    "AI-сервис не ответил вовремя. Попробуйте ещё раз чуть позже.",
                    detail=f"timeout:{type(exc).__name__}",
                )
                if attempt < self._max_attempts:
                    await self._wait_before_retry(attempt, None)
                    continue
                raise last_error from exc
            except httpx.TransportError as exc:
                last_error = AIUnavailable(
                    "Не удалось связаться с AI-сервисом. Проверьте подключение и повторите попытку.",
                    detail=f"network:{type(exc).__name__}",
                )
                if attempt < self._max_attempts:
                    await self._wait_before_retry(attempt, None)
                    continue
                raise last_error from exc

            latency_ms = int((time.perf_counter() - started) * 1000)
            if response.status_code == 200:
                return self._parse_response(response, latency_ms)

            error = self._map_http_error(response)
            if not error.retryable or attempt >= self._max_attempts:
                logger.warning(
                    "DeepSeek HTTP error status=%s attempt=%s/%s code=%s",
                    response.status_code,
                    attempt,
                    self._max_attempts,
                    error.code,
                )
                raise error
            retry_after = parse_retry_after(response.headers.get("Retry-After"))
            delay = await self._wait_before_retry(attempt, retry_after)
            logger.warning(
                "DeepSeek retryable HTTP error status=%s attempt=%s/%s; sleep=%.2fs",
                response.status_code,
                attempt,
                self._max_attempts,
                delay,
            )
            last_error = error

        raise last_error or AIUnavailable("AI-сервис временно недоступен.")

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # ----------------------------------------------------------------- helpers
    def _build_payload(self, request: LLMRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": request.messages,
            "stream": False,
        }
        if request.temperature is not None:
            payload["temperature"] = round(float(request.temperature), 3)
        if request.max_tokens is not None:
            payload["max_tokens"] = int(request.max_tokens)
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}
        # DeepSeek: thinking mode включён по умолчанию. Для тьютора выключаем,
        # чтобы temperature работала и задержка была низкой. Поле передаётся
        # как есть в JSON (не часть OpenAI-схемы).
        if request.thinking == "disabled":
            payload["thinking"] = {"type": "disabled"}
        elif request.thinking == "enabled":
            payload["thinking"] = {"type": "enabled"}
        # "auto" — не передаём поле вовсе.
        return payload

    async def _wait_before_retry(
        self, attempt: int, retry_after_seconds: float | None
    ) -> float:
        delay = self._retry_delay(attempt, retry_after_seconds)
        await self._sleep(delay)
        return delay

    def _retry_delay(self, attempt: int, retry_after_seconds: float | None) -> float:
        cap = self._backoff_max if self._backoff_max > 0 else 0.0
        exponential = self._backoff_base * (2 ** (attempt - 1))
        base = min(cap, exponential) if cap else 0.0
        jitter = base * self._rng.uniform(0.0, 0.25)
        delay = base + jitter
        if retry_after_seconds is not None and retry_after_seconds >= 0:
            # Учитываем Retry-After провайдера, но не спим дольше safety-cap.
            delay = max(delay, min(retry_after_seconds, self._retry_after_cap))
        if self._retry_after_cap:
            delay = min(delay, self._retry_after_cap)
        return max(0.0, delay)

    def _parse_response(self, response: httpx.Response, latency_ms: int) -> LLMResponse:
        try:
            data = response.json()
        except ValueError as exc:
            raise AIInvalidResponse(
                "AI-сервис вернул некорректный ответ. Попробуйте ещё раз позже.",
                detail="invalid_json_body",
                provider_status=response.status_code,
            ) from exc
        if not isinstance(data, dict):
            raise AIInvalidResponse(
                "AI-сервис вернул некорректный ответ. Попробуйте ещё раз позже.",
                detail="invalid_json_body",
            )
        choices = data.get("choices")
        content = ""
        finish_reason: str | None = None
        if isinstance(choices, list) and choices:
            first = choices[0] if isinstance(choices[0], dict) else {}
            message = first.get("message") if isinstance(first.get("message"), dict) else {}
            raw_content = message.get("content")
            if isinstance(raw_content, str):
                content = raw_content
            finish_reason = first.get("finish_reason")
        # reasoning_content сознательно игнорируется и нигде не сохраняется.
        usage = LLMUsage.from_provider(data.get("usage") if isinstance(data.get("usage"), dict) else None)
        request_id = data.get("id") or response.headers.get("x-request-id")
        return LLMResponse(
            content=content,
            usage=usage,
            model=str(data.get("model") or self._model),
            request_id=str(request_id) if request_id else None,
            finish_reason=str(finish_reason) if finish_reason else None,
            latency_ms=latency_ms,
            provider=self.name,
        )

    def _map_http_error(self, response: httpx.Response) -> AIError:
        status = response.status_code
        provider_message = ""
        try:
            body = response.json()
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict):
                    provider_message = str(err.get("message") or "")[:300]
        except ValueError:
            provider_message = ""
        detail = f"http_{status}" + (f":{provider_message}" if provider_message else "")

        if status in (401, 403):
            return AINotConfigured(
                "AI-провайдер отклонил ключ доступа. Проверьте DEEPSEEK_API_KEY.",
                detail=detail,
                provider_status=status,
            )
        if status == 402:
            error = AIUnavailable(
                "На балансе AI-провайдера недостаточно средств.",
                detail=detail,
                provider_status=status,
            )
            error.retryable = False
            return error
        if status == 429:
            return AIUnavailable(
                "AI-сервис ограничил частоту запросов. Повторите попытку через несколько секунд.",
                detail=detail,
                provider_status=status,
                retry_after_seconds=parse_retry_after(response.headers.get("Retry-After")),
            )
        if status in RETRYABLE_STATUSES or status >= 500:
            error = AIUnavailable(
                "AI-сервис временно недоступен. Попробуйте ещё раз чуть позже.",
                detail=detail,
                provider_status=status,
            )
            error.retryable = status not in (501, 505)
            return error
        # 400/404/422 и прочие 4xx — ошибка запроса/конфигурации, не ретраим.
        error = AIUnavailable(
            "AI-сервис отклонил запрос. Проверьте настройки AI-провайдера.",
            detail=detail,
            provider_status=status,
        )
        error.retryable = False
        return error


__all__ = ["DeepSeekProvider", "parse_retry_after", "RETRYABLE_STATUSES"]
