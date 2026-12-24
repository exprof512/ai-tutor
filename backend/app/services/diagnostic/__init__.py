"""Адаптивный диагностический движок ЭкзамТьютор (skill graph + Bayesian/Elo).

Компоненты:
* :mod:`skill_graph` — загрузка/кэш графа навыков и алгоритмы зависимостей;
* :mod:`selection` — ``QuestionSelectionEngine`` (адаптивный выбор задания);
* :mod:`evaluator` — обёртка детерминированной проверки ответа без утечки эталона;
* :mod:`estimator` — ``KnowledgeEstimator``: ability + mastery + калибровки,
  ``record_skill_evidence``, early-stop;
* :mod:`report` — ``DiagnosticReportGenerator`` (legacy + v2 поля результата);
* :mod:`planner` — ``build_plan_from_diagnostic`` (через существующий planner).
"""

from app.services.diagnostic.estimator import (
    EARLY_STOP_MEAN_CONFIDENCE,
    EARLY_STOP_MIN_ANSWERS,
    EARLY_STOP_MIN_SKILLS,
    EvidenceOutcome,
    KnowledgeEstimator,
    early_stop_reason,
    evidence_weight,
    record_skill_evidence,
)
from app.services.diagnostic.evaluator import (
    Evaluation,
    check_answer,
    evaluate_diagnostic_answer,
)
from app.services.diagnostic.planner import build_plan_from_diagnostic
from app.services.diagnostic.report import DiagnosticReportGenerator, ReportContext
from app.services.diagnostic.selection import (
    Calibration,
    LastAnswer,
    QuestionSelectionEngine,
    SelectionCandidate,
    SelectionContext,
    SelectionResult,
    SkillState,
)
from app.services.diagnostic.skill_graph import (
    SkillGraph,
    SkillNodeData,
    invalidate_skill_graph_cache,
    load_skill_graph,
    validate_skill_graph_content,
)

__all__ = [
    "Calibration",
    "DiagnosticReportGenerator",
    "EARLY_STOP_MEAN_CONFIDENCE",
    "EARLY_STOP_MIN_ANSWERS",
    "EARLY_STOP_MIN_SKILLS",
    "Evaluation",
    "EvidenceOutcome",
    "KnowledgeEstimator",
    "LastAnswer",
    "QuestionSelectionEngine",
    "ReportContext",
    "SelectionCandidate",
    "SelectionContext",
    "SelectionResult",
    "SkillGraph",
    "SkillNodeData",
    "SkillState",
    "build_plan_from_diagnostic",
    "check_answer",
    "early_stop_reason",
    "evaluate_diagnostic_answer",
    "evidence_weight",
    "invalidate_skill_graph_cache",
    "load_skill_graph",
    "record_skill_evidence",
    "validate_skill_graph_content",
]
