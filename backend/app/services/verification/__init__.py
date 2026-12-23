"""Verification Engine: безопасная программная проверка (SymPy), правила,
объяснения и контроль качества AI-ответов (docs/EXTENSION_SPEC.md §2.6).

Публичный API:
    VerificationEngine().verify_task_answer(db, task, answer, ...)
    verify_task_answer(...)  — удобная обёртка над движком
    build_message_verification / curated_message_verification /
    ai_message_verification — verification для сообщений тьютора
    record_quality_event / apply_manual_review — контроль качества
"""

from __future__ import annotations

from app.schemas.verification import (
    STATUS_LABELS,
    VerificationDimensions,
    VerificationResultOut,
    status_label_for_method,
)
from app.services.verification.engine import (
    VerificationEngine,
    get_verification_engine,
    persist_message_verification,
    verify_task_answer,
)
from app.services.verification.explanation import (
    ai_message_verification,
    build_message_verification,
    curated_message_verification,
    explanation_quality_for,
    with_explanation_quality,
    with_explanation_quality_dict,
)
from app.services.verification.quality import (
    apply_manual_review,
    record_quality_event,
)
from app.services.verification.sympy_checker import (
    ExpressionError,
    RuleOutcome,
    check_rule,
    parse_root_set,
    parse_student_expression,
)

__all__ = [
    "ExpressionError",
    "RuleOutcome",
    "STATUS_LABELS",
    "VerificationDimensions",
    "VerificationEngine",
    "VerificationResultOut",
    "ai_message_verification",
    "apply_manual_review",
    "build_message_verification",
    "check_rule",
    "curated_message_verification",
    "explanation_quality_for",
    "get_verification_engine",
    "parse_root_set",
    "parse_student_expression",
    "persist_message_verification",
    "record_quality_event",
    "status_label_for_method",
    "verify_task_answer",
    "with_explanation_quality",
    "with_explanation_quality_dict",
]
