"""DeepSeekProvider / AIService: mock HTTP (httpx.MockTransport), retries, JSON mode.

Никаких live-вызовов: весь HTTP подменён MockTransport-ом.
"""

from __future__ import annotations

import dataclasses
import json
import random
from typing import Any

import httpx
import pytest

from app.services.ai.config import get_ai_settings
from app.services.ai.errors import (
    AIInvalidResponse,
    AINotConfigured,
    AIUnavailable,
)
from app.services.ai.providers.deepseek import DeepSeekProvider, parse_retry_after
from app.services.ai.schemas import PlanNarrative
from app.services.ai.service import AIService
from app.services.ai.usage import InMemoryUsageRecorder

PLANNER_VARS = {
    "exam_type": "oge",
    "subject_code": "math",
    "target_score": 24,
    "exam_date": "не задана",
    "daily_minutes": 45,
    "items": [],
    "weak_topics": [],
    "items_json": "[]",
    "weak_topics_json": "[]",
}
VALID_PLAN = json.dumps(
    {
        "rationale": "Сначала повторяем темы с наименьшим освоением, затем тренируемся.",
        "focus_topics": [],
        "item_notes": None,
    },
    ensure_ascii=False,
)


def _settings(**overrides: Any):
    base = dataclasses.replace(
        get_ai_settings(),
        provider="deepseek",
        api_key="test-key-not-real",
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        max_attempts=3,
        backoff_base_seconds=0.01,
        backoff_max_seconds=0.05,
        timeout_seconds=10.0,
    )
    return dataclasses.replace(base, **overrides)


def _body(content: str, *, prompt=1000, completion=200, hit=400, miss=600, rid="ds-req-1", model="deepseek-flash", reasoning: str | None = None):
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    return {
        "id": rid,
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "prompt_cache_hit_tokens": hit,
            "prompt_cache_miss_tokens": miss,
        },
    }


def _make_service(handler, *, sleep=None, max_attempts=3, base_sleep=0.01, max_sleep=0.05):
    transport = httpx.MockTransport(handler)
    provider = DeepSeekProvider(
        api_key="test-key-not-real",
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        timeout_seconds=10.0,
        max_attempts=max_attempts,
        backoff_base_seconds=base_sleep,
        backoff_max_seconds=max_sleep,
        transport=transport,
        sleep=sleep,
        rng=random.Random(42),
    )
    recorder = InMemoryUsageRecorder()
    service = AIService(
        _settings(max_attempts=max_attempts, backoff_base_seconds=base_sleep, backoff_max_seconds=max_sleep),
        provider=provider,
        usage_recorder=recorder,
    )
    return service, recorder


@pytest.mark.asyncio
async def test_deepseek_success_request_shape_json_mode_thinking_and_cost():
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "json": json.loads(request.content),
            }
        )
        return httpx.Response(
            200,
            json=_body(
                VALID_PLAN,
                prompt=1000,
                completion=200,
                hit=400,
                miss=600,
                reasoning="секретные рассуждения модели, нельзя сохранять",
            ),
        )

    service, recorder = _make_service(handler)
    completion = await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)

    assert completion.data.rationale.startswith("Сначала повторяем")
    assert completion.meta.request_id == "ds-req-1"
    assert completion.meta.provider == "deepseek"
    assert completion.meta.model == "deepseek-flash"
    assert completion.meta.json_attempts == 1
    assert completion.meta.prompt_version == "1.0.0"
    assert completion.meta.usage.prompt_tokens == 1000
    assert completion.meta.usage.prompt_cache_hit_tokens == 400
    assert completion.meta.usage.prompt_cache_miss_tokens == 600
    assert completion.meta.usage.completion_tokens == 200

    # Стоимость: 400*0.006/1e6 + 600*0.30/1e6 + 200*1.20/1e6
    expected_cost = 400 * 0.006 / 1e6 + 600 * 0.30 / 1e6 + 200 * 1.20 / 1e6
    assert completion.meta.estimated_cost_usd == pytest.approx(expected_cost, abs=1e-10)

    # Запрос: OpenAI-совместимый endpoint, Bearer, thinking disabled, JSON mode,
    # deepseek-flash (не deepseek-chat), temperature/max_tokens.
    assert len(captured) == 1
    req = captured[0]
    assert req["url"] == "https://api.deepseek.com/chat/completions"
    assert req["headers"]["authorization"] == "Bearer test-key-not-real"
    assert req["json"]["model"] == "deepseek-flash"
    assert req["json"]["thinking"] == {"type": "disabled"}
    assert req["json"]["response_format"] == {"type": "json_object"}
    assert req["json"]["temperature"] == pytest.approx(0.4)
    assert req["json"]["max_tokens"] == 1200
    assert req["json"]["stream"] is False
    system_msg = req["json"]["messages"][0]
    user_msg = req["json"]["messages"][1]
    assert system_msg["role"] == "system" and user_msg["role"] == "user"
    assert "JSON" in system_msg["content"]
    assert "PlanNarrative" in system_msg["content"] or "rationale" in system_msg["content"]
    assert "rationale" in system_msg["content"]
    assert "JSON" in system_msg["content"]

    # usage-лог: success, без reasoning_content/промптов.
    assert len(recorder.records) == 1
    rec = recorder.records[0]
    assert rec.status == "success"
    assert rec.role == "planner"
    assert rec.provider == "deepseek"
    assert rec.model == "deepseek-flash"
    assert rec.prompt_tokens == 1000 and rec.completion_tokens == 200
    assert rec.total_tokens == 1200
    assert rec.estimated_cost_usd == pytest.approx(expected_cost, abs=1e-10)
    assert rec.request_id == "ds-req-1"
    assert rec.error_code is None


@pytest.mark.asyncio
async def test_retry_on_429_honours_retry_after_then_succeeds():
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429, json={"error": {"message": "rate limit"}}, headers={"Retry-After": "2"}
            )
        return httpx.Response(200, json=_body(VALID_PLAN))

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    service, recorder = _make_service(handler, sleep=fake_sleep)
    completion = await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)
    assert completion.meta.json_attempts == 1
    assert calls["n"] == 2
    assert len(sleeps) == 1
    # Retry-After=2 учтён (а не только backoff 0.01).
    assert sleeps[0] >= 2.0
    assert sleeps[0] <= 60.0
    assert recorder.records[-1].status == "success"


@pytest.mark.asyncio
async def test_retry_on_500_exhausted_raises_ai_unavailable_and_logs_error():
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503, json={"error": {"message": "overloaded"}})

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    service, recorder = _make_service(handler, sleep=fake_sleep, max_attempts=3, base_sleep=0.01, max_sleep=0.03)
    with pytest.raises(AIUnavailable) as exc_info:
        await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)
    assert exc_info.value.code == "ai_unavailable"
    assert exc_info.value.http_status == 503
    assert calls["n"] == 3
    assert len(sleeps) == 2
    assert all(0.0 <= s <= 0.05 for s in sleeps)
    assert len(recorder.records) == 1
    assert recorder.records[0].status == "error"
    assert recorder.records[0].error_code == "ai_unavailable"
    assert recorder.records[0].estimated_cost_usd == 0.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,expected_exc,expected_code,expected_attempts",
    [
        (400, AIUnavailable, "ai_unavailable", 1),
        (402, AIUnavailable, "ai_unavailable", 1),
        (422, AIUnavailable, "ai_unavailable", 1),
        (401, AINotConfigured, "ai_not_configured", 1),
        (403, AINotConfigured, "ai_not_configured", 1),
    ],
)
async def test_non_retryable_client_errors(status, expected_exc, expected_code, expected_attempts):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(status, json={"error": {"message": "nope"}})

    service, recorder = _make_service(handler)
    with pytest.raises(expected_exc) as exc_info:
        await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)
    assert exc_info.value.code == expected_code
    assert calls["n"] == expected_attempts
    assert recorder.records[-1].status == "error"
    assert recorder.records[-1].error_code == expected_code
    # Ключ не утекает в сообщение об ошибке.
    assert "test-key-not-real" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_network_timeout_is_retried_then_ai_unavailable():
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ConnectTimeout("timeout", request=request)

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    service, recorder = _make_service(handler, sleep=fake_sleep, max_attempts=3)
    with pytest.raises(AIUnavailable):
        await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)
    assert calls["n"] == 3
    assert len(sleeps) == 2
    assert recorder.records[-1].error_code == "ai_unavailable"


@pytest.mark.asyncio
async def test_invalid_json_retried_with_correction_then_validates():
    requests_seen: list[dict[str, Any]] = []
    responses = [
        httpx.Response(200, json=_body("это не JSON", prompt=500, completion=50, hit=0, miss=500)),
        httpx.Response(200, json=_body(VALID_PLAN, prompt=700, completion=100, hit=100, miss=600)),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(json.loads(request.content))
        return responses[len(requests_seen) - 1]

    service, recorder = _make_service(handler)
    completion = await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)
    assert completion.data.rationale.startswith("Сначала")
    assert completion.meta.json_attempts == 2
    # usage агрегирован по обоим вызовам
    assert completion.meta.usage.prompt_tokens == 1200
    assert completion.meta.usage.completion_tokens == 150
    assert len(requests_seen) == 2
    second = requests_seen[1]
    assert len(second["messages"]) >= 4
    assert second["messages"][-2]["role"] == "assistant"
    assert "не JSON" in second["messages"][-2]["content"]
    assert second["messages"][-1]["role"] == "user"
    assert "JSON" in second["messages"][-1]["content"]
    assert len(recorder.records) == 1
    assert recorder.records[0].status == "success"
    assert recorder.records[0].prompt_tokens == 1200


@pytest.mark.asyncio
async def test_schema_invalid_and_empty_content_eventually_ai_invalid_response_502():
    bad = json.dumps({"rationale": "", "focus_topics": []}, ensure_ascii=False)  # нарушает min_length
    responses = [
        httpx.Response(200, json=_body(bad, prompt=500, completion=20, hit=0, miss=500)),
        httpx.Response(200, json=_body("", prompt=500, completion=0, hit=0, miss=500)),
    ]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return responses[calls["n"] - 1]

    service, recorder = _make_service(handler)
    with pytest.raises(AIInvalidResponse) as exc_info:
        await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)
    assert exc_info.value.code == "ai_invalid_response"
    assert exc_info.value.http_status == 502
    assert calls["n"] == 2  # 1 попытка + 1 JSON-retry
    assert len(recorder.records) == 1
    assert recorder.records[0].status == "error"
    assert recorder.records[0].error_code == "ai_invalid_response"
    assert recorder.records[0].prompt_tokens == 1000  # usage обоих вызовов сохранён


@pytest.mark.asyncio
async def test_missing_api_key_raises_ai_not_configured_503_without_http():
    called = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        called["n"] += 1
        return httpx.Response(200, json=_body(VALID_PLAN))

    settings = _settings(api_key="")
    provider = DeepSeekProvider(api_key="dummy", transport=httpx.MockTransport(handler))
    # Провайдер передан, но сервис с пустым ключом и БЕЗ провайдера → 503.
    recorder = InMemoryUsageRecorder()
    service = AIService(settings, usage_recorder=recorder)
    with pytest.raises(AINotConfigured) as exc_info:
        await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)
    assert exc_info.value.code == "ai_not_configured"
    assert exc_info.value.http_status == 503
    assert called["n"] == 0
    assert len(recorder.records) == 1 and recorder.records[0].error_code == "ai_not_configured"
    await provider.aclose()


@pytest.mark.asyncio
async def test_json_fence_is_tolerated():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_body("```json\n" + VALID_PLAN + "\n```"))

    service, _ = _make_service(handler)
    completion = await service.complete_structured("planner", PlanNarrative, PLANNER_VARS)
    assert completion.data.rationale.startswith("Сначала")
    assert completion.meta.json_attempts == 1


def test_parse_retry_after_seconds_and_http_date():
    assert parse_retry_after("3") == 3.0
    assert parse_retry_after("0.5") == 0.5
    assert parse_retry_after("-1") == 0.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("мусор") is None
    # HTTP-дата в прошлом → 0
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
