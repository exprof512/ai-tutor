"""Pure domain algorithms for ЭкзамТьютор.

Lightweight, framework-free helpers: answer checking, adaptive diagnostic
selection, mastery/readiness scoring and study-plan drafting.  Nothing in this
package imports ORM models, database sessions, FastAPI or network clients.
"""
from __future__ import annotations

from .answers import (
    CheckResult,
    display_answer,
    evaluate_answer,
    normalize_answer,
)
from .diagnostics import (
    TaskCandidate,
    confidence_level,
    diagnostic_readiness,
    initial_ability,
    normalized_ability,
    select_next_task,
    update_ability,
)
from .planner import (
    PlanItemDraft,
    PlanTopicInput,
    build_plan_items,
    plan_signature,
    select_plan_topics,
)
from .scoring import (
    DISCLAIMER,
    MIN_ATTEMPTS,
    MIN_TOPICS,
    DynamicsPoint,
    MasteryEvidence,
    MasterySnapshot,
    ReadinessResult,
    accuracy_percent,
    build_dynamics,
    compute_mastery,
    compute_readiness,
    compute_streak,
    statement_preview,
    status_for_mastery,
)

__all__ = [
    # answers
    "CheckResult",
    "normalize_answer",
    "evaluate_answer",
    "display_answer",
    # diagnostics
    "TaskCandidate",
    "initial_ability",
    "update_ability",
    "normalized_ability",
    "select_next_task",
    "diagnostic_readiness",
    "confidence_level",
    # scoring
    "MIN_ATTEMPTS",
    "MIN_TOPICS",
    "DISCLAIMER",
    "MasteryEvidence",
    "MasterySnapshot",
    "compute_mastery",
    "status_for_mastery",
    "accuracy_percent",
    "compute_streak",
    "DynamicsPoint",
    "build_dynamics",
    "statement_preview",
    "ReadinessResult",
    "compute_readiness",
    # planner
    "PlanTopicInput",
    "PlanItemDraft",
    "select_plan_topics",
    "build_plan_items",
    "plan_signature",
]
