"""Pydantic-схемы Verification Engine (docs/EXTENSION_SPEC.md §2.6).

Стандартизованный объект ``VerificationResultOut`` — единый контракт для
``AttemptResult.verification``, ``TutorMessageOut.verification`` и админки.
Три оси не смешиваются:

* ``answer_correctness`` — вердикт по ответу (эталон / SymPy / AI / эксперт);
* ``explanation_quality`` — происхождение и подтверждённость объяснения;
* ``criteria_compliance`` — соблюдение критериев оформления/решения.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

VerificationMethod = Literal[
    "official_reference",
    "reference_answer",
    "programmatic",
    "rule_based",
    "rag_source",
    "ai_review",
    "manual_review",
    "unverified",
]

ExplanationStatus = Literal[
    "verified_by_reference",
    "ai_generated",
    "not_assessed",
    "manual_review",
]

CriteriaStatus = Literal["not_applicable", "matches", "manual_review"]

VERIFICATION_METHODS: tuple[str, ...] = (
    "official_reference",
    "reference_answer",
    "programmatic",
    "rule_based",
    "rag_source",
    "ai_review",
    "manual_review",
    "unverified",
)

EXPLANATION_STATUSES: tuple[str, ...] = (
    "verified_by_reference",
    "ai_generated",
    "not_assessed",
    "manual_review",
)

CRITERIA_STATUSES: tuple[str, ...] = ("not_applicable", "matches", "manual_review")

# Точные русские подписи из ТЗ (§2.6). Не менять формулировки без согласования.
STATUS_LABELS: dict[str, str] = {
    "official_reference": "Проверено по эталонному ответу",
    "reference_answer": "Проверено по эталонному ответу",
    "programmatic": "Проверено программно",
    "rule_based": "Подтверждено учебным источником",
    "rag_source": "Подтверждено учебным источником",
    "ai_review": "Оценено ИИ",
    "manual_review": "Проверено экспертом",
    "unverified": "Требует дополнительной проверки",
}

# Верхняя граница уверенности для AI-оценки: AI никогда не «100% проверено».
AI_CONFIDENCE_CAP_INDEPENDENT = 0.60
AI_CONFIDENCE_CAP_SAME_MODEL = 0.55
PROGRAMMATIC_CONFIDENCE = 0.97
REFERENCE_CONFIDENCE = 0.95
CURATED_EXPLANATION_CONFIDENCE = 0.90
AI_EXPLANATION_CONFIDENCE = 0.35


def status_label_for_method(method: str) -> str:
    """Русская подпись статуса по методу проверки (fallback — «Требует…»)."""
    return STATUS_LABELS.get(method, STATUS_LABELS["unverified"])


class AnswerCorrectnessDimension(BaseModel):
    """Ось «верен ли ответ»."""

    model_config = ConfigDict(extra="forbid")

    is_correct: bool
    confidence: float = Field(ge=0.0, le=1.0)
    method: VerificationMethod
    label: str


class ExplanationQualityDimension(BaseModel):
    """Ось «подтверждено ли объяснение» (никогда не обязана быть 1.0)."""

    model_config = ConfigDict(extra="forbid")

    status: ExplanationStatus
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    method: str | None = None
    note: str | None = None

    @field_validator("confidence")
    @classmethod
    def _cap_ai_confidence(cls, value: float | None, info: Any) -> float | None:
        # Защита от случайного overclaim: AI-объяснение не может быть 1.0.
        status = (info.data or {}).get("status")
        if value is not None and status == "ai_generated":
            return min(value, AI_CONFIDENCE_CAP_INDEPENDENT)
        if value is not None and status == "verified_by_reference":
            return min(value, CURATED_EXPLANATION_CONFIDENCE)
        return value


class CriteriaComplianceDimension(BaseModel):
    """Ось «соблюдены ли критерии» (для развёрнутых ответов — часто manual_review)."""

    model_config = ConfigDict(extra="forbid")

    status: CriteriaStatus
    criteria: Any | None = None
    note: str | None = None


class VerificationDimensions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer_correctness: AnswerCorrectnessDimension
    explanation_quality: ExplanationQualityDimension
    criteria_compliance: CriteriaComplianceDimension


class VerificationSourceOut(BaseModel):
    """Источник/основание проверки (для UI и аудита)."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=500)
    url: str | None = None


class VerificationResultOut(BaseModel):
    """Стандартизованный результат проверки (см. §2.6)."""

    model_config = ConfigDict(extra="forbid")

    is_correct: bool
    confidence: float = Field(ge=0.0, le=1.0)
    verification_method: VerificationMethod
    verification_level: int | None = Field(default=None, ge=1, le=5)
    reference_answer: str | None = None
    explanation: str = ""
    sources: list[VerificationSourceOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    status_label: str
    dimensions: VerificationDimensions
    requires_manual_review: bool = False

    def to_dict(self) -> dict[str, Any]:
        """JSON-безопасный dict для JSONB-полей (``verification`` в ответах API)."""
        return self.model_dump(mode="json")

    @field_validator("warnings", mode="before")
    @classmethod
    def _coerce_warnings(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        return [str(item) for item in value]

    @field_validator("sources", mode="before")
    @classmethod
    def _coerce_sources(cls, value: Any) -> Any:
        if value is None:
            return []
        return value


__all__ = [
    "AI_CONFIDENCE_CAP_INDEPENDENT",
    "AI_CONFIDENCE_CAP_SAME_MODEL",
    "AI_EXPLANATION_CONFIDENCE",
    "AnswerCorrectnessDimension",
    "CRITERIA_STATUSES",
    "CriteriaComplianceDimension",
    "CriteriaStatus",
    "CURATED_EXPLANATION_CONFIDENCE",
    "EXPLANATION_STATUSES",
    "ExplanationQualityDimension",
    "ExplanationStatus",
    "PROGRAMMATIC_CONFIDENCE",
    "REFERENCE_CONFIDENCE",
    "STATUS_LABELS",
    "VerificationDimensions",
    "VerificationMethod",
    "VerificationResultOut",
    "VerificationSourceOut",
    "VERIFICATION_METHODS",
    "status_label_for_method",
]
