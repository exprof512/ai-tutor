"""Генератор результата диагностики (DiagnosticReportGenerator).

Собирает:
* существующие поля ``DiagnosticResult`` (topics/strengths/weaknesses/gaps/
  readiness_*/confidence/basis/summary) — совместимость с Android и API;
* новые поля v2: ``overall_level``, ``critical_gaps``, ``skills``,
  ``recommended_topic_order``, ``recommended_sessions_per_week``,
  ``stop_reason``, ``confidence_label``, ``readiness``.

Важно:
* **не прогнозирует экзаменационный балл** — только индикатор готовности по
  текущим данным (``diagnostic_readiness``);
* при малом числе ответов (< 5) readiness помечается ``insufficient_data``
  (percent/level = None), а fallback-«сильные темы» не выдумываются;
* ``critical_gaps`` — навыки с ``mastery < weak`` и ``confidence > 0.2`` плюс
  неосвоенные (неоценённые) обязательные prerequisite-навыки слабых навыков;
* знания по темам материализуются существующим ``recompute_knowledge_for_exam``,
  поэтому planner/progress продолжают работать.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import DiagnosticAnswer, KnowledgeMap, Task, Topic
from app.schemas.diagnostics import (
    DiagnosticCriticalGap,
    DiagnosticGap,
    DiagnosticReadiness,
    DiagnosticResult,
    DiagnosticSkillResult,
    DiagnosticTopicResult,
    RecommendedTopic,
)
from app.services.diagnostic.estimator import (
    SkillState,
    assessed_skill_confidences,
    load_skill_states,
    mean_confidence,
    skill_status,
)
from app.services.diagnostic.skill_graph import SkillGraph, SkillNodeData, load_skill_graph
from app.services.domain.diagnostics import (
    confidence_level,
    diagnostic_readiness,
    normalized_ability,
)

#: Минимум ответов, при котором readiness считается доступным (иначе insufficient_data).
MIN_READINESS_ANSWERS = 5
#: Порог «сильной» темы для fallback-логики strengths (как в прежнем сервисе).
STRENGTH_FALLBACK_MASTERY = 0.6
DEFAULT_WEAK_MASTERY = 0.45
DEFAULT_STRONG_MASTERY = 0.75

CONFIDENCE_LABELS: dict[str, str] = {
    "low": "низкая",
    "medium": "средняя",
    "high": "высокая",
}
CONFIDENCE_LABEL_BY_LEVEL = CONFIDENCE_LABELS

RECOMMENDED_SESSIONS_MIN = 2
RECOMMENDED_SESSIONS_MAX = 5


# ---------------------------------------------------------------------------
# Тексты
# ---------------------------------------------------------------------------
def fallback_summary(
    *,
    correct_count: int,
    answered_count: int,
    strengths: list[DiagnosticTopicResult],
    weaknesses: list[DiagnosticTopicResult],
    critical_gaps: list[DiagnosticCriticalGap] | None = None,
    insufficient_data: bool = False,
) -> str:
    """Детерминированное резюме (используется, если AI недоступен)."""
    if answered_count <= 0:
        return (
            "Диагностика завершена без ответов: данных для выводов пока недостаточно. "
            "Пройдите диагностику заново, когда будете готовы, — это займёт до 15 минут. "
            "Индивидуальный план подготовки сохранён и будет обновляться после попыток."
        )
    sentences = [f"Диагностика завершена: верных ответов {correct_count} из {answered_count}."]
    if strengths:
        names = ", ".join(f"«{item.title}»" for item in strengths[:3])
        sentences.append(f"Уверенно освоены темы: {names}.")
    if weaknesses:
        names = ", ".join(f"«{item.title}»" for item in weaknesses[:3])
        sentences.append(f"Требуют внимания: {names}.")
    elif strengths:
        sentences.append("Явных пробелов по итогам диагностики не выявлено.")
    else:
        sentences.append("Пока рано говорить о сильных и слабых темах — данных мало.")
    if critical_gaps:
        names = ", ".join(f"«{item.title}»" for item in critical_gaps[:3])
        sentences.append(f"В первую очередь стоит подтянуть навыки: {names}.")
    if insufficient_data:
        sentences.append(
            "Ответов пока мало, поэтому выводы предварительные — ориентируйтесь на уровень "
            "уверенности и продолжайте практику."
        )
    sentences.append(
        "Индивидуальный план подготовки уже составлен и будет обновляться после каждой попытки."
    )
    return " ".join(sentences)


def _diagnostic_basis(
    correct_count: int,
    answered_count: int,
    strengths: list[DiagnosticTopicResult],
    weaknesses: list[DiagnosticTopicResult],
) -> str:
    strong = ", ".join(item.title for item in strengths[:3]) if strengths else "не выявлены"
    weak = ", ".join(item.title for item in weaknesses[:3]) if weaknesses else "не выявлены"
    return (
        f"{correct_count} из {answered_count} ответов верны; "
        f"сильные темы: {strong}; зоны роста: {weak}."
    )


def _topic_recommendation(title: str) -> str:
    return (
        f"Повторите теорию по теме «{title}» и разберите 2–3 задания с проверкой решения. "
        "Вернитесь к этой теме в плане и отметьте результат после попыток."
    )


def _skill_recommendation(title: str) -> str:
    return (
        f"Повторите теорию по навыку «{title}» и разберите 2–3 задания с проверкой решения. "
        "После каждого задания фиксируйте, где именно возникла ошибка."
    )


def _prerequisite_recommendation(title: str, dependents: list[str]) -> str:
    need = ", ".join(f"«{name}»" for name in dependents[:2]) if dependents else "зависимых заданий"
    return (
        f"Навык «{title}» ещё не проверялся, но он необходим для: {need}. "
        "Начните с короткой теории и 2–3 базовых заданий, затем вернитесь к зависимой теме."
    )


# ---------------------------------------------------------------------------
# Контекст отчёта
# ---------------------------------------------------------------------------
@dataclass
class ReportContext:
    """Всё, что нужно для сборки DiagnosticResult (без AI/плана)."""

    exam_type: str
    subject_code: str
    answered_count: int
    correct_count: int
    ability_theta: float
    ability_estimate: float
    readiness_percent: int
    readiness_level: str
    readiness_status: str
    overall_level: str
    confidence: str
    confidence_label: str
    skill_confidence: float
    stop_reason: str
    basis: str
    topic_results: list[DiagnosticTopicResult] = field(default_factory=list)
    strengths: list[DiagnosticTopicResult] = field(default_factory=list)
    weaknesses: list[DiagnosticTopicResult] = field(default_factory=list)
    gaps: list[DiagnosticGap] = field(default_factory=list)
    critical_gaps: list[DiagnosticCriticalGap] = field(default_factory=list)
    skills: list[DiagnosticSkillResult] = field(default_factory=list)
    recommended_topic_order: list[RecommendedTopic] = field(default_factory=list)
    recommended_sessions_per_week: int = 3
    skill_states: dict[str, SkillState] = field(default_factory=dict)
    insufficient_data: bool = False

    @property
    def readiness(self) -> DiagnosticReadiness:
        if self.insufficient_data:
            return DiagnosticReadiness(
                status="insufficient_data",
                percent=None,
                level=None,
                confidence=self.confidence,
            )
        return DiagnosticReadiness(
            status="available",
            percent=self.readiness_percent,
            level=self.readiness_level,
            confidence=self.confidence,
        )

    def summary_payload(self) -> dict[str, Any]:
        """Контекст для AI-резюме (совместим с прежним generate_diagnostic_summary)."""
        assessed_skills = [s for s in self.skills if s.attempts > 0]
        return {
            "exam_type": self.exam_type,
            "subject_code": self.subject_code,
            "correct_count": self.correct_count,
            "answered_count": self.answered_count,
            "ability_estimate": self.ability_estimate,
            "readiness_percent": self.readiness_percent,
            "readiness_level": self.readiness_level,
            "overall_level": self.overall_level,
            "confidence_label": self.confidence_label,
            "stop_reason": self.stop_reason,
            "strengths": [{"title": item.title, "mastery": item.mastery} for item in self.strengths],
            "weaknesses": [{"title": item.title, "mastery": item.mastery} for item in self.weaknesses],
            "gaps": [
                {"title": item.title, "error_types": list(item.error_types)}
                for item in self.gaps
            ],
            "critical_gaps": [
                {
                    "title": item.title,
                    "mastery": item.mastery,
                    "recommendation": item.recommendation,
                }
                for item in self.critical_gaps
            ],
            "skills": [
                {
                    "title": item.title,
                    "mastery": item.mastery,
                    "status": item.status,
                }
                for item in sorted(assessed_skills, key=lambda s: (s.mastery, s.skill_code))
            ],
            "recommended_topic_order": [
                {"title": item.title, "priority": item.priority}
                for item in self.recommended_topic_order[:5]
            ],
            "basis": self.basis,
        }


# ---------------------------------------------------------------------------
# Генератор
# ---------------------------------------------------------------------------
class DiagnosticReportGenerator:
    """Собирает итоговый DiagnosticResult по завершённой сессии."""

    def __init__(self, graph: SkillGraph | None = None) -> None:
        self.graph = graph

    # -- подготовка --------------------------------------------------------
    async def prepare(
        self,
        db: AsyncSession,
        session: Any,
        *,
        stop_reason: str | None = None,
        skill_states: Mapping[str, SkillState] | None = None,
    ) -> ReportContext:
        """Пересчитать knowledge_map и собрать ReportContext.

        Ожидает, что сессия уже помечена ``completed`` (иначе последняя
        завершённая диагностика для knowledge_map не включит её ответы).
        """
        from app.services.learning import recompute_knowledge_for_exam

        user_id = session.user_id
        exam_type = session.exam_type
        subject_code = session.subject_code

        graph = self.graph
        if graph is None:
            graph = await load_skill_graph(
                db, exam_type=exam_type, subject_code=subject_code
            )

        # 1) knowledge_map (тема-уровень) — существующий сервис mastery.
        await recompute_knowledge_for_exam(db, user_id, exam_type, subject_code)

        topics = list(
            (
                await db.scalars(
                    select(Topic)
                    .where(Topic.exam_type == exam_type, Topic.subject_code == subject_code)
                    .order_by(Topic.order_index.asc(), Topic.id.asc())
                )
            ).all()
        )
        knowledge_rows = (
            await db.scalars(select(KnowledgeMap).where(KnowledgeMap.user_id == user_id))
        ).all()
        knowledge = {int(row.topic_id): row for row in knowledge_rows}

        topic_results: list[DiagnosticTopicResult] = []
        for topic in topics:
            row = knowledge.get(int(topic.id))
            if row is not None and int(row.attempts or 0) > 0:
                topic_results.append(
                    DiagnosticTopicResult(
                        topic_id=topic.id,
                        title=topic.title,
                        mastery=float(row.mastery or 0.0),
                        confidence=float(row.confidence or 0.0),
                        attempts=int(row.attempts or 0),
                        correct=int(row.correct or 0),
                        status=row.status or "not_assessed",
                    )
                )
            else:
                topic_results.append(
                    DiagnosticTopicResult(
                        topic_id=topic.id,
                        title=topic.title,
                        mastery=0.0,
                        confidence=0.0,
                        attempts=0,
                        correct=0,
                        status="not_assessed",
                    )
                )

        # 2) ошибки по темам (для legacy-поля gaps).
        answers = (
            await db.scalars(
                select(DiagnosticAnswer)
                .where(DiagnosticAnswer.session_id == session.id)
                .order_by(DiagnosticAnswer.position.asc())
            )
        ).all()
        task_ids = {answer.task_id for answer in answers}
        task_topic: dict[uuid.UUID, int] = {}
        if task_ids:
            task_rows = (await db.scalars(select(Task).where(Task.id.in_(task_ids)))).all()
            task_topic = {task.id: task.topic_id for task in task_rows}
        errors_by_topic: dict[int, set[str]] = {}
        for answer in answers:
            if answer.is_correct:
                continue
            topic_id = task_topic.get(answer.task_id)
            if topic_id is not None:
                errors_by_topic.setdefault(int(topic_id), set()).add(
                    answer.error_type or "unknown"
                )

        # 3) strengths / weaknesses (как раньше, по темам).
        strengths = sorted(
            [item for item in topic_results if item.status == "strong"],
            key=lambda item: (-item.mastery, item.topic_id),
        )
        if not strengths:
            # Fallback: при короткой диагностике mastery обычно ниже 0.75, но
            # 10/10 не должно давать «сильные темы не выявлены».
            # Fallback применяется только при достаточном числе ответов (>= 5),
            # чтобы не заявлять о сильных темах по 1–2 ответам.
            if int(session.answered_count or 0) >= MIN_READINESS_ANSWERS:
                strengths = sorted(
                    [
                        item
                        for item in topic_results
                        if item.status == "developing"
                        and item.mastery >= STRENGTH_FALLBACK_MASTERY
                    ],
                    key=lambda item: (-item.mastery, item.topic_id),
                )
        weaknesses = sorted(
            [item for item in topic_results if item.status == "weak"],
            key=lambda item: (item.mastery, item.topic_id),
        )
        gaps = [
            DiagnosticGap(
                topic_id=item.topic_id,
                title=item.title,
                mastery=item.mastery,
                error_types=sorted(errors_by_topic.get(item.topic_id, set())) or ["unknown"],
                recommendation=_topic_recommendation(item.title),
            )
            for item in weaknesses
        ]

        # 4) навыки: снимок skill_mastery + граф.
        states: dict[str, SkillState]
        if skill_states is not None:
            states = dict(skill_states)
        else:
            states = await load_skill_states(db, user_id, graph)

        exam_nodes = graph.skills(exam_type, subject_code)
        node_by_code: dict[str, SkillNodeData] = {node.code: node for node in exam_nodes}
        skills: list[DiagnosticSkillResult] = []
        for node in exam_nodes:
            state = states.get(node.code)
            attempts = int(state.attempts) if state is not None else 0
            assessed = attempts > 0
            mastery = round(float(state.mastery), 4) if assessed and state is not None else 0.0
            confidence = (
                round(float(state.confidence), 4) if assessed and state is not None else 0.0
            )
            correct = int(state.correct) if state is not None else 0
            criteria = node.criteria
            status = skill_status(
                mastery,
                attempts,
                strong=float(criteria["strong"]),
                weak=float(criteria["weak"]),
                min_attempts=int(criteria["min_attempts"]),
            )
            skills.append(
                DiagnosticSkillResult(
                    skill_id=node.id,
                    skill_code=node.code,
                    title=node.title,
                    topic_id=node.topic_id,
                    topic_title=node.topic_title or "",
                    mastery=mastery,
                    confidence=confidence,
                    attempts=attempts,
                    correct=correct,
                    status=status,
                    is_prerequisite=bool(graph.dependents(node.code, required_only=False)),
                    prerequisites=graph.required_prerequisites(node.code),
                )
            )
        skill_by_code = {item.skill_code: item for item in skills}

        # 5) critical gaps: слабые оценённые навыки + неоценённые prerequisites.
        weak_gate = 0.45
        weak_assessed: list[DiagnosticSkillResult] = []
        for item in skills:
            node = node_by_code.get(item.skill_code)
            threshold = node.weak_threshold if node is not None else weak_gate
            if item.attempts > 0 and item.mastery < threshold and item.confidence > 0.2:
                weak_assessed.append(item)
        weak_assessed.sort(
            key=lambda item: (
                item.mastery,
                -item.confidence,
                node_by_code[item.skill_code].order_index if item.skill_code in node_by_code else 0,
                item.skill_id,
            )
        )

        critical_gaps: list[DiagnosticCriticalGap] = []
        seen_gap_codes: set[str] = set()
        for item in weak_assessed:
            node = node_by_code.get(item.skill_code)
            critical_gaps.append(
                DiagnosticCriticalGap(
                    skill_id=item.skill_id,
                    skill_code=item.skill_code,
                    title=item.title,
                    topic_id=item.topic_id,
                    topic_title=item.topic_title,
                    mastery=item.mastery,
                    confidence=item.confidence,
                    recommendation=_skill_recommendation(item.title),
                )
            )
            seen_gap_codes.add(item.skill_code)

        # Неоценённые обязательные prerequisite-навыки слабых навыков.
        weak_codes = [item.skill_code for item in weak_assessed]
        unassessed_prereq_dependents: dict[str, list[str]] = {}
        for weak_code in weak_codes:
            for prereq_code in graph.prerequisite_closure(weak_code):
                state = states.get(prereq_code)
                if state is not None and int(state.attempts or 0) > 0:
                    continue  # оценённый prerequisite: либо уже weak-gap, либо не weak
                if prereq_code in seen_gap_codes:
                    continue
                prereq_node = node_by_code.get(prereq_code)
                if prereq_node is None:
                    continue
                dependent = skill_by_code.get(weak_code)
                unassessed_prereq_dependents.setdefault(prereq_code, []).append(
                    dependent.title if dependent is not None else weak_code
                )
        for prereq_code in sorted(
            unassessed_prereq_dependents,
            key=lambda code: (
                node_by_code[code].order_index if code in node_by_code else 0,
                node_by_code[code].id if code in node_by_code else 0,
            ),
        ):
            prereq_node = node_by_code[prereq_code]
            critical_gaps.append(
                DiagnosticCriticalGap(
                    skill_id=prereq_node.id,
                    skill_code=prereq_node.code,
                    title=prereq_node.title,
                    topic_id=prereq_node.topic_id,
                    topic_title=prereq_node.topic_title or "",
                    mastery=0.0,
                    confidence=0.0,
                    recommendation=_prerequisite_recommendation(
                        prereq_node.title, unassessed_prereq_dependents[prereq_code]
                    ),
                )
            )
            seen_gap_codes.add(prereq_code)

        # 6) рекомендуемый порядок тем и число занятий в неделю.
        critical_topic_ids = {
            int(gap.topic_id) for gap in critical_gaps if gap.topic_id is not None
        }
        topic_by_id = {topic.id: topic for topic in topics}
        ordered_rows: list[tuple[tuple[Any, ...], RecommendedTopic]] = []
        for index, item in enumerate(topic_results):
            topic = topic_by_id.get(item.topic_id)
            order_index = int(topic.order_index) if topic is not None else index
            has_gap = int(item.topic_id) in critical_topic_ids
            weak_threshold = DEFAULT_WEAK_MASTERY
            strong_threshold = DEFAULT_STRONG_MASTERY
            if has_gap:
                group = 0
            elif item.attempts > 0 and item.mastery < weak_threshold:
                group = 1
            elif item.attempts == 0:
                group = 2
            elif item.mastery < strong_threshold:
                group = 3
            else:
                group = 4
            if has_gap:
                minutes = 45
            elif item.attempts == 0:
                minutes = 30
            elif item.mastery < weak_threshold:
                minutes = 45
            elif item.mastery < strong_threshold:
                minutes = 35
            else:
                minutes = 20
            row = RecommendedTopic(
                topic_id=item.topic_id,
                title=item.title,
                mastery=item.mastery,
                priority=1,  # заполним после сортировки
                estimated_minutes=minutes,
            )
            ordered_rows.append(
                ((group, item.mastery, order_index, item.topic_id), row)
            )
        ordered_rows.sort(key=lambda pair: pair[0])
        recommended_topic_order: list[RecommendedTopic] = []
        for position, (_key, row) in enumerate(ordered_rows, start=1):
            row.priority = position
            recommended_topic_order.append(row)

        readiness_percent, readiness_level = diagnostic_readiness(
            int(session.correct_count or 0),
            int(session.answered_count or 0),
            float(session.ability_estimate or 0.0),
        )
        answered_count = int(session.answered_count or 0)
        insufficient_data = answered_count < MIN_READINESS_ANSWERS
        overall_level = readiness_level

        ability_estimate = normalized_ability(float(session.ability_estimate or 0.0))
        confidence = confidence_level(answered_count)
        confidence_label = CONFIDENCE_LABELS.get(confidence, confidence)

        # Сессионная confidence: средняя по навыкам, оценённым в этой диагностике.
        try:
            session_confidences = await assessed_skill_confidences(
                db, user_id=user_id, session_id=session.id
            )
        except Exception:  # pragma: no cover - журнал вопросов мог не сохраниться
            session_confidences = []
        if session_confidences:
            skill_confidence = mean_confidence(session_confidences)
        else:
            skill_confidence = mean_confidence(
                [item.confidence for item in skills if item.attempts > 0]
            )

        # stop_reason: явный → из сессии → вывод по состоянию.
        resolved_stop = stop_reason or getattr(session, "stop_reason", None)
        if not resolved_stop:
            if answered_count >= int(session.total_questions or 0):
                resolved_stop = "max_questions"
            elif (
                getattr(session, "completed_at", None) is not None
                and getattr(session, "expires_at", None) is not None
                and session.completed_at >= session.expires_at
            ):
                resolved_stop = "time_limit"
            else:
                resolved_stop = "max_questions"

        # 7) рекомендации по числу занятий.
        sessions_per_week = 3
        if overall_level == "low":
            sessions_per_week += 1
        if len(critical_gaps) >= 2:
            sessions_per_week += 1
        if len(weaknesses) >= 3:
            sessions_per_week += 1
        if overall_level == "high" and not critical_gaps and not weaknesses:
            sessions_per_week -= 1
        sessions_per_week = max(
            RECOMMENDED_SESSIONS_MIN, min(RECOMMENDED_SESSIONS_MAX, sessions_per_week)
        )

        basis = _diagnostic_basis(
            int(session.correct_count or 0),
            answered_count,
            strengths,
            weaknesses,
        )

        return ReportContext(
            exam_type=exam_type,
            subject_code=subject_code,
            answered_count=answered_count,
            correct_count=int(session.correct_count or 0),
            ability_theta=float(session.ability_estimate or 0.0),
            ability_estimate=ability_estimate,
            readiness_percent=readiness_percent,
            readiness_level=readiness_level,
            readiness_status="insufficient_data" if insufficient_data else "available",
            overall_level=overall_level,
            confidence=confidence,
            confidence_label=confidence_label,
            skill_confidence=skill_confidence,
            stop_reason=resolved_stop,
            basis=basis,
            topic_results=topic_results,
            strengths=strengths,
            weaknesses=weaknesses,
            gaps=gaps,
            critical_gaps=critical_gaps,
            skills=skills,
            recommended_topic_order=recommended_topic_order,
            recommended_sessions_per_week=sessions_per_week,
            skill_states=states,
            insufficient_data=insufficient_data,
        )

    # -- сборка ------------------------------------------------------------
    def build_result(
        self,
        session: Any,
        context: ReportContext,
        *,
        plan_id: uuid.UUID | None = None,
        summary: str | None = None,
        completed_at: datetime | None = None,
    ) -> DiagnosticResult:
        """Собрать DiagnosticResult из контекста (summary/plan_id — снаружи)."""
        final_summary = (
            summary.strip()
            if isinstance(summary, str) and summary.strip()
            else fallback_summary(
                correct_count=context.correct_count,
                answered_count=context.answered_count,
                strengths=context.strengths,
                weaknesses=context.weaknesses,
                critical_gaps=context.critical_gaps,
                insufficient_data=context.insufficient_data,
            )
        )
        return DiagnosticResult(
            session_id=session.id,
            exam_type=session.exam_type,
            subject_code=session.subject_code,
            completed_at=completed_at or getattr(session, "completed_at", None) or utcnow(),
            answered_count=context.answered_count,
            correct_count=context.correct_count,
            ability_estimate=context.ability_estimate,
            readiness_percent=context.readiness_percent,
            readiness_level=context.readiness_level,
            confidence=context.confidence,
            summary=final_summary,
            basis=context.basis,
            topics=context.topic_results,
            strengths=context.strengths,
            weaknesses=context.weaknesses,
            gaps=context.gaps,
            plan_id=plan_id,
            overall_level=context.overall_level,
            critical_gaps=context.critical_gaps,
            skills=context.skills,
            recommended_topic_order=context.recommended_topic_order,
            recommended_sessions_per_week=context.recommended_sessions_per_week,
            stop_reason=context.stop_reason,
            confidence_label=context.confidence_label,
            readiness=context.readiness,
        )

    async def generate(
        self,
        db: AsyncSession,
        session: Any,
        *,
        stop_reason: str | None = None,
        plan_id: uuid.UUID | None = None,
        summary: str | None = None,
        completed_at: datetime | None = None,
        skill_states: Mapping[str, SkillState] | None = None,
    ) -> DiagnosticResult:
        """prepare + build_result одним вызовом (без AI и без плана)."""
        context = await self.prepare(
            db, session, stop_reason=stop_reason, skill_states=skill_states
        )
        return self.build_result(
            session,
            context,
            plan_id=plan_id,
            summary=summary,
            completed_at=completed_at,
        )


__all__ = [
    "CONFIDENCE_LABELS",
    "DiagnosticReportGenerator",
    "MIN_READINESS_ANSWERS",
    "ReportContext",
    "fallback_summary",
]
