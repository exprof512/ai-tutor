"""Единая точка структурированных AI-вызовов.

``AIService.complete_structured(role, schema, variables, ...)``:
1. берёт версионированный системный промпт роли и подставляет JSON Schema +
   пример + переменные;
2. вызывает провайдера (DeepSeek HTTP / scripted) в JSON mode, thinking off;
3. парсит JSON и валидирует Pydantic-схемой;
4. при пустом/невалидном JSON/схеме делает не более ``AI_JSON_MAX_RETRIES``
   повторов с корректирующим сообщением, затем бросает ``AIInvalidResponse``;
5. считает usage/стоимость и пишет ``ai_usage_logs`` (success и error);
6. возвращает ``StructuredCompletion(data=<model>, meta=...)``.

Промпты, ответы и chain-of-thought не логируются.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from app.services.ai.config import AISettings, get_ai_settings
from app.services.ai.errors import (
    AIError,
    AIInvalidResponse,
    AINotConfigured,
)
from app.services.ai.prompts import (
    get_prompt,
    prompt_set_fingerprint,
    render_prompt,
)
from app.services.ai.providers.base import (
    LLMProvider,
    LLMRequest,
    LLMUsage,
)
from app.services.ai.providers.deepseek import DeepSeekProvider
from app.services.ai.providers.scripted import ScriptedProvider
from app.services.ai.usage import (
    DbUsageRecorder,
    NullUsageRecorder,
    UsageRecord,
    UsageRecorder,
    estimate_cost_usd,
    usage_record_from,
)

logger = logging.getLogger("app.ai.service")

T = TypeVar("T", bound=BaseModel)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


@dataclass(slots=True)
class AIResultMeta:
    role: str
    provider: str
    model: str
    request_id: str | None
    usage: LLMUsage
    estimated_cost_usd: float
    latency_ms: int
    prompt_version: str
    prompt_fingerprint: str
    json_attempts: int
    finish_reason: str | None = None


@dataclass(slots=True)
class StructuredCompletion(Generic[T]):
    data: T
    meta: AIResultMeta


def is_ai_configured(settings: AISettings | None = None) -> bool:
    """Для /readyz: настроен ли выбранный AI-провайдер."""
    settings = settings or get_ai_settings()
    provider = (settings.provider or "").lower()
    if provider == "scripted":
        return True
    if provider == "deepseek":
        return bool(settings.api_key)
    return False


def extract_json_object(content: str) -> dict[str, Any]:
    """Достаёт JSON-объект из ответа модели (JSON mode, но с запасом)."""
    text = (content or "").strip()
    if not text:
        raise ValueError("пустой ответ модели")
    if text.startswith("```"):
        text = _FENCE_RE.sub("", text).strip()
    candidates = [text]
    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last > first:
        candidates.append(text[first : last + 1])
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict):
            return obj
        raise ValueError("JSON не является объектом")
    raise ValueError("не удалось разобрать JSON")


def _validation_summary(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors()[:6]:
        loc = ".".join(str(x) for x in err.get("loc", ())) or "(root)"
        parts.append(f"{loc}: {err.get('msg', 'invalid')}")
    return "; ".join(parts)[:1000] or "ответ не соответствует схеме"


class AIService:
    """Оркестратор структурированных ответов; не содержит бизнес-логики ролей."""

    def __init__(
        self,
        settings: AISettings | None = None,
        *,
        provider: LLMProvider | None = None,
        usage_recorder: UsageRecorder | None = None,
        session_factory: Any | None = None,
    ) -> None:
        self.settings = settings or get_ai_settings()
        self._provider = provider
        self._usage_recorder = usage_recorder
        self._session_factory = session_factory

    # ------------------------------------------------------------------ provider
    @property
    def provider_name(self) -> str:
        if self._provider is not None:
            return getattr(self._provider, "name", self.settings.provider)
        return self.settings.provider

    def _ensure_provider(self) -> LLMProvider:
        if self._provider is not None:
            return self._provider
        provider = (self.settings.provider or "").strip().lower()
        if provider == "deepseek":
            if not self.settings.api_key:
                raise AINotConfigured(
                    "AI-тьютор не настроен: не задан DEEPSEEK_API_KEY. "
                    "Добавьте ключ в окружение или включите AI_PROVIDER=scripted для локального демо."
                )
            self._provider = DeepSeekProvider(
                api_key=self.settings.api_key,
                base_url=self.settings.base_url,
                model=self.settings.model,
                timeout_seconds=self.settings.timeout_seconds,
                connect_timeout_seconds=self.settings.connect_timeout_seconds,
                max_attempts=self.settings.max_attempts,
                backoff_base_seconds=self.settings.backoff_base_seconds,
                backoff_max_seconds=self.settings.backoff_max_seconds,
                max_concurrency=self.settings.max_concurrency,
            )
            return self._provider
        if provider == "scripted":
            self._provider = ScriptedProvider()
            return self._provider
        raise AINotConfigured(
            f"AI-тьютор не настроен: неизвестный AI_PROVIDER={provider!r}. "
            "Допустимые значения: deepseek (production) или scripted (только для тестов/демо)."
        )

    def is_configured(self) -> bool:
        if self._provider is not None:
            return True
        return is_ai_configured(self.settings)

    async def aclose(self) -> None:
        if self._provider is not None:
            await self._provider.aclose()

    # ------------------------------------------------------------------ usage
    def _recorder(self) -> UsageRecorder:
        if self._usage_recorder is not None:
            return self._usage_recorder
        if not self.settings.usage_logging_enabled:
            return NullUsageRecorder()
        return DbUsageRecorder(self._session_factory)

    async def _record(
        self,
        *,
        role: str,
        status: str,
        error_code: str | None,
        usage: LLMUsage,
        cost_usd: float,
        latency_ms: int,
        provider: str,
        model: str,
        request_id: str | None,
        user_id: Any | None,
        tutor_session_id: Any | None,
    ) -> None:
        record: UsageRecord = usage_record_from(
            role=role,
            provider=provider,
            model=model,
            usage=usage,
            estimated_cost_usd=round(cost_usd, 8),
            latency_ms=latency_ms,
            status=status,
            error_code=error_code,
            user_id=user_id,
            tutor_session_id=tutor_session_id,
            request_id=request_id,
        )
        try:
            await self._recorder().record(record)
        except Exception as exc:  # noqa: BLE001 - телеметрия не должна ломать запрос
            logger.warning("AI usage recorder error: %s", type(exc).__name__)

    # ------------------------------------------------------------ main entrypoint
    async def complete_structured(
        self,
        role: str,
        schema: type[T],
        variables: dict[str, Any] | None = None,
        *,
        user_id: Any | None = None,
        tutor_session_id: Any | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        prompt_variables: dict[str, Any] | None = None,
    ) -> StructuredCompletion[T]:
        """Выполнить структурированный вызов роли и вернуть валидированную модель.

        ``variables`` — значения для шаблона промпта (они же доступны
        scripted-провайдеру). ``prompt_variables`` — дополнительные/переопреде-
        ляющие значения только для рендеринга промпта.
        """
        spec = get_prompt(role)
        variables = dict(variables or {})
        render_vars = {**variables, **(prompt_variables or {})}
        system_prompt, user_prompt = render_prompt(role, schema, render_vars)
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        effective_temperature = (
            float(temperature) if temperature is not None else spec.default_temperature
        )
        if role == "tutor" and temperature is None:
            effective_temperature = self.settings.temperature
        effective_max_tokens = int(max_tokens or spec.default_max_tokens)

        settings = self.settings
        provider_name = settings.provider
        model = settings.model
        started = time.perf_counter()
        total_usage = LLMUsage()
        total_cost = 0.0
        total_latency = 0
        last_request_id: str | None = None
        last_finish_reason: str | None = None
        json_attempts = 0
        last_problem = ""

        try:
            provider = self._ensure_provider()
        except AIError as exc:
            await self._record(
                role=role,
                status="error",
                error_code=exc.code,
                usage=total_usage,
                cost_usd=0.0,
                latency_ms=int((time.perf_counter() - started) * 1000),
                provider=provider_name,
                model=model,
                request_id=None,
                user_id=user_id,
                tutor_session_id=tutor_session_id,
            )
            raise

        provider_name = getattr(provider, "name", provider_name) or provider_name
        max_json_attempts = 1 + max(0, int(settings.json_max_retries))

        for json_attempt in range(1, max_json_attempts + 1):
            json_attempts = json_attempt
            request = LLMRequest(
                messages=messages,
                role=role,
                temperature=effective_temperature,
                max_tokens=effective_max_tokens,
                json_mode=True,
                thinking="disabled",
                context={"role": role, "variables": variables},
            )
            attempt_started = time.perf_counter()
            try:
                response = await provider.complete(request)
            except AIError as exc:
                elapsed = int((time.perf_counter() - started) * 1000)
                logger.warning(
                    "AI call failed role=%s provider=%s code=%s detail=%s after_ms=%s json_attempt=%s",
                    role,
                    provider_name,
                    exc.code,
                    exc.detail,
                    elapsed,
                    json_attempt,
                )
                await self._record(
                    role=role,
                    status="error",
                    error_code=exc.code,
                    usage=total_usage,
                    cost_usd=total_cost,
                    latency_ms=elapsed,
                    provider=provider_name,
                    model=model,
                    request_id=last_request_id,
                    user_id=user_id,
                    tutor_session_id=tutor_session_id,
                )
                raise

            call_latency = response.latency_ms or int(
                (time.perf_counter() - attempt_started) * 1000
            )
            total_latency += call_latency
            total_usage.add(response.usage)
            # scripted-провайдер — non-production и бесплатный: стоимость 0.
            if (response.provider or "").lower() != "scripted":
                total_cost += estimate_cost_usd(response.usage, settings)
            last_request_id = response.request_id or last_request_id
            last_finish_reason = response.finish_reason or last_finish_reason
            model = response.model or model
            provider_name = response.provider or provider_name

            parsed: Any = None
            problem = ""
            raw_content = response.content or ""
            try:
                parsed = extract_json_object(raw_content)
                validated = schema.model_validate(parsed)
            except ValidationError as exc:
                problem = _validation_summary(exc)
            except ValueError as exc:
                problem = f"невалидный JSON: {exc}"
            except Exception as exc:  # noqa: BLE001
                problem = f"ошибка валидации: {type(exc).__name__}"
            else:
                elapsed = int((time.perf_counter() - started) * 1000)
                await self._record(
                    role=role,
                    status="success",
                    error_code=None,
                    usage=total_usage,
                    cost_usd=total_cost,
                    latency_ms=elapsed,
                    provider=provider_name,
                    model=model,
                    request_id=last_request_id,
                    user_id=user_id,
                    tutor_session_id=tutor_session_id,
                )
                meta = AIResultMeta(
                    role=role,
                    provider=provider_name,
                    model=model,
                    request_id=last_request_id,
                    usage=total_usage,
                    estimated_cost_usd=round(total_cost, 8),
                    latency_ms=elapsed,
                    prompt_version=spec.version,
                    prompt_fingerprint=prompt_set_fingerprint(),
                    json_attempts=json_attempt,
                    finish_reason=last_finish_reason,
                )
                logger.info(
                    "AI ok role=%s provider=%s model=%s version=%s attempts=%s "
                    "prompt_tokens=%s completion_tokens=%s cost_usd=%.6f latency_ms=%s",
                    role,
                    provider_name,
                    model,
                    spec.version,
                    json_attempt,
                    total_usage.prompt_tokens,
                    total_usage.completion_tokens,
                    total_cost,
                    elapsed,
                )
                return StructuredCompletion(data=validated, meta=meta)

            last_problem = problem
            logger.warning(
                "AI invalid structured response role=%s attempt=%s/%s problem=%s",
                role,
                json_attempt,
                max_json_attempts,
                problem[:300],
            )
            if json_attempt < max_json_attempts:
                # Корректирующий повтор: показываем модели её ответ (если он
                # непустой) и краткую ошибку валидации. Промпт не логируем.
                correction = (
                    "Предыдущий ответ не прошёл проверку: "
                    f"{problem[:1200]}. Верни ТОЛЬКО исправленный JSON-объект "
                    "строго по схеме из системного сообщения. Без Markdown, "
                    "без пояснений и без текста вокруг JSON. Все обязательные "
                    "поля должны присутствовать."
                )
                messages = list(messages)
                if raw_content.strip():
                    messages.append({"role": "assistant", "content": raw_content[:6000]})
                # Ровно одно корректирующее user-сообщение (без двух user подряд
                # после assistant).
                messages.append({"role": "user", "content": correction})

        elapsed = int((time.perf_counter() - started) * 1000)
        logger.warning(
            "AI invalid response exhausted role=%s attempts=%s problem=%s",
            role,
            json_attempts,
            last_problem[:300],
        )
        await self._record(
            role=role,
            status="error",
            error_code="ai_invalid_response",
            usage=total_usage,
            cost_usd=total_cost,
            latency_ms=elapsed,
            provider=provider_name,
            model=model,
            request_id=last_request_id,
            user_id=user_id,
            tutor_session_id=tutor_session_id,
        )
        raise AIInvalidResponse(
            "AI-сервис вернул некорректный структурированный ответ. Попробуйте ещё раз.",
            detail=f"validation_failed: {last_problem[:400]}",
        )


# --------------------------------------------------------------------- singleton
_service: AIService | None = None


def get_ai_service() -> AIService:
    """FastAPI dependency / глобальный сервис. Провайдер создаётся лениво."""
    global _service
    if _service is None:
        _service = AIService()
    return _service


def set_ai_service(service: AIService | None) -> None:
    """Подмена сервиса (тесты/DI)."""
    global _service
    _service = service


def reset_ai_service() -> None:
    global _service
    _service = None


__all__ = [
    "AIResultMeta",
    "AIService",
    "StructuredCompletion",
    "extract_json_object",
    "get_ai_service",
    "is_ai_configured",
    "reset_ai_service",
    "set_ai_service",
]
