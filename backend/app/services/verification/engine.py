"""Verification Engine: объединение Level 1–5 в один вердикт (§2.6).

Уровни:
  1. Эталонный ответ задания — существующий детерминированный чекер
     (``app.services.answers.evaluate_answer``), авторитетен для ``is_correct``.
  2. SymPy-правила (``sympy_expression``, ``equation_roots``,
     ``symbolic_equivalence``, ``numeric_tolerance``, ``domain_check``).
  3. Структурированные критерии (``criteria_check``) / критерии задания.
  4. Опциональная независимая AI-проверка (``VERIFIER_PROVIDER``/
     ``VERIFIER_MODEL``) или инъектируемый ``context['ai_verifier']``.
     Тот же провайдер+модель, что и генерация, независимостью не считается:
     ``independent=False``, ``method='ai_review'``, confidence ≤ 0.55,
     предупреждение и событие ``ai_quality_events``.
  5. Ручная проверка экспертом — ``quality.apply_manual_review`` (админка).

Комбинирование (по §2.6):
  * эталон + программное подтверждение → ``programmatic``, 0.97, confirmed;
  * только эталон → ``reference_answer``/``official_reference``, 0.95;
  * эталон=False, программа=True → is_correct=True, ``programmatic``, 0.97,
    предупреждение о расхождении + событие ``verification_conflict``;
  * эталон=True, программа=False → is_correct=True (эталон авторитетен),
    ``needs_review``, requires_manual_review=True, событие;
  * нет эталона и нет программы → независимая AI-проверка (если настроена),
    иначе ``unverified``/``needs_review`` + событие ``manual_review``.

Публичная точка входа:
    VerificationEngine().verify_task_answer(db, task, answer, *,
        user_id=None, attempt_id=None, tutor_session_id=None,
        tutor_message_id=None, context=None) -> VerificationResultOut
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.verification import (
    AI_CONFIDENCE_CAP_INDEPENDENT,
    AI_CONFIDENCE_CAP_SAME_MODEL,
    PROGRAMMATIC_CONFIDENCE,
    REFERENCE_CONFIDENCE,
    AnswerCorrectnessDimension,
    CriteriaComplianceDimension,
    ExplanationQualityDimension,
    VerificationDimensions,
    VerificationResultOut,
    status_label_for_method,
)
from app.services.verification.explanation import (
    explanation_quality_for,
    with_explanation_quality,
)
from app.services.verification.quality import record_quality_event
from app.services.verification.sympy_checker import (
    DEFAULT_RULE_TIMEOUT_SECONDS,
    RuleOutcome,
    check_rule,
    rule_type_of,
)

logger = logging.getLogger(__name__)

# Типы правил, которые самостоятельно подтверждают/опровергают ответ.
CONFIRMING_RULE_TYPES = frozenset(
    {"sympy_expression", "equation_roots", "symbolic_equivalence", "numeric_tolerance"}
)
CONSTRAINT_RULE_TYPES = frozenset({"domain_check"})
CRITERIA_RULE_TYPES = frozenset({"criteria_check"})

_AI_ENV_PROVIDER = "VERIFIER_PROVIDER"
_AI_ENV_MODEL = "VERIFIER_MODEL"


def _env_setting(key: str, settings_attrs: tuple[str, ...] = ()) -> str | None:
    """Значение VERIFIER_*: process env → Settings → .env (локальный запуск).

    Порядок важен: реальные env-переменные (Docker/тесты) приоритетнее;
    Settings — если lead добавит поля; .env — чтобы локальный uvicorn без
    экспорта переменных тоже видел VERIFIER_* (как это делает Settings для
    остальных настроек). Секреты не логируются.
    """
    raw = os.environ.get(key)
    if raw is not None and raw.strip():
        return raw.strip()
    try:
        from app.core.config import get_settings

        settings = get_settings()
        for attr in settings_attrs:
            value = getattr(settings, attr, None)
            if value is not None and str(value).strip():
                return str(value).strip()
    except Exception:  # noqa: BLE001 - конфиг необязателен для движка
        pass
    try:
        from dotenv import dotenv_values
        from app.core.config import BACKEND_DIR, ROOT_DIR

        for path in (ROOT_DIR / ".env", BACKEND_DIR / ".env"):
            if path.exists():
                values = dotenv_values(path)
                value = values.get(key)
                if value is not None and str(value).strip():
                    return str(value).strip()
    except Exception:  # noqa: BLE001 - .env может отсутствовать/быть недоступен
        pass
    return None


# ---------------------------------------------------------------------------
# Вспомогательные структуры
# ---------------------------------------------------------------------------


@dataclass
class _ReferenceEvidence:
    available: bool = False
    is_correct: bool | None = None
    correct_answer: str | None = None
    method: str = "reference_answer"
    error: str | None = None


@dataclass
class _AIReview:
    available: bool = False
    invalid: bool = False
    is_correct: bool | None = None
    confidence: float | None = None
    explanation: str = ""
    provider: str | None = None
    model: str | None = None
    independent: bool = False
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class _EngineView:
    result: VerificationResultOut
    status: str
    events: list[dict[str, Any]] = field(default_factory=list)


class _NullContext:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


def _nested(db: Any) -> Any:
    """Savepoint, если сессия его поддерживает; иначе пустой контекст."""
    if hasattr(db, "begin_nested"):
        return db.begin_nested()
    return _NullContext()


def _task_attr(task: Any, key: str, default: Any = None) -> Any:
    if isinstance(task, dict):
        return task.get(key, default)
    return getattr(task, key, default)


def _task_source_kind(task: Any) -> str | None:
    source = _task_attr(task, "source", None)
    if source is None:
        return None
    if isinstance(source, dict):
        value = source.get("kind")
    else:
        value = getattr(source, "kind", None)
    return str(value) if value else None


def _task_answer_row(task: Any) -> Any:
    return _task_attr(task, "answer", None)


def _rule_attr(rule: Any, key: str, default: Any = None) -> Any:
    if isinstance(rule, dict):
        return rule.get(key, default)
    return getattr(rule, key, default)


def _dedupe_strings(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = str(item)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


# ---------------------------------------------------------------------------
# Level 1: эталонный чекер
# ---------------------------------------------------------------------------


def _evaluate_reference(task: Any, answer: str) -> _ReferenceEvidence:
    """Проверить ответ существующим детерминированным чекером (authoritative)."""
    answer_row = _task_answer_row(task)
    correct_answer = getattr(answer_row, "correct_answer", None) if answer_row is not None else None
    method = "official_reference" if _task_source_kind(task) == "official_fipi" else "reference_answer"
    if answer_row is None or correct_answer is None:
        return _ReferenceEvidence(
            available=False,
            is_correct=None,
            correct_answer=str(correct_answer) if correct_answer is not None else None,
            method=method,
            error=None,
        )
    try:
        from app.services.answers import evaluate_answer

        check = evaluate_answer(task, answer)
        return _ReferenceEvidence(
            available=True,
            is_correct=bool(check.is_correct),
            correct_answer=str(correct_answer),
            method=method,
            error=None,
        )
    except Exception as exc:  # noqa: BLE001 - не ломаем основной сценарий
        logger.warning("Эталонная проверка недоступна: %s: %s", type(exc).__name__, str(exc)[:200])
        return _ReferenceEvidence(
            available=False,
            is_correct=None,
            correct_answer=str(correct_answer),
            method=method,
            error=f"Эталонная проверка недоступна ({type(exc).__name__}); выполнена программная проверка.",
        )


# ---------------------------------------------------------------------------
# Комбинирование правил
# ---------------------------------------------------------------------------


def _derive_programmatic(
    answer_outcomes: list[RuleOutcome], domain_outcomes: list[RuleOutcome]
) -> bool | None:
    """True — все подтверждающие правила и ограничения выполнены; False — есть опровержение."""
    if any(outcome.confirmed is False for outcome in answer_outcomes) or any(
        outcome.confirmed is False for outcome in domain_outcomes
    ):
        return False
    if (
        answer_outcomes
        and all(outcome.confirmed is True for outcome in answer_outcomes)
        and all(outcome.confirmed is True for outcome in domain_outcomes)
    ):
        return True
    return None


def _rule_evidence(outcomes: list[RuleOutcome]) -> list[dict[str, Any]]:
    return [
        {
            "code": outcome.rule_code,
            "rule_type": outcome.rule_type,
            "confirmed": outcome.confirmed,
            "computed_answer": outcome.computed_answer,
            "warnings": list(outcome.warnings),
        }
        for outcome in outcomes
    ]


def _explanation_dimension(context: dict[str, Any]) -> ExplanationQualityDimension:
    raw = context.get("explanation_quality")
    if isinstance(raw, ExplanationQualityDimension):
        return raw
    if isinstance(raw, dict):
        try:
            return ExplanationQualityDimension(**raw)
        except Exception:  # noqa: BLE001 - некорректный контекст → not_assessed
            return explanation_quality_for(status="not_assessed")
    if isinstance(raw, str) and raw.strip():
        return explanation_quality_for(status=raw.strip())
    source = context.get("explanation_source") or "none"
    method = context.get("explanation_method")
    note = context.get("explanation_note")
    return explanation_quality_for(source=str(source), method=method, note=note)


def _criteria_compliance(
    task: Any,
    outcomes: list[RuleOutcome],
    context: dict[str, Any],
) -> tuple[CriteriaComplianceDimension, bool, str | None]:
    """Вернуть (dimension, auto_failed, failure_note)."""
    criteria_outcomes = [outcome for outcome in outcomes if outcome.rule_type == "criteria_check"]
    answer_row = _task_answer_row(task)
    task_criteria = getattr(answer_row, "criteria", None) if answer_row is not None else None
    if context.get("criteria") is not None:
        task_criteria = context["criteria"]

    if criteria_outcomes:
        criteria_payload: Any = None
        for outcome in criteria_outcomes:
            if outcome.details.get("criteria"):
                criteria_payload = outcome.details["criteria"]
                break
        if criteria_payload is None:
            criteria_payload = task_criteria
        if all(outcome.confirmed is True for outcome in criteria_outcomes):
            return (
                CriteriaComplianceDimension(
                    status="matches",
                    criteria=criteria_payload,
                    note="Все автоматически проверяемые критерии выполнены.",
                ),
                False,
                None,
            )
        if any(outcome.confirmed is False for outcome in criteria_outcomes):
            failed: list[str] = []
            for outcome in criteria_outcomes:
                failed.extend(str(item) for item in outcome.details.get("failed", []))
            note = "Автоматическая проверка критериев не пройдена: " + (
                "; ".join(failed) if failed else "см. предупреждения"
            )
            return (
                CriteriaComplianceDimension(status="manual_review", criteria=criteria_payload, note=note),
                True,
                note,
            )
        manual: list[str] = []
        for outcome in criteria_outcomes:
            manual.extend(str(item) for item in outcome.details.get("manual", []))
        note = "Часть критериев требует проверки экспертом: " + (
            "; ".join(manual) if manual else "см. критерии"
        )
        return (
            CriteriaComplianceDimension(status="manual_review", criteria=criteria_payload, note=note),
            False,
            None,
        )

    if task_criteria:
        return (
            CriteriaComplianceDimension(
                status="manual_review",
                criteria=task_criteria,
                note=(
                    "Критерии развёрнутого ответа проверяются экспертом; "
                    "автоматически проверен только итоговый ответ."
                ),
            ),
            False,
            None,
        )
    return (
        CriteriaComplianceDimension(
            status="not_applicable",
            criteria=None,
            note="Критерии не заданы; проверяется только итоговый ответ.",
        ),
        False,
        None,
    )


# ---------------------------------------------------------------------------
# Level 4: AI-проверка
# ---------------------------------------------------------------------------


def _ai_env() -> dict[str, Any]:
    provider = _env_setting(_AI_ENV_PROVIDER, ("verifier_provider",)) or None
    model = _env_setting(_AI_ENV_MODEL, ("verifier_model",)) or None
    base_url = _env_setting("VERIFIER_BASE_URL", ("verifier_base_url",)) or None
    api_key = _env_setting("VERIFIER_API_KEY", ("verifier_api_key",)) or None
    try:
        timeout = float(_env_setting("VERIFIER_TIMEOUT_SECONDS", ("verifier_timeout_seconds",)) or 25)
    except ValueError:
        timeout = 25.0
    return {
        "provider": provider,
        "model": model,
        "base_url": base_url,
        "api_key": api_key,
        "timeout": max(3.0, timeout),
    }


def _ai_enabled(context: dict[str, Any]) -> bool:
    if context.get("enable_ai_review") is False:
        return False
    if context.get("ai_verifier") is not None or context.get("verifier") is not None:
        return True
    env = _ai_env()
    return bool(env["provider"] and env["model"])


def _should_call_ai(context: dict[str, Any], reference: _ReferenceEvidence, programmatic: bool | None) -> bool:
    if not _ai_enabled(context):
        return False
    if context.get("force_ai_review"):
        return True
    if not reference.available and programmatic is None:
        return True
    if (
        reference.available
        and programmatic is not None
        and reference.is_correct != programmatic
        and context.get("ai_review_on_conflict")
    ):
        return True
    return False


def _generation_identity(context: dict[str, Any]) -> tuple[str | None, str | None]:
    provider = context.get("generation_provider") or os.environ.get("AI_PROVIDER")
    model = context.get("generation_model") or os.environ.get("DEEPSEEK_MODEL")
    if not provider or not model:
        try:
            from app.services.ai.config import get_ai_settings

            settings = get_ai_settings()
            provider = provider or getattr(settings, "provider", None)
            model = model or getattr(settings, "model", None)
        except Exception:  # noqa: BLE001 - конфиг AI необязателен
            pass
    return (str(provider) if provider else None, str(model) if model else None)


def _normalize_ai_result(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    data: Any = raw
    if not isinstance(raw, dict):
        for attribute in ("model_dump", "to_dict", "dict"):
            method = getattr(raw, attribute, None)
            if callable(method):
                try:
                    data = method()
                    break
                except Exception:  # noqa: BLE001
                    data = None
        else:
            data = None
        if data is None:
            data = {
                key: getattr(raw, key)
                for key in ("is_correct", "confidence", "explanation", "provider", "model", "independent", "warnings")
                if hasattr(raw, key)
            }
    if not isinstance(data, dict):
        return None
    is_correct = data.get("is_correct")
    if isinstance(is_correct, str):
        lowered = is_correct.strip().lower()
        if lowered in {"true", "yes", "1", "верно"}:
            is_correct = True
        elif lowered in {"false", "no", "0", "неверно"}:
            is_correct = False
        else:
            is_correct = None
    if not isinstance(is_correct, bool):
        return None
    confidence_raw = data.get("confidence")
    try:
        confidence = float(confidence_raw) if confidence_raw is not None else None
    except (TypeError, ValueError):
        confidence = None
    if confidence is not None:
        confidence = min(max(confidence, 0.0), 1.0)
    warnings = data.get("warnings") or []
    if isinstance(warnings, str):
        warnings = [warnings]
    independent = data.get("independent")
    return {
        "is_correct": is_correct,
        "confidence": confidence,
        "explanation": str(data.get("explanation") or ""),
        "provider": str(data["provider"]) if data.get("provider") else None,
        "model": str(data["model"]) if data.get("model") else None,
        "independent": independent if isinstance(independent, bool) else None,
        "warnings": [str(item) for item in warnings],
    }


def _extract_json_object(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def _http_ai_verifier(payload: dict[str, Any], *, env: dict[str, Any]) -> dict[str, Any]:
    """Опциональная OpenAI-совместимая AI-проверка (только если VERIFIER_* заданы)."""
    import httpx

    provider = str(env.get("provider") or "").strip().lower()
    model = env.get("model")
    base_url = (env.get("base_url") or "").strip()
    if not base_url:
        if provider == "deepseek":
            base_url = _env_setting("DEEPSEEK_BASE_URL", ("deepseek_base_url",)) or "https://api.deepseek.com"
        elif provider == "openai":
            base_url = "https://api.openai.com/v1"
        else:
            raise ValueError("VERIFIER_BASE_URL не задан для AI-проверки.")
    endpoint = base_url.rstrip("/") + "/chat/completions"
    api_key = env.get("api_key")
    if not api_key and provider == "deepseek":
        api_key = _env_setting("DEEPSEEK_API_KEY", ("deepseek_api_key",)) or None
    if not api_key:
        raise ValueError("Не задан VERIFIER_API_KEY для AI-проверки.")
    system_prompt = (
        "Ты — независимый эксперт-методист по математике. Проверь, верен ли ответ ученика. "
        "Верни строго один JSON-объект без markdown: "
        '{"is_correct": true или false, "confidence": число от 0 до 1, '
        '"explanation": "краткое объяснение на русском"}.'
    )
    request_body = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
    }
    async with httpx.AsyncClient(timeout=float(env.get("timeout") or 25.0)) as client:
        response = await client.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=request_body,
        )
        response.raise_for_status()
        data = response.json()
    content = ""
    try:
        content = str(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError):
        return {"is_correct": None, "confidence": None, "explanation": "", "invalid": True}
    parsed = _extract_json_object(content)
    if parsed is None:
        return {"is_correct": None, "confidence": None, "explanation": "", "invalid": True}
    parsed.setdefault("provider", env.get("provider"))
    parsed.setdefault("model", model)
    return parsed


# ---------------------------------------------------------------------------
# Движок
# ---------------------------------------------------------------------------


class VerificationEngine:
    """Оркестратор проверки ответа/рассуждения и сохранения результата."""

    def __init__(self, *, default_rule_timeout: float = DEFAULT_RULE_TIMEOUT_SECONDS) -> None:
        self.default_rule_timeout = max(0.05, float(default_rule_timeout))

    # ------------------------------------------------------------------ rules
    async def _load_rules(
        self, db: AsyncSession | None, task: Any, context: dict[str, Any]
    ) -> tuple[list[Any], str | None]:
        if "rules" in context:
            return list(context.get("rules") or []), None
        task_id = _task_attr(task, "id", None)
        if db is None or task_id is None:
            return [], None
        try:
            from app.models.extension import VerificationRule

            statement = (
                select(VerificationRule)
                .where(
                    VerificationRule.task_id == task_id,
                    VerificationRule.is_active.is_(True),
                )
                .order_by(VerificationRule.code.asc())
            )
            if hasattr(db, "begin_nested"):
                async with db.begin_nested():
                    rows = (await db.scalars(statement)).all()
            else:  # pragma: no cover
                rows = (await db.scalars(statement)).all()
            return list(rows), None
        except Exception as exc:  # noqa: BLE001 - правила не должны ломать проверку
            logger.warning(
                "Не удалось загрузить verification_rules: %s: %s",
                type(exc).__name__,
                str(exc)[:200],
            )
            return [], "Не удалось загрузить правила проверки; выполнена только эталонная проверка."

    # ------------------------------------------------------------------ AI
    async def _run_ai_review(
        self,
        context: dict[str, Any],
        task: Any,
        answer_text: str,
        reference: _ReferenceEvidence,
        outcomes: list[RuleOutcome],
        programmatic: bool | None,
    ) -> _AIReview | None:
        verifier = context.get("ai_verifier") or context.get("verifier")
        env = _ai_env()
        verifier_provider = context.get("verifier_provider") or env["provider"]
        verifier_model = context.get("verifier_model") or env["model"]
        generation_provider, generation_model = _generation_identity(context)

        if verifier is None:
            if not (verifier_provider and verifier_model):
                return _AIReview(
                    available=False,
                    error="not_configured",
                    warnings=["Независимая AI-проверка не настроена (VERIFIER_PROVIDER/VERIFIER_MODEL)."],
                )
            if not env["api_key"] and str(verifier_provider).strip().lower() != "deepseek":
                return _AIReview(
                    available=False,
                    error="missing_api_key",
                    warnings=["AI-проверка не настроена: отсутствует VERIFIER_API_KEY."],
                )
            if not env["api_key"] and not _env_setting("DEEPSEEK_API_KEY", ("deepseek_api_key",)):
                return _AIReview(
                    available=False,
                    error="missing_api_key",
                    warnings=["AI-проверка не настроена: отсутствует API-ключ верификатора."],
                )

            async def _default_verifier(payload: dict[str, Any]) -> dict[str, Any]:
                return await _http_ai_verifier(payload, env=env)

            verifier = _default_verifier

        payload: dict[str, Any] = {
            "task": {
                "slug": _task_attr(task, "slug", None),
                "statement": _task_attr(task, "statement", None),
                "answer_format": _task_attr(task, "answer_format", None),
                "reference_answer": reference.correct_answer,
            },
            "student_answer": answer_text,
            "reference_is_correct": reference.is_correct if reference.available else None,
            "programmatic": {
                "confirmed": programmatic,
                "rules": _rule_evidence(outcomes),
            },
            "instruction": "Верни JSON {is_correct: bool, confidence: 0..1, explanation: str}.",
        }
        try:
            raw_result = verifier(payload)
            if inspect.isawaitable(raw_result):
                raw_result = await raw_result
        except Exception as exc:  # noqa: BLE001 - сбой AI не должен ломать запрос
            logger.warning("AI-проверка завершилась ошибкой: %s: %s", type(exc).__name__, str(exc)[:200])
            return _AIReview(
                available=False,
                invalid=True,
                error=f"{type(exc).__name__}: {str(exc)[:160]}",
                warnings=["AI-проверка недоступна: сервис верификатора вернул ошибку."],
            )

        normalized = _normalize_ai_result(raw_result)
        if normalized is None:
            return _AIReview(
                available=False,
                invalid=True,
                error="invalid_ai_response",
                warnings=["AI-проверка вернула некорректный ответ; результат не использован."],
            )

        effective_provider = normalized.get("provider") or verifier_provider
        effective_model = normalized.get("model") or verifier_model

        same_pair = False
        independent = False
        if generation_provider and generation_model and effective_provider and effective_model:
            same_pair = (
                str(effective_provider).strip().lower(),
                str(effective_model).strip().lower(),
            ) == (
                str(generation_provider).strip().lower(),
                str(generation_model).strip().lower(),
            )
            independent = not same_pair
        if normalized.get("independent") is False:
            independent = False
        if normalized.get("independent") is True and generation_provider and generation_model:
            independent = not same_pair

        ai = _AIReview(
            available=True,
            is_correct=normalized["is_correct"],
            confidence=normalized.get("confidence"),
            explanation=normalized.get("explanation") or "",
            provider=str(effective_provider) if effective_provider else None,
            model=str(effective_model) if effective_model else None,
            independent=independent,
            warnings=list(normalized.get("warnings") or []),
        )
        if not independent:
            ai.warnings.append(
                "AI-проверка не является независимой: провайдер/модель совпадают с генерацией ответа "
                "(или не удалось подтвердить различие); уверенность ограничена 0.55."
            )
        return ai

    # ------------------------------------------------------------ main entry
    async def verify_task_answer(
        self,
        db: AsyncSession | None,
        task: Any,
        answer: Any,
        *,
        user_id: Any = None,
        attempt_id: Any = None,
        tutor_session_id: Any = None,
        tutor_message_id: Any = None,
        context: dict[str, Any] | None = None,
        persist: bool = True,
    ) -> VerificationResultOut:
        """Проверить ответ задания и (при ``db``/``user_id``) сохранить результат.

        ``db=None`` → чистая проверка без БД (удобно для unit-тестов).
        ``context`` поддерживает: ``rules`` (готовый список правил вместо БД),
        ``explanation_source``/``explanation_quality``, ``criteria``,
        ``ai_verifier``, ``generation_provider``/``generation_model``,
        ``force_ai_review``, ``rule_timeout_seconds``.
        """
        ctx = dict(context or {})
        answer_text = "" if answer is None else str(answer)
        reference = _evaluate_reference(task, answer_text)
        warnings: list[str] = []
        if reference.error:
            warnings.append(reference.error)

        rules, load_error = await self._load_rules(db, task, ctx)
        if load_error:
            warnings.append(load_error)

        try:
            timeout = float(ctx.get("rule_timeout_seconds", self.default_rule_timeout))
        except (TypeError, ValueError):
            timeout = self.default_rule_timeout

        outcomes: list[RuleOutcome] = []
        for rule in rules:
            outcome = check_rule(
                rule,
                answer_text,
                timeout_seconds=timeout,
                reference_answer=reference.correct_answer,
                context=ctx,
            )
            outcomes.append(outcome)
            for warning in outcome.warnings:
                warnings.append(warning)

        answer_outcomes = [item for item in outcomes if item.rule_type in CONFIRMING_RULE_TYPES]
        domain_outcomes = [item for item in outcomes if item.rule_type in CONSTRAINT_RULE_TYPES]
        criteria_outcomes = [item for item in outcomes if item.rule_type in CRITERIA_RULE_TYPES]
        programmatic = _derive_programmatic(answer_outcomes, domain_outcomes)

        # --- Level 4: независимая AI-проверка (опционально) -------------------
        ai: _AIReview | None = None
        if _should_call_ai(ctx, reference, programmatic):
            ai = await self._run_ai_review(ctx, task, answer_text, reference, outcomes, programmatic)

        events: list[dict[str, Any]] = []
        sources: list[dict[str, Any]] = []
        if reference.correct_answer is not None:
            sources.append(
                {
                    "kind": reference.method,
                    "label": (
                        "Официальный эталонный ответ задания"
                        if reference.method == "official_reference"
                        else "Эталонный ответ задания"
                    ),
                    "url": None,
                }
            )
        for outcome in outcomes:
            if outcome.rule_type == "criteria_check":
                if outcome.confirmed is not None:
                    sources.append(
                        {
                            "kind": "criteria",
                            "label": f"Критерии · {outcome.rule_code or 'criteria_check'}",
                            "url": None,
                        }
                    )
            elif outcome.confirmed is not None:
                sources.append(
                    {
                        "kind": "sympy",
                        "label": f"SymPy · {outcome.rule_code or outcome.rule_type}",
                        "url": None,
                    }
                )

        primary_answer = next((item for item in answer_outcomes if item.confirmed is True), None)
        primary_failure = next((item for item in outcomes if item.confirmed is False), None)
        ai_used = False

        is_correct = False
        confidence = 0.0
        method = "unverified"
        level: int | None = None
        requires_manual_review = False
        status = "confirmed"
        explanation = ""

        if reference.available:
            ref_ok = bool(reference.is_correct)
            if programmatic is True:
                is_correct = True
                method = "programmatic"
                level = 2
                confidence = PROGRAMMATIC_CONFIDENCE
                status = "confirmed"
                requires_manual_review = False
                explanation = (
                    primary_answer.explanation
                    if primary_answer is not None and primary_answer.explanation
                    else "Ответ подтверждён программной проверкой SymPy."
                )
                if ref_ok:
                    pass
                else:
                    warnings.append(
                        "Эталонный чекер не принял ответ, но программная проверка SymPy подтвердила его; "
                        "вердикт выставлен по программной проверке."
                    )
                    explanation = (
                        explanation.rstrip()
                        + " Эталонный чекер не принял ответ; программная проверка SymPy независимо подтвердила его."
                    )
                    events.append(
                        {
                            "event_type": "verification_conflict",
                            "severity": "medium",
                            "details": {
                                "direction": "reference_false_programmatic_true",
                                "reference_is_correct": ref_ok,
                                "programmatic_confirmed": True,
                                "reference_answer": reference.correct_answer,
                                "answer": answer_text[:300],
                                "rules": _rule_evidence(outcomes),
                            },
                        }
                    )
            elif programmatic is False:
                is_correct = ref_ok
                method = reference.method
                level = 1
                confidence = REFERENCE_CONFIDENCE
                if ref_ok:
                    status = "needs_review"
                    requires_manual_review = True
                    warnings.append(
                        "Ответ совпал с эталоном, но программная проверка SymPy его не подтвердила: "
                        "требуется ручная проверка."
                    )
                    explanation = (
                        "Ответ совпал с эталонным, но программная проверка SymPy не подтвердила его. "
                        "Требуется ручная проверка экспертом."
                    )
                    events.append(
                        {
                            "event_type": "verification_conflict",
                            "severity": "high",
                            "details": {
                                "direction": "reference_true_programmatic_false",
                                "reference_is_correct": True,
                                "programmatic_confirmed": False,
                                "reference_answer": reference.correct_answer,
                                "answer": answer_text[:300],
                                "rules": _rule_evidence(outcomes),
                            },
                        }
                    )
                else:
                    status = "confirmed"
                    requires_manual_review = False
                    explanation = (
                        "Ответ не совпал с эталонным; программная проверка SymPy также не подтвердила его."
                    )
            else:
                is_correct = ref_ok
                method = reference.method
                level = 1
                confidence = REFERENCE_CONFIDENCE
                status = "confirmed"
                requires_manual_review = False
                if ref_ok:
                    explanation = f"Ответ совпадает с эталонным ответом: «{reference.correct_answer}»."
                else:
                    explanation = (
                        "Ответ не совпадает с эталонным ответом. "
                        f"Правильный ответ: «{reference.correct_answer}»."
                    )
        elif programmatic is True:
            is_correct = True
            method = "programmatic"
            level = 2
            confidence = PROGRAMMATIC_CONFIDENCE
            status = "confirmed"
            requires_manual_review = False
            explanation = (
                primary_answer.explanation
                if primary_answer is not None and primary_answer.explanation
                else "Ответ подтверждён программной проверкой SymPy."
            )
            if reference.correct_answer is None and not reference.error:
                warnings.append("Эталонный ответ отсутствует; вердикт основан на программной проверке SymPy.")
        elif programmatic is False:
            is_correct = False
            method = "programmatic"
            level = 2
            confidence = PROGRAMMATIC_CONFIDENCE
            status = "confirmed"
            requires_manual_review = False
            explanation = (
                primary_failure.explanation
                if primary_failure is not None and primary_failure.explanation
                else "Программная проверка SymPy не подтвердила ответ."
            )
            if reference.correct_answer is None and not reference.error:
                warnings.append("Эталонный ответ отсутствует; вердикт основан на программной проверке SymPy.")
        else:
            # Нет эталона и нет однозначной программы → AI (Level 4) или unverified.
            if ai is not None and ai.available and ai.is_correct is not None:
                ai_used = True
                cap = AI_CONFIDENCE_CAP_INDEPENDENT if ai.independent else AI_CONFIDENCE_CAP_SAME_MODEL
                base_confidence = ai.confidence if ai.confidence is not None else (0.55 if ai.independent else 0.45)
                confidence = min(max(float(base_confidence), 0.0), cap)
                is_correct = bool(ai.is_correct)
                method = "ai_review"
                level = 4
                explanation = ai.explanation or (
                    "Ответ оценён независимой AI-проверкой." if ai.independent else "Ответ оценён AI."
                )
                sources.append(
                    {
                        "kind": "ai_review",
                        "label": f"AI-проверка · {ai.provider or 'unknown'} / {ai.model or 'unknown'}",
                        "url": None,
                    }
                )
                warnings.extend(ai.warnings)
                if ai.independent:
                    status = "confirmed"
                    requires_manual_review = False
                else:
                    status = "needs_review"
                    requires_manual_review = True
                    events.append(
                        {
                            "event_type": "other",
                            "severity": "medium",
                            "details": {
                                "kind": "non_independent_ai_review",
                                "provider": ai.provider,
                                "model": ai.model,
                                "generation_provider": _generation_identity(ctx)[0],
                                "generation_model": _generation_identity(ctx)[1],
                                "answer": answer_text[:300],
                            },
                        }
                    )
            else:
                # AI (если была) уже обработана/учтена в этой ветке: не дублируем
                # предупреждения и события в блоке ниже.
                ai_used = True
                invalid_ai = False
                if ai is not None and ai.invalid:
                    invalid_ai = True
                    events.append(
                        {
                            "event_type": "invalid_ai_response",
                            "severity": "medium",
                            "details": {
                                "error": ai.error,
                                "answer": answer_text[:300],
                            },
                        }
                    )
                if ai is not None:
                    warnings.extend(ai.warnings)
                is_correct = False
                method = "unverified"
                level = None
                confidence = 0.0
                status = "needs_review"
                requires_manual_review = True
                explanation = (
                    "Недостаточно независимых данных для проверки ответа; требуется ручная проверка экспертом."
                )
                warnings.append(
                    "Автоматическая проверка не дала подтверждения ответа; требуется ручная проверка."
                )
                if not invalid_ai:
                    events.append(
                        {
                            "event_type": "manual_review",
                            "severity": "medium",
                            "details": {
                                "reason": "no_independent_evidence",
                                "reference_available": False,
                                "programmatic_confirmed": programmatic,
                                "answer": answer_text[:300],
                                "rules": _rule_evidence(outcomes),
                            },
                        }
                    )

        # AI-проверка, запрошенная принудительно, но не использованная для вердикта.
        if ai is not None and not ai_used:
            if ai.available and ai.is_correct is not None:
                ai_cap = AI_CONFIDENCE_CAP_INDEPENDENT if ai.independent else AI_CONFIDENCE_CAP_SAME_MODEL
                ai_conf = min(
                    max(float(ai.confidence if ai.confidence is not None else 0.45), 0.0), ai_cap
                )
                warnings.extend(ai.warnings)
                sources.append(
                    {
                        "kind": "ai_review",
                        "label": f"AI-проверка · {ai.provider or 'unknown'} / {ai.model or 'unknown'}",
                        "url": None,
                    }
                )
                warnings.append(
                    "Дополнительная AI-оценка (не влияет на вердикт): "
                    + ("ответ верен" if ai.is_correct else "ответ неверен")
                    + f", уверенность {ai_conf:.2f}."
                )
                if not ai.independent:
                    events.append(
                        {
                            "event_type": "other",
                            "severity": "medium",
                            "details": {
                                "kind": "non_independent_ai_review",
                                "provider": ai.provider,
                                "model": ai.model,
                                "generation_provider": _generation_identity(ctx)[0],
                                "generation_model": _generation_identity(ctx)[1],
                                "answer": answer_text[:300],
                            },
                        }
                    )
            elif ai.invalid:
                events.append(
                    {
                        "event_type": "invalid_ai_response",
                        "severity": "medium",
                        "details": {"error": ai.error, "answer": answer_text[:300]},
                    }
                )
            else:
                warnings.extend(ai.warnings)

        # --- Level 3: критерии ------------------------------------------------
        criteria_dim, criteria_failed, criteria_note = _criteria_compliance(task, outcomes, ctx)
        if criteria_failed:
            if criteria_note:
                warnings.append(criteria_note)
            if not requires_manual_review:
                requires_manual_review = True
                status = "needs_review"

        # --- Ось explanation_quality -----------------------------------------
        explanation_dim = _explanation_dimension(ctx)

        warnings = _dedupe_strings(warnings)
        label = status_label_for_method(method)
        result = VerificationResultOut(
            is_correct=bool(is_correct),
            confidence=float(confidence),
            verification_method=method,  # type: ignore[arg-type]
            verification_level=level,
            reference_answer=reference.correct_answer,
            explanation=explanation or "Проверка выполнена.",
            sources=sources,
            warnings=warnings,
            status_label=label,
            dimensions=VerificationDimensions(
                answer_correctness=AnswerCorrectnessDimension(
                    is_correct=bool(is_correct),
                    confidence=float(confidence),
                    method=method,  # type: ignore[arg-type]
                    label=label,
                ),
                explanation_quality=explanation_dim,
                criteria_compliance=criteria_dim,
            ),
            requires_manual_review=bool(requires_manual_review),
        )

        view = _EngineView(result=result, status=status, events=events)
        if not persist:
            return result
        await self._persist_view(
            db,
            task,
            answer_text,
            view,
            user_id=user_id,
            attempt_id=attempt_id,
            tutor_session_id=tutor_session_id,
            tutor_message_id=tutor_message_id,
            context=ctx,
        )
        return result

    # ---------------------------------------------------------- persistence
    async def _persist_view(
        self,
        db: AsyncSession | None,
        task: Any,
        answer_text: str,
        view: _EngineView,
        *,
        user_id: Any,
        attempt_id: Any,
        tutor_session_id: Any,
        tutor_message_id: Any,
        context: dict[str, Any],
    ) -> Any | None:
        """Сохранить ``verification_results`` + обновить attempt + quality events.

        Все операции изолированы savepoint'ами и не роняют основной сценарий.
        Возвращает созданную строку или None.
        """
        result = view.result
        if db is None:
            return None
        row: Any | None = None
        extra_warnings: list[str] = []
        task_id = _task_attr(task, "id", None)
        if user_id is None:
            logger.warning("verification_results не сохранён: не передан user_id")
            return None

        try:
            from app.models.extension import VerificationResult

            new_row = VerificationResult(
                user_id=user_id,
                task_id=task_id,
                attempt_id=attempt_id,
                tutor_session_id=tutor_session_id,
                tutor_message_id=tutor_message_id,
                answer_text=answer_text[:8000],
                is_correct=result.is_correct,
                confidence=result.confidence,
                verification_method=result.verification_method,
                verification_level=result.verification_level,
                reference_answer=result.reference_answer,
                explanation=result.explanation[:8000],
                sources=[item.model_dump(mode="json") for item in result.sources],
                warnings=list(result.warnings),
                dimensions=result.dimensions.model_dump(mode="json"),
                requires_manual_review=result.requires_manual_review,
                status=view.status,
            )
            if hasattr(db, "begin_nested"):
                async with db.begin_nested():
                    db.add(new_row)
                    await db.flush()
            else:  # pragma: no cover
                db.add(new_row)
                await db.flush()
            row = new_row
        except Exception as exc:  # noqa: BLE001 - сохранение проверки не должно ломать попытку
            logger.warning(
                "Не удалось сохранить verification_results: %s: %s",
                type(exc).__name__,
                str(exc)[:200],
            )
            extra_warnings.append(
                "Не удалось сохранить результат проверки в БД; вердикт всё равно возвращён."
            )

        # Обновляем поля проверки в task_attempts (сам is_correct не меняем:
        # им управляет детерминированный чекер/агрегаты обучения).
        if attempt_id is not None:
            try:
                from app.models import TaskAttempt

                async with _nested(db):
                    attempt = await db.get(TaskAttempt, attempt_id)
                    if attempt is not None:
                        attempt.verification_method = result.verification_method
                        attempt.verification_confidence = result.confidence
                        await db.flush()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Не удалось обновить task_attempts.verification_*: %s: %s",
                    type(exc).__name__,
                    str(exc)[:200],
                )

        # События качества — best-effort (record_quality_event сам ловит ошибки).
        for event in view.events:
            details = dict(event.get("details") or {})
            details.setdefault("task_id", str(task_id) if task_id else None)
            details.setdefault("task_slug", _task_attr(task, "slug", None))
            details.setdefault("verification_result_id", str(row.id) if row is not None else None)
            details.setdefault("answer", answer_text[:300])
            await record_quality_event(
                db,
                str(event.get("event_type") or "other"),
                str(event.get("severity") or "medium"),
                user_id=user_id,
                tutor_session_id=tutor_session_id,
                tutor_message_id=tutor_message_id,
                task_id=task_id,
                provider=event.get("provider"),
                model=event.get("model"),
                prompt_version=context.get("prompt_version"),
                details=details,
            )

        if extra_warnings:
            result.warnings = _dedupe_strings([*result.warnings, *extra_warnings])
        return row

    # ------------------------------------------------------- verify_reasoning
    async def persist_message_verification(
        self,
        db: AsyncSession | None,
        task: Any,
        message: Any,
        result: VerificationResultOut,
        *,
        user_id: Any = None,
        tutor_session_id: Any = None,
        tutor_message_id: Any = None,
        context: dict[str, Any] | None = None,
    ) -> Any | None:
        """Сохранить заранее собранный ``VerificationResultOut`` для сообщения тьютора.

        Используется для подсказок/объяснений: правила заново не выполняются,
        ``attempt_id`` не привязывается. Возвращает строку ``verification_results``
        или ``None`` (нет БД/user_id/ошибка сохранения — не роняет поток).
        """
        if db is None or user_id is None:
            return None
        status = "needs_review" if result.requires_manual_review else "confirmed"
        return await self._persist_view(
            db,
            task,
            "" if message is None else str(message),
            _EngineView(result=result, status=status, events=[]),
            user_id=user_id,
            attempt_id=None,
            tutor_session_id=tutor_session_id,
            tutor_message_id=tutor_message_id,
            context=dict(context or {}),
        )

    async def link_result_to_tutor_message(
        self,
        db: AsyncSession | None,
        *,
        tutor_message_id: Any,
        attempt_id: Any = None,
        result_id: Any = None,
        tutor_session_id: Any = None,
    ) -> int:
        """Привязать уже сохранённый результат проверки ответа к сообщению тьютора.

        ``record_task_attempt`` сохраняет ``verification_results`` до создания
        сообщения, поэтому ``tutor_message_id`` там NULL. После flush сообщения
        вызовите этот helper (или передайте ``attempt_id``/``result_id``).
        Best-effort: ошибки не роняют основной поток.
        """
        if db is None or tutor_message_id is None:
            return 0
        if attempt_id is None and result_id is None:
            return 0
        try:
            from app.models.extension import VerificationResult

            statement = select(VerificationResult).where(VerificationResult.tutor_message_id.is_(None))
            if result_id is not None:
                statement = statement.where(VerificationResult.id == result_id)
            else:
                statement = statement.where(VerificationResult.attempt_id == attempt_id)
            if tutor_session_id is not None:
                statement = statement.where(VerificationResult.tutor_session_id == tutor_session_id)
            if hasattr(db, "begin_nested"):
                async with db.begin_nested():
                    rows = (await db.scalars(statement)).all()
                    for row in rows:
                        row.tutor_message_id = tutor_message_id
                    await db.flush()
            else:  # pragma: no cover
                rows = (await db.scalars(statement)).all()
                for row in rows:
                    row.tutor_message_id = tutor_message_id
                await db.flush()
            return len(rows)
        except Exception as exc:  # noqa: BLE001 - ссылка не должна ломать ответ тьютора
            logger.warning(
                "Не удалось привязать verification_results к сообщению тьютора: %s: %s",
                type(exc).__name__,
                str(exc)[:200],
            )
            return 0

    # ------------------------------------------------------- verify_reasoning
    async def verify_reasoning(
        self,
        db: AsyncSession | None,
        task: Any,
        reasoning: Any,
        *,
        user_id: Any = None,
        attempt_id: Any = None,
        tutor_session_id: Any = None,
        tutor_message_id: Any = None,
        context: dict[str, Any] | None = None,
        persist: bool = True,
    ) -> VerificationResultOut:
        """Проверить развёрнутое рассуждение по ``criteria_check``-правилам.

        Это не вердикт по итоговому ответу: оцениваются только автоматически
        проверяемые критерии. Если критериев нет или часть требует эксперта →
        ``unverified``/``needs_review``, ``requires_manual_review=True``.
        """
        ctx = dict(context or {})
        text = "" if reasoning is None else str(reasoning)
        warnings: list[str] = []
        rules, load_error = await self._load_rules(db, task, ctx)
        if load_error:
            warnings.append(load_error)
        criteria_rules = [rule for rule in rules if rule_type_of(rule) == "criteria_check"]
        outcomes: list[RuleOutcome] = []
        for rule in criteria_rules:
            outcomes.append(
                check_rule(rule, text, timeout_seconds=self.default_rule_timeout, context=ctx)
            )
            warnings.extend(outcomes[-1].warnings)

        events: list[dict[str, Any]] = []
        if not outcomes:
            is_correct = False
            method = "unverified"
            level = None
            confidence = 0.0
            status = "needs_review"
            requires_manual_review = True
            explanation = (
                "Для проверки рассуждения не заданы автоматические критерии; требуется ручная проверка экспертом."
            )
            warnings.append("Критерии проверки рассуждения не заданы.")
            events.append(
                {
                    "event_type": "manual_review",
                    "severity": "medium",
                    "details": {"reason": "no_reasoning_criteria", "answer": text[:300]},
                }
            )
            criteria_dim = CriteriaComplianceDimension(
                status="manual_review",
                criteria=_task_attr(_task_answer_row(task), "criteria", None),
                note="Автоматические критерии рассуждения не заданы.",
            )
        elif any(outcome.confirmed is False for outcome in outcomes):
            is_correct = False
            method = "rule_based"
            level = 3
            confidence = 0.90
            status = "confirmed"
            requires_manual_review = False
            explanation = " ".join(outcome.explanation for outcome in outcomes if outcome.explanation)
            criteria_dim, _, _ = _criteria_compliance(task, outcomes, ctx)
        elif all(outcome.confirmed is True for outcome in outcomes):
            is_correct = True
            method = "rule_based"
            level = 3
            confidence = 0.90
            status = "confirmed"
            requires_manual_review = False
            explanation = " ".join(outcome.explanation for outcome in outcomes if outcome.explanation)
            criteria_dim, _, _ = _criteria_compliance(task, outcomes, ctx)
        else:
            is_correct = False
            method = "unverified"
            level = None
            confidence = 0.0
            status = "needs_review"
            requires_manual_review = True
            explanation = "Часть критериев рассуждения требует ручной проверки экспертом."
            criteria_dim, _, _ = _criteria_compliance(task, outcomes, ctx)
            events.append(
                {
                    "event_type": "manual_review",
                    "severity": "medium",
                    "details": {"reason": "manual_criteria", "answer": text[:300]},
                }
            )

        warnings = _dedupe_strings(warnings)
        label = status_label_for_method(method)
        result = VerificationResultOut(
            is_correct=bool(is_correct),
            confidence=float(confidence),
            verification_method=method,  # type: ignore[arg-type]
            verification_level=level,
            reference_answer=None,
            explanation=explanation or "Проверка рассуждения выполнена.",
            sources=[
                {"kind": "criteria", "label": f"Критерии · {outcome.rule_code or 'criteria_check'}", "url": None}
                for outcome in outcomes
                if outcome.confirmed is not None
            ],
            warnings=warnings,
            status_label=label,
            dimensions=VerificationDimensions(
                answer_correctness=AnswerCorrectnessDimension(
                    is_correct=bool(is_correct),
                    confidence=float(confidence),
                    method=method,  # type: ignore[arg-type]
                    label=label,
                ),
                explanation_quality=_explanation_dimension(ctx),
                criteria_compliance=criteria_dim,
            ),
            requires_manual_review=bool(requires_manual_review),
        )
        if not persist:
            return result
        await self._persist_view(
            db,
            task,
            text,
            _EngineView(result=result, status=status, events=events),
            user_id=user_id,
            attempt_id=attempt_id,
            tutor_session_id=tutor_session_id,
            tutor_message_id=tutor_message_id,
            context=ctx,
        )
        return result


@lru_cache(maxsize=1)
def get_verification_engine() -> VerificationEngine:
    """Singleton движка (без состояния; кэш — для удобства DI)."""
    return VerificationEngine()


async def verify_task_answer(
    db: AsyncSession | None,
    task: Any,
    answer: Any,
    *,
    user_id: Any = None,
    attempt_id: Any = None,
    tutor_session_id: Any = None,
    tutor_message_id: Any = None,
    context: dict[str, Any] | None = None,
    persist: bool = True,
) -> VerificationResultOut:
    """Удобная обёртка: ``await verify_task_answer(db, task, answer, user_id=...)``."""
    return await get_verification_engine().verify_task_answer(
        db,
        task,
        answer,
        user_id=user_id,
        attempt_id=attempt_id,
        tutor_session_id=tutor_session_id,
        tutor_message_id=tutor_message_id,
        context=context,
        persist=persist,
    )


async def persist_message_verification(
    db: AsyncSession | None,
    task: Any,
    message: Any,
    result: VerificationResultOut,
    *,
    user_id: Any = None,
    tutor_session_id: Any = None,
    tutor_message_id: Any = None,
    context: dict[str, Any] | None = None,
) -> Any | None:
    """Удобная обёртка над ``VerificationEngine.persist_message_verification``."""
    return await get_verification_engine().persist_message_verification(
        db,
        task,
        message,
        result,
        user_id=user_id,
        tutor_session_id=tutor_session_id,
        tutor_message_id=tutor_message_id,
        context=context,
    )


__all__ = [
    "CONFIRMING_RULE_TYPES",
    "CONSTRAINT_RULE_TYPES",
    "CRITERIA_RULE_TYPES",
    "VerificationEngine",
    "get_verification_engine",
    "persist_message_verification",
    "verify_task_answer",
    "with_explanation_quality",
]
