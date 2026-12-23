"""Smoke-проверка AI-слоя. По умолчанию НЕ делает платных live-вызовов.

    .\\.venv\\Scripts\\python.exe -m scripts.smoke_ai
        — проверяет конфигурацию, реестр промптов и полный путь
          AIService → prompt → JSON → Pydantic → usage на scripted-провайдере
          (без сети и без ключа; деньги не тратятся).

    .\\.venv\\Scripts\\python.exe -m scripts.smoke_ai --live
        — ЯВНО выполняет один реальный запрос к DeepSeek. Требует
          AI_PROVIDER=deepseek и DEEPSEEK_API_KEY. Тратит деньги (несколько
          сотен токенов). Запускать только с согласия владельца ключа.
          Usage в БД не пишется (smoke), печатается только сводка.

Коды выхода: 0 — ok, 1 — smoke не прошёл, 2 — live невозможен (нет ключа/провайдера).
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # pragma: no cover
            pass


def _planner_context() -> dict[str, Any]:
    return {
        "exam_type": "oge",
        "subject_code": "math",
        "target_score": 24,
        "exam_date": None,
        "daily_minutes": 45,
        "items": [
            {
                "position": 1,
                "title": "Закрыть пробел: Алгебраические выражения и уравнения",
                "topic_title": "Алгебраические выражения и уравнения",
                "priority": 1,
                "mastery_at_plan": 0.25,
            }
        ],
        "weak_topics": [
            {"title": "Алгебраические выражения и уравнения", "mastery": 0.25}
        ],
    }


def _diagnostic_context() -> dict[str, Any]:
    return {
        "exam_type": "oge",
        "subject_code": "math",
        "correct_count": 6,
        "answered_count": 10,
        "ability_estimate": 0.62,
        "readiness_percent": 58,
        "readiness_level": "medium",
        "basis": "6 из 10 ответов верны; сильные темы: Числа и вычисления; зоны роста: Уравнения.",
        "strengths": [{"title": "Числа и вычисления", "mastery": 0.8}],
        "weaknesses": [{"title": "Алгебраические выражения и уравнения", "mastery": 0.3}],
        "gaps": [
            {
                "title": "Алгебраические выражения и уравнения",
                "error_types": ["concept"],
            }
        ],
    }


def _evaluator_task() -> Any:
    from app.services.ai.context import TaskContext

    return TaskContext(
        statement="Найдите значение выражения $5{,}2 \\cdot 3{,}1$.",
        topic_title="Числа и вычисления",
        task_type="short_answer",
        answer_format="decimal",
        correct_answer="16.12",
        solution="5,2 · 3,1 = 16,12. Умножаем 52 на 31, получаем 1612, отделяем две цифры справа.",
        concept_explanation="При умножении десятичных дробей отделяют запятой столько цифр, сколько их после запятой в множителях.",
        hint_ladder=["Сначала умножь 52 на 31.", "Отдели запятой две цифры справа."],
    )


async def _run_scripted_smoke() -> bool:
    """Полный путь на scripted-провайдере (без сети/денег)."""
    from app.services.ai.agents import DiagnosticAgent, EvaluatorAgent, PlannerAgent
    from app.services.ai.config import get_ai_settings
    from app.services.ai.service import AIService
    from app.services.ai.usage import InMemoryUsageRecorder

    base = get_ai_settings()
    settings = dataclasses.replace(base, provider="scripted", api_key="", usage_logging_enabled=False)
    recorder = InMemoryUsageRecorder()
    service = AIService(settings, usage_recorder=recorder)

    planner = await PlannerAgent(service).narrative(_planner_context())
    assert planner.data.rationale.strip(), "planner rationale пуст"
    diag = await DiagnosticAgent(service).summarize(_diagnostic_context())
    assert diag.data.summary.strip(), "diagnostic summary пуст"
    ev = await EvaluatorAgent(service).evaluate(
        task=_evaluator_task(),
        student_answer="15.12",
        deterministic={
            "is_correct": False,
            "score": 0.0,
            "feedback": "Неверно.",
            "error_type": None,
        },
    )
    assert ev.data.is_correct is False, "scripted evaluator не должен признавать неверный ответ верным"
    assert recorder.records, "usage не записан"
    assert all(r.provider == "scripted" for r in recorder.records)
    assert all(r.estimated_cost_usd == 0.0 for r in recorder.records)
    print(
        "scripted self-test: OK "
        f"(roles=planner,diagnostic,evaluator; usage_records={len(recorder.records)}; "
        f"tokens={sum(r.total_tokens for r in recorder.records)}; cost_usd=0)"
    )
    print("  planner.rationale: " + planner.data.rationale[:140])
    print("  evaluator: is_correct=false, error_type=" + str(ev.data.error_type))
    return True


async def _run_live(role: str) -> int:
    """Один реальный запрос к DeepSeek (только по явному --live)."""
    from app.services.ai.agents import DiagnosticAgent, EvaluatorAgent, PlannerAgent
    from app.services.ai.config import get_ai_settings
    from app.services.ai.service import AIService
    from app.services.ai.usage import InMemoryUsageRecorder

    base = get_ai_settings()
    if (base.provider or "").lower() != "deepseek":
        print(
            f"LIVE невозможен: AI_PROVIDER={base.provider!r}. Нужен AI_PROVIDER=deepseek и DEEPSEEK_API_KEY.",
            file=sys.stderr,
        )
        return 2
    if not base.api_key:
        print(
            "LIVE невозможен: DEEPSEEK_API_KEY не задан. Добавьте ключ в backend/.env и повторите.",
            file=sys.stderr,
        )
        return 2

    settings = dataclasses.replace(base, usage_logging_enabled=False)
    recorder = InMemoryUsageRecorder()
    service = AIService(settings, usage_recorder=recorder)
    print(
        f"LIVE-запрос к DeepSeek: model={settings.model}, base_url={settings.base_url}, "
        f"role={role}. Это платный вызов (один запрос)."
    )
    try:
        if role == "planner":
            completion = await PlannerAgent(service).narrative(_planner_context())
            preview = completion.data.rationale
        elif role == "diagnostic":
            completion = await DiagnosticAgent(service).summarize(_diagnostic_context())
            preview = completion.data.summary
        else:
            completion = await EvaluatorAgent(service).evaluate(
                task=_evaluator_task(),
                student_answer="15.12",
                deterministic={
                    "is_correct": False,
                    "score": 0.0,
                    "feedback": "Неверно.",
                    "error_type": None,
                },
            )
            preview = f"is_correct={completion.data.is_correct}, error_type={completion.data.error_type}"
    except Exception as exc:  # noqa: BLE001
        print(f"LIVE smoke FAILED: {type(exc).__name__}: {getattr(exc, 'code', '')} {exc}", file=sys.stderr)
        return 1
    meta = completion.meta
    print("LIVE smoke: OK")
    print(f"  result: {preview[:240]}")
    print(
        f"  provider={meta.provider} model={meta.model} request_id={meta.request_id} "
        f"json_attempts={meta.json_attempts}"
    )
    print(
        f"  tokens: prompt={meta.usage.prompt_tokens} "
        f"(cache_hit={meta.usage.prompt_cache_hit_tokens}, cache_miss={meta.usage.prompt_cache_miss_tokens}) "
        f"completion={meta.usage.completion_tokens} total={meta.usage.total_tokens}"
    )
    print(
        f"  estimated_cost_usd={meta.estimated_cost_usd} latency_ms={meta.latency_ms} "
        f"prompt_version={meta.prompt_version}"
    )
    print("  (usage smoke-скрипта не пишется в ai_usage_logs; обычные вызовы пишутся)")
    return 0


def main(argv: list[str] | None = None) -> int:
    _utf8()
    parser = argparse.ArgumentParser(prog="smoke_ai", description="Smoke-проверка AI-слоя ExamTutor")
    parser.add_argument("--live", action="store_true", help="ЯВНО выполнить один платный запрос к DeepSeek")
    parser.add_argument(
        "--role",
        default="evaluator",
        choices=["evaluator", "planner", "diagnostic"],
        help="Роль для live-запроса (default: evaluator)",
    )
    args = parser.parse_args(argv)

    from app.services.ai.config import get_ai_settings
    from app.services.ai.prompts import list_prompts, prompt_set_fingerprint
    from app.services.ai.service import is_ai_configured

    try:
        settings = get_ai_settings()
    except Exception as exc:  # noqa: BLE001
        print(f"Ошибка загрузки AI-настроек: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print("AI configuration (secrets hidden):")
    print(json.dumps(settings.public_dict(), ensure_ascii=False, indent=2))
    print(f"ai_configured={is_ai_configured(settings)}")
    print(f"prompt_set_fingerprint={prompt_set_fingerprint()}")
    print("prompts:")
    for role, info in list_prompts().items():
        print(
            f"  - {role}: v{info['version']} max_tokens={info['default_max_tokens']} "
            f"temperature={info['default_temperature']}"
        )

    try:
        ok = asyncio.run(_run_scripted_smoke())
    except Exception as exc:  # noqa: BLE001
        print(f"scripted self-test FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if not ok:
        return 1

    if args.live:
        return asyncio.run(_run_live(args.role))

    if (settings.provider or "").lower() == "deepseek" and not settings.api_key:
        print(
            "LIVE-проверка пропущена: DEEPSEEK_API_KEY не задан. "
            "Когда ключ появится: задайте AI_PROVIDER=deepseek, DEEPSEEK_API_KEY и запустите "
            "`python -m scripts.smoke_ai --live` (один платный запрос)."
        )
    else:
        print("LIVE-проверка не выполнялась (запустите с --live, если согласны на платный запрос).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
