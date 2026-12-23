"""Интеграция AI с диагностикой и планом backend-core.

backend-core вызывает эти функции через lazy import и при ``None``
использует детерминированный fallback. Поэтому здесь НИКОГДА не бросаем
исключения наружу: любая ошибка AI (не настроен, недоступен, невалидный
JSON) → ``None`` + warning в лог (без промптов/ключей).

Сигнатуры согласованы с backend-core (2026-12-23):
* ``generate_diagnostic_summary(context, *, user_id=None) -> str | None``
* ``generate_plan_rationale(context, *, user_id=None) -> str | None``
"""

from __future__ import annotations

import logging
from typing import Any

from app.services.ai.agents import DiagnosticAgent, PlannerAgent
from app.services.ai.errors import AIError
from app.services.ai.service import AIService, get_ai_service

logger = logging.getLogger("app.ai.integration")


async def generate_diagnostic_summary(
    context: dict[str, Any],
    *,
    user_id: Any | None = None,
    ai_service: AIService | None = None,
) -> str | None:
    """2–4 предложения резюме диагностики или None (→ детерминированный fallback)."""
    try:
        agent = DiagnosticAgent(ai_service or get_ai_service())
        completion = await agent.summarize(context or {}, user_id=user_id)
        summary = (completion.data.summary or "").strip()
        if not summary:
            return None
        return summary[:2000]
    except AIError as exc:
        logger.warning(
            "generate_diagnostic_summary: AI error code=%s detail=%s; using deterministic fallback",
            exc.code,
            exc.detail,
        )
        return None
    except Exception as exc:  # noqa: BLE001 - fallback обязателен
        logger.warning(
            "generate_diagnostic_summary failed (%s); using deterministic fallback",
            type(exc).__name__,
        )
        return None


async def generate_plan_rationale(
    context: dict[str, Any],
    *,
    user_id: Any | None = None,
    ai_service: AIService | None = None,
) -> str | None:
    """Rationale плана (2–4 предложения) или None (→ детерминированный fallback)."""
    try:
        agent = PlannerAgent(ai_service or get_ai_service())
        completion = await agent.narrative(context or {}, user_id=user_id)
        rationale = (completion.data.rationale or "").strip()
        if not rationale:
            return None
        return rationale[:2000]
    except AIError as exc:
        logger.warning(
            "generate_plan_rationale: AI error code=%s detail=%s; using deterministic fallback",
            exc.code,
            exc.detail,
        )
        return None
    except Exception as exc:  # noqa: BLE001 - fallback обязателен
        logger.warning(
            "generate_plan_rationale failed (%s); using deterministic fallback",
            type(exc).__name__,
        )
        return None


__all__ = ["generate_diagnostic_summary", "generate_plan_rationale"]
