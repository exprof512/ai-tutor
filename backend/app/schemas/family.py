"""Pydantic-схемы семейного доступа (родитель ↔ ученик), Extension v2.

Контракт: ``docs/EXTENSION_SPEC.md`` §2.1, §3.

Ключевые договорённости по формам ответов:

* ``POST /family/link-requests`` → 201 :class:`FamilyLinkOut`;
* ``GET /family/links`` → :class:`FamilyLinksOut` (``links`` + ``pending_requests``);
* ``GET /family/link-requests`` → :class:`FamilyLinkRequestsOut` (``items``);
* ``POST /family/link-requests/{id}/respond`` → 200 :class:`FamilyLinkOut`;
* ``PATCH /family/links/{id}/permissions`` → 200 :class:`FamilyLinkOut`;
* ``DELETE /family/links/{id}`` → 204 без тела;
* ``GET /family/children`` → :class:`FamilyChildrenOut`;
* ``GET /family/children/{id}/overview`` → :class:`FamilyChildOverview`;
* ``.../progress`` → :class:`FamilyChildProgressOut` (ProgressOut + ``skills``);
* ``.../diagnostics`` → :class:`FamilyChildDiagnosticsOut`;
* ``.../diagnostics/{session_id}`` → :class:`DiagnosticResult` (существующая схема);
* ``.../plan`` → :class:`StudyPlanOut` (существующая схема) либо 404 ``plan_not_found``;
* ``.../history`` → :class:`HistoryListOut`; ``.../history/{type}/{id}`` → :class:`HistoryDetailOut`;
* ``.../mistakes`` → :class:`MistakeListOut`;
* ``.../report`` → :class:`FamilyReportOut`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.schemas.history import MistakeOut
from app.schemas.progress import (
    DynamicsPoint,
    ExamReadiness,
    PlanProgress,
    ProgressOut,
    ProgressSummary,
    ProgressTopic,
)
from app.schemas.study_plan import StudyPlanOut
from app.schemas.users import UserProfileOut

PERMISSION_FIELDS: tuple[str, ...] = (
    "view_progress",
    "view_diagnostics",
    "view_plan",
    "view_tutor_history",
    "view_statistics",
    "receive_notifications",
)

LinkDirection = Literal["outgoing", "incoming"]
LinkStatus = Literal["pending_student", "active", "rejected", "revoked"]


# ---------------------------------------------------------------------------
# Пользователь / разрешения
# ---------------------------------------------------------------------------
class FamilyUserBrief(BaseModel):
    """Краткая карточка участника связи (без лишних ПДн)."""

    id: UUID
    display_name: str
    email: str
    role: str


class PermissionsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    view_progress: bool = True
    view_diagnostics: bool = True
    view_plan: bool = True
    view_tutor_history: bool = True
    view_statistics: bool = True
    receive_notifications: bool = True


class FamilyLinkEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    actor_user_id: UUID | None = None
    event: str
    details: dict[str, Any] | None = None
    created_at: datetime


class FamilyLinkOut(BaseModel):
    id: UUID
    parent_user_id: UUID
    student_user_id: UUID
    family_group_id: UUID | None = None
    status: LinkStatus
    share_history: bool = True
    permissions: PermissionsOut
    parent: FamilyUserBrief
    student: FamilyUserBrief
    counterpart: FamilyUserBrief
    counterpart_role: str
    my_role: str
    direction: LinkDirection
    requested_at: datetime
    accepted_at: datetime | None = None
    rejected_at: datetime | None = None
    revoked_at: datetime | None = None
    revoked_by_user_id: UUID | None = None
    parent_consent_accepted_at: datetime | None = None
    parent_consent_version: str | None = None
    student_consent_accepted_at: datetime | None = None
    student_consent_version: str | None = None
    created_at: datetime
    updated_at: datetime | None = None
    events: list[FamilyLinkEventOut] = Field(default_factory=list)


class FamilyLinksOut(BaseModel):
    links: list[FamilyLinkOut] = Field(default_factory=list)
    # Алиас links для единообразия с остальными списками API.
    items: list[FamilyLinkOut] = Field(default_factory=list)
    pending_requests: list[FamilyLinkOut] = Field(default_factory=list)
    active_count: int = 0
    pending_count: int = 0
    generated_at: datetime | None = None


class FamilyLinkRequestsOut(BaseModel):
    items: list[FamilyLinkOut] = Field(default_factory=list)
    total: int = 0
    generated_at: datetime | None = None


# ---------------------------------------------------------------------------
# Запросы
# ---------------------------------------------------------------------------
class LinkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_email: EmailStr
    share_history: bool = True

    @field_validator("student_email", mode="before")
    @classmethod
    def _normalize_email(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value


class LinkRespondRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accept: bool
    share_history: bool | None = None


class PermissionsUpdateRequest(BaseModel):
    """PATCH /family/links/{id}/permissions — меняются только переданные поля."""

    model_config = ConfigDict(extra="forbid")

    view_progress: bool | None = None
    view_diagnostics: bool | None = None
    view_plan: bool | None = None
    view_tutor_history: bool | None = None
    view_statistics: bool | None = None
    receive_notifications: bool | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> "PermissionsUpdateRequest":
        if all(getattr(self, name) is None for name in PERMISSION_FIELDS):
            raise ValueError(
                "Укажите хотя бы одно разрешение: view_progress, view_diagnostics, "
                "view_plan, view_tutor_history, view_statistics, receive_notifications."
            )
        return self

    def changes(self) -> dict[str, bool]:
        return {
            name: getattr(self, name)
            for name in PERMISSION_FIELDS
            if getattr(self, name) is not None
        }


# ---------------------------------------------------------------------------
# Дети / сводки
# ---------------------------------------------------------------------------
class LastActivityOut(BaseModel):
    at: datetime
    activity_type: str
    id: UUID | None = None
    title: str | None = None
    result: str | None = None


class DiagnosticSessionSummary(BaseModel):
    """Краткая карточка диагностики (для списка/overview/report)."""

    id: UUID
    session_id: UUID | None = None
    exam_type: str | None = None
    subject_code: str | None = None
    status: str | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    total_questions: int | None = None
    answered_count: int | None = None
    correct_count: int | None = None
    time_limit_seconds: int | None = None
    ability_estimate: float | None = None
    readiness_percent: int | None = None
    readiness_level: str | None = None
    overall_level: str | None = None
    confidence: str | None = None
    confidence_score: float | None = None
    stop_reason: str | None = None
    summary: str | None = None
    plan_id: UUID | None = None
    critical_gaps: list[Any] = Field(default_factory=list)
    weaknesses: list[Any] = Field(default_factory=list)
    strengths: list[Any] = Field(default_factory=list)


class FamilyChildSummary(BaseModel):
    link_id: UUID
    student: FamilyUserBrief
    accepted_at: datetime | None = None
    linked_at: datetime | None = None
    share_history: bool = True
    permissions: PermissionsOut

    summary: ProgressSummary | None = None
    readiness: ExamReadiness | None = None
    weak_topics: list[ProgressTopic] = Field(default_factory=list)
    last_activity: LastActivityOut | None = None
    plan_progress: PlanProgress | None = None
    unread_notifications: int = 0
    # True, если часть данных скрыта из-за permissions (view_progress=false).
    restricted: bool = False


class FamilyChildrenOut(BaseModel):
    items: list[FamilyChildSummary] = Field(default_factory=list)
    # Алиас items (маршрут /family/children).
    children: list[FamilyChildSummary] = Field(default_factory=list)
    pending_requests: list[FamilyLinkOut] = Field(default_factory=list)
    pending_requests_count: int = 0
    unread_notifications_total: int = 0
    generated_at: datetime


class FamilyChildOverview(BaseModel):
    student: FamilyUserBrief
    link_id: UUID
    accepted_at: datetime | None = None
    permissions: PermissionsOut

    profile: UserProfileOut | None = None
    goal: UserProfileOut | None = None
    progress: ProgressOut | None = None
    summary: ProgressSummary | None = None
    readiness: ExamReadiness | None = None
    weak_topics: list[ProgressTopic] = Field(default_factory=list)

    latest_diagnostic: DiagnosticSessionSummary | None = None
    plan: StudyPlanOut | None = None
    plan_progress: PlanProgress | None = None
    mistakes: list[MistakeOut] = Field(default_factory=list)
    mistakes_count: int = 0
    open_mistakes_count: int = 0
    statistics: dict[str, Any] | None = None
    skills: list[Any] | None = None

    unread_notifications: int = 0
    generated_at: datetime


class FamilyChildProgressOut(ProgressOut):
    """``GET /family/children/{id}/progress`` — существующий ProgressOut + skills."""

    skills: list[Any] | None = None
    student: FamilyUserBrief | None = None
    permissions: PermissionsOut | None = None
    generated_at: datetime | None = None


class FamilyChildDiagnosticsOut(BaseModel):
    items: list[DiagnosticSessionSummary] = Field(default_factory=list)
    total: int = 0
    generated_at: datetime | None = None


class ActivityDayOut(BaseModel):
    date: date
    attempts: int = 0
    correct: int = 0
    accuracy_percent: float = 0.0
    study_minutes: int = 0
    tutor_sessions: int = 0
    diagnostic_answers: int = 0
    total_events: int = 0


class PeriodStatsOut(BaseModel):
    date_from: date | None = None
    date_to: date | None = None
    attempts: int = 0
    correct: int = 0
    accuracy_percent: float = 0.0
    study_minutes: int = 0
    tasks_solved: int = 0
    tutor_sessions: int = 0
    tutor_solved: int = 0
    diagnostics: int = 0


class ReportComparisonOut(BaseModel):
    current: PeriodStatsOut
    previous: PeriodStatsOut
    deltas: dict[str, float] = Field(default_factory=dict)


class FamilyReportOut(BaseModel):
    """``GET /family/children/{id}/report?days=30``."""

    student: FamilyUserBrief
    link_id: UUID
    generated_at: datetime
    days: int
    period_start: date
    period_end: date
    extended: bool = False
    plan_code: str = "free"
    permissions: PermissionsOut

    summary: ProgressSummary
    readiness: ExamReadiness
    weak_topics: list[ProgressTopic] = Field(default_factory=list)
    critical_gaps: list[Any] = Field(default_factory=list)
    activity_by_day: list[ActivityDayOut] = Field(default_factory=list)
    plan_progress: PlanProgress = Field(default_factory=PlanProgress)
    diagnostic_summary: DiagnosticSessionSummary | None = None
    recommendations: list[str] = Field(default_factory=list)

    # Расширенная часть (FAMILY, feature family_reports): сравнение/динамика.
    comparison: ReportComparisonOut | None = None
    dynamics: list[DynamicsPoint] | None = None
    skills: list[Any] | None = None


__all__ = [
    "ActivityDayOut",
    "DiagnosticSessionSummary",
    "FamilyChildDiagnosticsOut",
    "FamilyChildOverview",
    "FamilyChildProgressOut",
    "FamilyChildSummary",
    "FamilyChildrenOut",
    "FamilyLinkEventOut",
    "FamilyLinkOut",
    "FamilyLinkRequestsOut",
    "FamilyLinksOut",
    "FamilyReportOut",
    "FamilyUserBrief",
    "LastActivityOut",
    "LinkCreateRequest",
    "LinkDirection",
    "LinkRespondRequest",
    "LinkStatus",
    "PERMISSION_FIELDS",
    "PeriodStatsOut",
    "PermissionsOut",
    "PermissionsUpdateRequest",
    "ReportComparisonOut",
]
