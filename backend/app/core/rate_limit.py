"""Rate limiting: Redis (fixed window) с fallback на in-memory sliding window.

* Общие лимиты применяются middleware к маршрутам ``/api/v1/*``:
  анонимные — по IP, авторизованные — по пользователю.
* AI-маршруты (tutor) дополнительно вызывают ``enforce_ai_rate_limit`` /
  зависимость ``ai_rate_limit`` — отдельный лимит на пользователя.
* Если Redis не настроен или недоступен, используется in-memory хранилище
  (сбрасывается при рестарте процесса).
"""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.core.config import Settings, get_settings
from app.core.errors import error_envelope, rate_limited
from app.core.logging import get_logger
from app.core.security import TokenError, decode_access_token

logger = get_logger("exam_tutor.rate_limit")


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int  # секунды до сброса окна (0, если запрос разрешён)
    reset_after: int

    def headers(self) -> dict[str, str]:
        return {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(self.reset_after),
        }


class RateLimiter:
    """Лимитер с двумя бэкендами: Redis (если доступен) и память процесса."""

    def __init__(self, redis_url: str = "", *, max_memory_keys: int = 20_000) -> None:
        self._redis_url = redis_url.strip()
        self._redis: Any | None = None
        self._redis_failed_until: float = 0.0
        self._redis_error_logged: bool = False
        self._memory: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()
        self._max_memory_keys = max_memory_keys

    # ------------------------------------------------------------------
    # Redis
    # ------------------------------------------------------------------
    async def _get_redis(self) -> Any | None:
        if not self._redis_url:
            return None
        now = time.monotonic()
        if now < self._redis_failed_until:
            return None
        if self._redis is None:
            try:
                from redis.asyncio import from_url

                self._redis = from_url(
                    self._redis_url,
                    encoding="utf-8",
                    decode_responses=True,
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                )
            except Exception as exc:  # pragma: no cover - зависит от окружения
                self._mark_redis_failed(exc)
                return None
        return self._redis

    def _mark_redis_failed(self, exc: Exception) -> None:
        self._redis_failed_until = time.monotonic() + 30.0
        if not self._redis_error_logged:
            self._redis_error_logged = True
            logger.warning(
                "redis_unavailable_falling_back_to_memory",
                extra={"event": "redis_unavailable", "error": type(exc).__name__},
            )

    async def _check_redis(self, redis: Any, key: str, limit: int, window: int) -> RateLimitDecision:
        bucket = int(time.time() // window)
        redis_key = f"ratelimit:{key}:{bucket}"
        pipe = redis.pipeline(transaction=True)
        pipe.incr(redis_key)
        pipe.expire(redis_key, window + 1)
        count, _ = await pipe.execute()
        count = int(count)
        reset_after = max(1, window - int(time.time()) % window)
        allowed = count <= limit
        return RateLimitDecision(
            allowed=allowed,
            limit=limit,
            remaining=max(0, limit - count),
            retry_after=0 if allowed else reset_after,
            reset_after=reset_after,
        )

    # ------------------------------------------------------------------
    # In-memory sliding window
    # ------------------------------------------------------------------
    async def _check_memory(self, key: str, limit: int, window: int) -> RateLimitDecision:
        async with self._lock:
            now = time.monotonic()
            cutoff = now - window
            bucket = self._memory.get(key)
            if bucket is None:
                if len(self._memory) >= self._max_memory_keys:
                    self._cleanup(now, window)
                bucket = deque()
                self._memory[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                self._memory.pop(key, None)
                bucket = deque()
                self._memory[key] = bucket

            if len(bucket) >= limit:
                retry_after = max(1, int(math.ceil(bucket[0] + window - now)))
                return RateLimitDecision(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    retry_after=retry_after,
                    reset_after=retry_after,
                )
            bucket.append(now)
            remaining = max(0, limit - len(bucket))
            oldest = bucket[0]
            reset_after = max(1, int(math.ceil(oldest + window - now)))
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=remaining,
                retry_after=0,
                reset_after=reset_after,
            )

    def _cleanup(self, now: float, window: int) -> None:
        cutoff = now - window
        stale = [key for key, bucket in self._memory.items() if not bucket or bucket[-1] <= cutoff]
        for key in stale:
            self._memory.pop(key, None)

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------
    async def check(self, key: str, limit: int, window: int) -> RateLimitDecision:
        redis = await self._get_redis()
        if redis is not None:
            try:
                return await self._check_redis(redis, key, limit, window)
            except Exception as exc:  # pragma: no cover - зависит от окружения
                self._mark_redis_failed(exc)
                try:
                    await redis.aclose()
                except Exception:
                    pass
                self._redis = None
        return await self._check_memory(key, limit, window)

    async def reset(self) -> None:
        """Очистить in-memory состояние (для тестов)."""
        async with self._lock:
            self._memory.clear()
        await self._reset_redis_local()

    async def _reset_redis_local(self) -> None:
        # Redis-бакеты живут до истечения TTL; отдельный FLUSH не нужен.
        return None

    async def aclose(self) -> None:
        redis = self._redis
        self._redis = None
        if redis is not None:
            try:
                await redis.aclose()
            except Exception:  # pragma: no cover
                pass


@lru_cache(maxsize=1)
def get_limiter() -> RateLimiter:
    settings = get_settings()
    return RateLimiter(settings.redis_url if settings.rate_limit_enabled else "")


def reset_limiter() -> None:
    """Сбросить singleton лимитера (для тестов)."""
    get_limiter.cache_clear()


async def shutdown_limiter() -> None:
    """Закрыть Redis-соединение при остановке приложения."""
    try:
        limiter = get_limiter()
    except Exception:  # pragma: no cover
        return
    await limiter.aclose()
    get_limiter.cache_clear()


def _client_ip(request: Request) -> str:
    client = request.client
    return client.host if client and client.host else "unknown"


async def enforce_ai_rate_limit(request: Request, user: Any) -> None:
    """Проверить AI-лимит пользователя. Бросает AppError(429) с Retry-After."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    key = f"ai:user:{user.id}"
    decision = await get_limiter().check(key, settings.ai_rate_limit_per_minute, 60)
    if not decision.allowed:
        logger.info(
            "ai_rate_limit_exceeded",
            extra={"event": "rate_limited", "user_id": str(user.id), "scope": "ai"},
        )
        raise rate_limited(decision.retry_after)


def _ai_rate_limit_dependency() -> Any:
    """Ленивая сборка зависимости, чтобы не создавать цикл импортов."""
    from app.api.v1.deps import get_current_user

    async def _dependency(request: Request, user: Annotated[Any, Depends(get_current_user)]) -> None:
        await enforce_ai_rate_limit(request, user)

    return _dependency


# FastAPI-зависимость для AI-маршрутов (tutor): `Depends(ai_rate_limit)`.
# Импорт deps отложен до этого места: deps не импортирует rate_limit.
from app.api.v1.deps import get_current_user as _get_current_user  # noqa: E402


async def ai_rate_limit(
    request: Request,
    user: Annotated[Any, Depends(_get_current_user)],
) -> None:
    """Проверить AI-лимит текущего пользователя (для Depends в tutor-роутах)."""
    await enforce_ai_rate_limit(request, user)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Общий лимит для ``/api/v1/*``: per-IP для анонимов, per-user для авторизованных."""

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return await call_next(request)
        path = request.url.path
        if request.method == "OPTIONS" or not path.startswith(settings.api_v1_prefix):
            return await call_next(request)

        user_id: str | None = None
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
            try:
                claims = decode_access_token(token, settings=settings)
                user_id = claims.sub
            except TokenError:
                user_id = None

        if user_id:
            key = f"user:{user_id}"
            limit = settings.rate_limit_auth_per_minute
            scope = "user"
        else:
            key = f"ip:{_client_ip(request)}"
            limit = settings.rate_limit_anon_per_minute
            scope = "ip"

        decision = await get_limiter().check(key, limit, settings.rate_limit_window_seconds)
        if not decision.allowed:
            logger.info(
                "rate_limit_exceeded",
                extra={"event": "rate_limited", "scope": scope, "path": path},
            )
            return JSONResponse(
                status_code=429,
                content=error_envelope("rate_limited", "Слишком много запросов. Попробуйте позже."),
                headers={"Retry-After": str(decision.retry_after)},
            )
        response = await call_next(request)
        for header, value in decision.headers().items():
            response.headers.setdefault(header, value)
        return response


def make_rate_limit_exceeded_response(retry_after: int) -> JSONResponse:
    """Хелпер для middleware/тестов: JSON-ответ 429 в едином формате."""
    return JSONResponse(
        status_code=429,
        content=error_envelope("rate_limited", "Слишком много запросов. Попробуйте позже."),
        headers={"Retry-After": str(max(1, int(retry_after)))},
    )


__all__ = [
    "RateLimitDecision",
    "RateLimitMiddleware",
    "RateLimiter",
    "ai_rate_limit",
    "enforce_ai_rate_limit",
    "get_limiter",
    "reset_limiter",
    "shutdown_limiter",
]
