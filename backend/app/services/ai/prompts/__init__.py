"""Реестр системных промптов 5 ролей и рендеринг шаблонов.

Версионирование: у каждого промпта ``VERSION`` (semver), плюс общий
``prompt_set_fingerprint()`` — sha256 от содержимого всех промптов. Версия
попадает в метаданные вызова (``StructuredCompletion.meta.prompt_version``)
и в docs/AI.md. Промпты не редактируются из БД/UI.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from app.services.ai.prompts import (
    diagnostic_system,
    evaluator_system,
    explainer_system,
    planner_system,
    tutor_system,
)

_PLACEHOLDER_RE = re.compile(r"\{\{([a-zA-Z0-9_]+)\}\}")


@dataclass(frozen=True, slots=True)
class PromptSpec:
    role: str
    version: str
    system: str
    user_template: str
    example: str
    default_max_tokens: int
    default_temperature: float


_SPECS: dict[str, PromptSpec] = {
    "tutor": PromptSpec(
        role="tutor",
        version=tutor_system.VERSION,
        system=tutor_system.SYSTEM_PROMPT,
        user_template=tutor_system.USER_TEMPLATE,
        example=tutor_system.EXAMPLE,
        default_max_tokens=1800,
        default_temperature=0.4,
    ),
    "evaluator": PromptSpec(
        role="evaluator",
        version=evaluator_system.VERSION,
        system=evaluator_system.SYSTEM_PROMPT,
        user_template=evaluator_system.USER_TEMPLATE,
        example=evaluator_system.EXAMPLE,
        default_max_tokens=900,
        default_temperature=0.2,
    ),
    "diagnostic": PromptSpec(
        role="diagnostic",
        version=diagnostic_system.VERSION,
        system=diagnostic_system.SYSTEM_PROMPT,
        user_template=diagnostic_system.USER_TEMPLATE,
        example=diagnostic_system.EXAMPLE,
        default_max_tokens=1200,
        default_temperature=0.4,
    ),
    "planner": PromptSpec(
        role="planner",
        version=planner_system.VERSION,
        system=planner_system.SYSTEM_PROMPT,
        user_template=planner_system.USER_TEMPLATE,
        example=planner_system.EXAMPLE,
        default_max_tokens=1200,
        default_temperature=0.4,
    ),
    "explainer": PromptSpec(
        role="explainer",
        version=explainer_system.VERSION,
        system=explainer_system.SYSTEM_PROMPT,
        user_template=explainer_system.USER_TEMPLATE,
        example=explainer_system.EXAMPLE,
        default_max_tokens=1200,
        default_temperature=0.4,
    ),
}

ROLES: tuple[str, ...] = ("tutor", "evaluator", "diagnostic", "planner", "explainer")


def get_prompt(role: str) -> PromptSpec:
    key = (role or "").strip().lower()
    if key not in _SPECS:
        raise KeyError(f"Unknown AI role: {role!r}")
    return _SPECS[key]


def list_prompts() -> dict[str, dict[str, Any]]:
    return {
        role: {
            "version": spec.version,
            "default_max_tokens": spec.default_max_tokens,
            "default_temperature": spec.default_temperature,
        }
        for role, spec in _SPECS.items()
    }


def prompt_set_fingerprint() -> str:
    payload = json.dumps(
        {
            role: {
                "version": spec.version,
                "system": spec.system,
                "user_template": spec.user_template,
                "example": spec.example,
            }
            for role, spec in sorted(_SPECS.items())
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _fill(template: str, variables: dict[str, Any], *, missing: str = "—") -> str:
    def repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in variables:
            return missing
        value = variables[key]
        if value is None:
            return missing
        if isinstance(value, str):
            return value
        return str(value)

    return _PLACEHOLDER_RE.sub(repl, template)


def render_prompt(
    role: str, schema: type[Any], variables: dict[str, Any] | None = None
) -> tuple[str, str]:
    """Возвращает (system, user) для роли.

    ``schema`` — Pydantic-модель; её JSON Schema и пример из реестра
    подставляются в системный промпт. Переменные подставляются в
    user-шаблон; отсутствующие заменяются на «—».
    """
    spec = get_prompt(role)
    variables = dict(variables or {})
    schema_json = json.dumps(
        schema.model_json_schema(), ensure_ascii=False, separators=(",", ":")
    )
    system = (
        spec.system.replace("{{json_schema}}", schema_json).replace(
            "{{json_example}}", spec.example
        )
    )
    user = _fill(spec.user_template, variables)
    return system, user


__all__ = [
    "ROLES",
    "PromptSpec",
    "get_prompt",
    "list_prompts",
    "prompt_set_fingerprint",
    "render_prompt",
]
