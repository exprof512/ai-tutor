"""Админ-материалы: задания, правила проверки, навыки, результаты верификации."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import not_found
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import (
    AdminUser,
    AiQualityEvent,
    QuestionCalibration,
    SkillDependency,
    SkillNode,
    Task,
    TaskAnswer,
    TaskAttempt,
    TaskSkillLink,
    TaskSource,
    Topic,
    TutorSession,
    User,
    VerificationResult,
    VerificationRule,
)
from app.schemas.admin import (
    AdminManualReviewRequest,
    AdminMaterialTaskPatchRequest,
    AdminVerificationRulePatchRequest,
)
from app.services.admin_support import audit, user_brief

logger = get_logger("exam_tutor.admin_materials")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _audit_preview(value: Any, limit: int = 400) -> Any:
    """Ограничить размер значения для admin_audit_logs.details."""
    if isinstance(value, str) and len(value) > limit:
        return value[: limit - 1] + "…"
    if isinstance(value, (list, tuple)):
        encoded = json.dumps(value, ensure_ascii=False, default=str)
        if len(encoded) > limit:
            return encoded[: limit - 1] + "…"
        return value
    if isinstance(value, dict):
        encoded = json.dumps(value, ensure_ascii=False, default=str)
        if len(encoded) > limit:
            return encoded[: limit - 1] + "…"
        return value
    return value


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _task_base_fields(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "slug": task.slug,
        "exam_type": task.exam_type,
        "subject_code": task.subject_code,
        "topic_id": task.topic_id,
        "exam_number": task.exam_number,
        "difficulty": task.difficulty,
        "task_type": task.task_type,
        "answer_format": task.answer_format,
        "statement": task.statement,
        "choices": task.choices,
        "unit": task.unit,
        "has_formula": bool(task.has_formula),
        "is_verified": bool(task.is_verified),
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }


def _topic_brief(topic: Topic | None) -> dict[str, Any] | None:
    if topic is None:
        return None
    return {"id": topic.id, "code": topic.code, "title": topic.title, "exam_type": topic.exam_type}


def _rule_dict(rule: VerificationRule, task_slug: str | None = None) -> dict[str, Any]:
    return {
        "id": rule.id,
        "code": rule.code,
        "task_id": rule.task_id,
        "task_slug": task_slug,
        "subject_code": rule.subject_code,
        "rule_type": rule.rule_type,
        "expression": rule.expression,
        "variable": rule.variable,
        "expected": rule.expected,
        "config": rule.config,
        "description": rule.description,
        "source": rule.source,
        "is_active": bool(rule.is_active),
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
    }


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------
def _task_conds(
    *, q: str | None = None, exam_type: str | None = None, is_verified: bool | None = None
) -> list[Any]:
    conds: list[Any] = []
    if exam_type:
        conds.append(Task.exam_type == exam_type)
    if is_verified is not None:
        conds.append(Task.is_verified.is_(bool(is_verified)))
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conds.append(
            or_(
                Task.slug.ilike(pattern),
                Task.statement.ilike(pattern),
                Task.id.in_(
                    select(TaskAnswer.task_id).where(
                        or_(
                            TaskAnswer.correct_answer.ilike(pattern),
                            TaskAnswer.solution.ilike(pattern),
                        )
                    )
                ),
            )
        )
    return conds


async def admin_list_tasks(
    db: AsyncSession,
    *,
    q: str | None = None,
    exam_type: str | None = None,
    is_verified: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    conds = _task_conds(q=q, exam_type=exam_type, is_verified=is_verified)
    total = int(
        await db.scalar(select(func.count()).select_from(Task).where(*conds)) or 0
    )
    tasks = list(
        (
            await db.scalars(
                select(Task)
                .where(*conds)
                .order_by(Task.exam_type.asc(), Task.exam_number.asc(), Task.slug.asc())
                .limit(limit)
                .offset(offset)
            )
        ).all()
    )
    ids = [task.id for task in tasks]
    rules_count: dict[uuid.UUID, int] = {}
    skills_count: dict[uuid.UUID, int] = {}
    attempts_count: dict[uuid.UUID, int] = {}
    if ids:
        rules_count = dict(
            (
                await db.execute(
                    select(VerificationRule.task_id, func.count())
                    .where(VerificationRule.task_id.in_(ids))
                    .group_by(VerificationRule.task_id)
                )
            ).all()
        )
        skills_count = dict(
            (
                await db.execute(
                    select(TaskSkillLink.task_id, func.count())
                    .where(TaskSkillLink.task_id.in_(ids))
                    .group_by(TaskSkillLink.task_id)
                )
            ).all()
        )
        attempts_count = dict(
            (
                await db.execute(
                    select(TaskAttempt.task_id, func.count())
                    .where(TaskAttempt.task_id.in_(ids))
                    .group_by(TaskAttempt.task_id)
                )
            ).all()
        )
    items: list[dict[str, Any]] = []
    for task in tasks:
        statement = " ".join((task.statement or "").split())
        items.append(
            {
                "id": task.id,
                "slug": task.slug,
                "exam_type": task.exam_type,
                "subject_code": task.subject_code,
                "topic_id": task.topic_id,
                "topic_title": task.topic.title if task.topic is not None else None,
                "exam_number": task.exam_number,
                "difficulty": task.difficulty,
                "task_type": task.task_type,
                "answer_format": task.answer_format,
                "is_verified": bool(task.is_verified),
                "statement_preview": statement[:240] + ("…" if len(statement) > 240 else ""),
                "rules_count": int(rules_count.get(task.id, 0)),
                "skills_count": int(skills_count.get(task.id, 0)),
                "attempts_count": int(attempts_count.get(task.id, 0)),
                "created_at": task.created_at,
                "updated_at": task.updated_at,
            }
        )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


async def admin_get_task(db: AsyncSession, task_id: uuid.UUID) -> dict[str, Any]:
    task = await db.scalar(
        select(Task).where(Task.id == task_id).execution_options(populate_existing=True)
    )
    if task is None:
        raise not_found("task_not_found", "Задание не найдено.")
    answer = task.answer
    if answer is None:
        answer = await db.scalar(select(TaskAnswer).where(TaskAnswer.task_id == task.id))
    source = task.source
    if source is None:
        source = await db.scalar(select(TaskSource).where(TaskSource.task_id == task.id))
    topic = task.topic or await db.scalar(select(Topic).where(Topic.id == task.topic_id))

    rule_rows = (
        await db.execute(
            select(VerificationRule)
            .where(VerificationRule.task_id == task.id)
            .order_by(VerificationRule.code.asc())
        )
    ).scalars().all()
    skill_rows = (
        await db.execute(
            select(TaskSkillLink, SkillNode)
            .join(SkillNode, SkillNode.id == TaskSkillLink.skill_id)
            .where(TaskSkillLink.task_id == task.id)
            .order_by(TaskSkillLink.is_primary.desc(), SkillNode.order_index.asc(), SkillNode.id.asc())
        )
    ).all()

    attempts = int(
        await db.scalar(
            select(func.count()).select_from(TaskAttempt).where(TaskAttempt.task_id == task.id)
        )
        or 0
    )
    tutor_sessions = int(
        await db.scalar(
            select(func.count()).select_from(TutorSession).where(TutorSession.task_id == task.id)
        )
        or 0
    )
    verification_results = int(
        await db.scalar(
            select(func.count())
            .select_from(VerificationResult)
            .where(VerificationResult.task_id == task.id)
        )
        or 0
    )
    calibration = await db.scalar(
        select(QuestionCalibration).where(QuestionCalibration.task_id == task.id)
    )

    data = _task_base_fields(task)
    data["topic"] = _topic_brief(topic)
    data["answer"] = (
        {
            "correct_answer": answer.correct_answer,
            "tolerance": answer.tolerance,
            "solution": answer.solution,
            "concept_explanation": answer.concept_explanation,
            "hint_ladder": list(answer.hint_ladder or []),
            "criteria": answer.criteria,
            "updated_at": answer.updated_at,
        }
        if answer is not None
        else None
    )
    data["source"] = (
        {
            "id": source.id,
            "kind": source.kind,
            "label": source.label,
            "url": source.url,
            "publisher": source.publisher,
            "publication_year": source.publication_year,
            "document_version": source.document_version,
        }
        if source is not None
        else None
    )
    data["verification_rules"] = [_rule_dict(rule, task.slug) for rule in rule_rows]
    data["skills"] = [
        {
            "id": node.id,
            "code": node.code,
            "title": node.title,
            "weight": float(link.weight or 0),
            "is_primary": bool(link.is_primary),
        }
        for link, node in skill_rows
    ]
    data["usage"] = {
        "attempts": attempts,
        "tutor_sessions": tutor_sessions,
        "verification_results": verification_results,
    }
    data["calibration"] = (
        {
            "difficulty_b": calibration.difficulty_b,
            "discrimination_a": calibration.discrimination_a,
            "guessing_c": calibration.guessing_c,
            "attempts_count": calibration.attempts_count,
            "correct_count": calibration.correct_count,
            "avg_time_ms": calibration.avg_time_ms,
            "calibration_version": calibration.calibration_version,
            "updated_at": calibration.updated_at,
        }
        if calibration is not None
        else None
    )
    return data


async def admin_update_task(
    db: AsyncSession,
    admin: AdminUser,
    task_id: uuid.UUID,
    payload: AdminMaterialTaskPatchRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    """PATCH задания/эталона. Валидация — Pydantic; каждое изменение в аудите."""
    task = await db.scalar(select(Task).where(Task.id == task_id))
    if task is None:
        raise not_found("task_not_found", "Задание не найдено.")
    answer = await db.scalar(select(TaskAnswer).where(TaskAnswer.task_id == task_id))
    fields = set(payload.model_fields_set)
    if not fields:
        raise not_found("task_not_found", "Задание не найдено.")  # pragma: no cover
    now = utcnow()
    changes: dict[str, Any] = {}

    if "statement" in fields and payload.statement != task.statement:
        changes["statement"] = {
            "old": _audit_preview(task.statement),
            "new": _audit_preview(payload.statement),
        }
        task.statement = payload.statement
        task.has_formula = "$" in (payload.statement or "")
    if "is_verified" in fields and bool(payload.is_verified) != bool(task.is_verified):
        changes["is_verified"] = {"old": bool(task.is_verified), "new": bool(payload.is_verified)}
        task.is_verified = bool(payload.is_verified)

    answer_fields = ("solution", "concept_explanation", "hint_ladder", "correct_answer", "criteria")
    touched_answer = [field for field in answer_fields if field in fields]
    if touched_answer:
        if answer is None:
            answer = TaskAnswer(
                task_id=task_id,
                correct_answer=payload.correct_answer if "correct_answer" in fields else "",
                solution=payload.solution if "solution" in fields else "",
                concept_explanation=(
                    payload.concept_explanation if "concept_explanation" in fields else ""
                ),
                hint_ladder=payload.hint_ladder if "hint_ladder" in fields else [],
                criteria=payload.criteria if "criteria" in fields else None,
            )
            db.add(answer)
            for field in touched_answer:
                changes[field] = {"old": None, "new": _audit_preview(getattr(payload, field))}
        else:
            for field in touched_answer:
                old_value = getattr(answer, field)
                new_value = getattr(payload, field)
                if old_value != new_value:
                    changes[field] = {
                        "old": _audit_preview(old_value),
                        "new": _audit_preview(new_value),
                    }
                    setattr(answer, field, new_value)
        answer.updated_at = now

    task.updated_at = now
    await db.flush()

    await audit(
        db,
        admin,
        "material.task_update",
        "task",
        task.id,
        {
            "slug": task.slug,
            "fields": sorted(changes),
            "changes": changes,
            "is_verified": bool(task.is_verified),
        },
        request=request,
    )
    await db.commit()
    return await admin_get_task(db, task_id)


async def admin_tasks_csv_rows(
    db: AsyncSession,
    *,
    q: str | None = None,
    exam_type: str | None = None,
    is_verified: bool | None = None,
) -> list[list[Any]]:
    conds = _task_conds(q=q, exam_type=exam_type, is_verified=is_verified)
    tasks = (
        await db.scalars(
            select(Task)
            .where(*conds)
            .order_by(Task.exam_type.asc(), Task.exam_number.asc(), Task.slug.asc())
        )
    ).all()
    rows: list[list[Any]] = []
    for task in tasks:
        rows.append(
            [
                task.id,
                task.slug,
                task.exam_type,
                task.subject_code,
                task.exam_number,
                task.difficulty,
                task.task_type,
                task.answer_format,
                bool(task.is_verified),
                task.statement,
                task.answer.correct_answer if task.answer is not None else "",
                task.updated_at,
            ]
        )
    return rows


TASKS_CSV_HEADERS: tuple[str, ...] = (
    "id",
    "slug",
    "exam_type",
    "subject_code",
    "exam_number",
    "difficulty",
    "task_type",
    "answer_format",
    "is_verified",
    "statement",
    "correct_answer",
    "updated_at",
)


# ---------------------------------------------------------------------------
# Verification rules
# ---------------------------------------------------------------------------
def _rule_conds(
    *,
    task_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    rule_type: str | None = None,
    q: str | None = None,
) -> list[Any]:
    conds: list[Any] = []
    if task_id is not None:
        conds.append(VerificationRule.task_id == task_id)
    if is_active is not None:
        conds.append(VerificationRule.is_active.is_(bool(is_active)))
    if rule_type:
        conds.append(VerificationRule.rule_type == rule_type)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conds.append(
            or_(
                VerificationRule.code.ilike(pattern),
                VerificationRule.description.ilike(pattern),
                VerificationRule.expression.ilike(pattern),
                Task.slug.ilike(pattern),
            )
        )
    return conds


async def admin_list_verification_rules(
    db: AsyncSession,
    *,
    task_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    rule_type: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    conds = _rule_conds(task_id=task_id, is_active=is_active, rule_type=rule_type, q=q)
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(VerificationRule)
            .outerjoin(Task, Task.id == VerificationRule.task_id)
            .where(*conds)
        )
        or 0
    )
    rows = (
        await db.execute(
            select(VerificationRule, Task.slug)
            .outerjoin(Task, Task.id == VerificationRule.task_id)
            .where(*conds)
            .order_by(VerificationRule.code.asc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "items": [_rule_dict(rule, task_slug) for rule, task_slug in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


async def _get_rule(db: AsyncSession, rule_id: uuid.UUID) -> VerificationRule:
    rule = await db.scalar(
        select(VerificationRule)
        .where(VerificationRule.id == rule_id)
        .execution_options(populate_existing=True)
    )
    if rule is None:
        raise not_found("verification_rule_not_found", "Правило проверки не найдено.")
    return rule


async def _rule_with_slug(db: AsyncSession, rule: VerificationRule) -> dict[str, Any]:
    slug: str | None = None
    if rule.task_id is not None:
        slug = await db.scalar(select(Task.slug).where(Task.id == rule.task_id))
    return _rule_dict(rule, slug)


async def admin_update_verification_rule(
    db: AsyncSession,
    admin: AdminUser,
    rule_id: uuid.UUID,
    payload: AdminVerificationRulePatchRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    rule = await _get_rule(db, rule_id)
    fields = set(payload.model_fields_set)
    changes: dict[str, Any] = {}
    allowed = (
        "is_active",
        "expression",
        "variable",
        "expected",
        "config",
        "description",
        "source",
        "rule_type",
        "subject_code",
    )
    for field in allowed:
        if field not in fields:
            continue
        new_value = getattr(payload, field)
        old_value = getattr(rule, field)
        if old_value != new_value:
            changes[field] = {
                "old": _audit_preview(old_value),
                "new": _audit_preview(new_value),
            }
            setattr(rule, field, new_value)
    rule.updated_at = utcnow()
    await db.flush()
    await audit(
        db,
        admin,
        "verification_rule.update",
        "verification_rule",
        rule.id,
        {"code": rule.code, "task_id": str(rule.task_id) if rule.task_id else None, "changes": changes, "fields": sorted(changes)},
        request=request,
    )
    await db.commit()
    fresh = await _get_rule(db, rule_id)
    return await _rule_with_slug(db, fresh)


# ---------------------------------------------------------------------------
# Skills (read-only)
# ---------------------------------------------------------------------------
async def admin_list_skills(
    db: AsyncSession,
    *,
    q: str | None = None,
    exam_type: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    conds: list[Any] = []
    if exam_type:
        conds.append(SkillNode.exam_type == exam_type)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conds.append(
            or_(
                SkillNode.code.ilike(pattern),
                SkillNode.title.ilike(pattern),
                SkillNode.description.ilike(pattern),
            )
        )
    total = int(
        await db.scalar(select(func.count()).select_from(SkillNode).where(*conds)) or 0
    )
    nodes = list(
        (
            await db.scalars(
                select(SkillNode)
                .where(*conds)
                .order_by(
                    SkillNode.exam_type.asc().nullsfirst(),
                    SkillNode.order_index.asc(),
                    SkillNode.id.asc(),
                )
                .limit(limit)
                .offset(offset)
            )
        ).all()
    )
    ids = [node.id for node in nodes]
    prereq_rows: list[Any] = []
    link_rows: list[Any] = []
    if ids:
        prereq_rows = (
            await db.execute(
                select(SkillDependency, SkillNode)
                .join(SkillNode, SkillNode.id == SkillDependency.prerequisite_id)
                .where(SkillDependency.skill_id.in_(ids))
                .order_by(SkillNode.order_index.asc(), SkillNode.id.asc())
            )
        ).all()
        link_rows = (
            await db.execute(
                select(TaskSkillLink, Task)
                .join(Task, Task.id == TaskSkillLink.task_id)
                .where(TaskSkillLink.skill_id.in_(ids))
                .order_by(Task.exam_type.asc(), Task.exam_number.asc())
            )
        ).all()

    prereq_by_skill: dict[int, list[dict[str, Any]]] = {}
    for dep, prereq in prereq_rows:
        prereq_by_skill.setdefault(dep.skill_id, []).append(
            {
                "id": prereq.id,
                "code": prereq.code,
                "title": prereq.title,
                "strength": dep.strength,
            }
        )
    tasks_by_skill: dict[int, list[dict[str, Any]]] = {}
    for link, task in link_rows:
        tasks_by_skill.setdefault(link.skill_id, []).append(
            {
                "task_id": task.id,
                "slug": task.slug,
                "statement_preview": " ".join((task.statement or "").split())[:160],
                "weight": float(link.weight or 0),
                "is_primary": bool(link.is_primary),
            }
        )

    items: list[dict[str, Any]] = []
    for node in nodes:
        items.append(
            {
                "id": node.id,
                "code": node.code,
                "subject_code": node.subject_code,
                "exam_type": node.exam_type,
                "parent_id": node.parent_id,
                "topic_id": node.topic_id,
                "title": node.title,
                "description": node.description,
                "difficulty": node.difficulty,
                "kind": node.kind,
                "mastery_criteria": node.mastery_criteria,
                "order_index": node.order_index,
                "is_active": bool(node.is_active),
                "created_at": node.created_at,
                "updated_at": node.updated_at,
                "prerequisites": prereq_by_skill.get(node.id, []),
                "tasks": tasks_by_skill.get(node.id, []),
            }
        )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


# ---------------------------------------------------------------------------
# Verification results + manual review
# ---------------------------------------------------------------------------
def _result_dict(
    result: VerificationResult, user: User | None = None, task_slug: str | None = None
) -> dict[str, Any]:
    return {
        "id": result.id,
        "user_id": result.user_id,
        "user": user_brief(user) if user is not None else None,
        "task_id": result.task_id,
        "task_slug": task_slug,
        "attempt_id": result.attempt_id,
        "tutor_session_id": result.tutor_session_id,
        "tutor_message_id": result.tutor_message_id,
        "answer_text": result.answer_text,
        "is_correct": bool(result.is_correct),
        "confidence": result.confidence,
        "verification_method": result.verification_method,
        "verification_level": result.verification_level,
        "reference_answer": result.reference_answer,
        "explanation": result.explanation,
        "sources": result.sources,
        "warnings": result.warnings,
        "dimensions": result.dimensions,
        "requires_manual_review": bool(result.requires_manual_review),
        "status": result.status,
        "reviewed_by_admin_id": result.reviewed_by_admin_id,
        "reviewed_at": result.reviewed_at,
        "review_note": result.review_note,
        "created_at": result.created_at,
        "updated_at": result.updated_at,
    }


def _result_conds(
    *,
    needs_review: bool | None = None,
    status: str | None = None,
    task_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> list[Any]:
    conds: list[Any] = []
    if needs_review is not None:
        if needs_review:
            # «Требует проверки»: флаг или статус needs_review (строки движка согласованы,
            # но учитываем оба признака на случай ручных/legacy-записей).
            conds.append(
                or_(
                    VerificationResult.requires_manual_review.is_(True),
                    VerificationResult.status == "needs_review",
                )
            )
        else:
            conds.append(
                and_(
                    VerificationResult.requires_manual_review.is_(False),
                    VerificationResult.status != "needs_review",
                )
            )
    if status:
        conds.append(VerificationResult.status == status)
    if task_id is not None:
        conds.append(VerificationResult.task_id == task_id)
    if user_id is not None:
        conds.append(VerificationResult.user_id == user_id)
    return conds


async def admin_list_verification_results(
    db: AsyncSession,
    *,
    needs_review: bool | None = None,
    status: str | None = None,
    task_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    conds = _result_conds(
        needs_review=needs_review, status=status, task_id=task_id, user_id=user_id
    )
    total = int(
        await db.scalar(
            select(func.count()).select_from(VerificationResult).where(*conds)
        )
        or 0
    )
    rows = (
        await db.execute(
            select(VerificationResult, User, Task.slug)
            .outerjoin(User, User.id == VerificationResult.user_id)
            .outerjoin(Task, Task.id == VerificationResult.task_id)
            .where(*conds)
            .order_by(VerificationResult.created_at.desc(), VerificationResult.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "items": [_result_dict(result, user, slug) for result, user, slug in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


async def admin_get_verification_result(
    db: AsyncSession, result_id: uuid.UUID
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(VerificationResult, User, Task.slug)
            .outerjoin(User, User.id == VerificationResult.user_id)
            .outerjoin(Task, Task.id == VerificationResult.task_id)
            .where(VerificationResult.id == result_id)
        )
    ).first()
    if row is None:
        raise not_found("verification_result_not_found", "Результат проверки не найден.")
    result, user, slug = row
    return _result_dict(result, user, slug)


async def admin_review_verification_result(
    db: AsyncSession,
    admin: AdminUser,
    result_id: uuid.UUID,
    payload: AdminManualReviewRequest,
    *,
    request: Any | None = None,
) -> dict[str, Any]:
    """Ручная проверка экспертом: method=manual_review, level=5, confidence=1.0."""
    result = await db.scalar(
        select(VerificationResult)
        .where(VerificationResult.id == result_id)
        .execution_options(populate_existing=True)
    )
    if result is None:
        raise not_found("verification_result_not_found", "Результат проверки не найден.")

    previous = {
        "is_correct": bool(result.is_correct),
        "verification_method": result.verification_method,
        "verification_level": result.verification_level,
        "confidence": result.confidence,
        "status": result.status,
        "requires_manual_review": bool(result.requires_manual_review),
    }
    note = (payload.note or "").strip() or None
    helper_used = False
    try:
        from app.services.verification.quality import apply_manual_review

        await apply_manual_review(
            db,
            result,
            is_correct=bool(payload.is_correct),
            note=note,
            admin_id=admin.id,
            commit=False,
        )
        helper_used = True
    except ImportError:  # pragma: no cover - fallback до появления verification-сервиса
        now = utcnow()
        result.is_correct = bool(payload.is_correct)
        result.verification_method = "manual_review"
        result.verification_level = 5
        result.confidence = 1.0
        result.status = "overridden"
        result.requires_manual_review = False
        result.reviewed_by_admin_id = admin.id
        result.reviewed_at = now
        result.review_note = note
        dimensions = dict(result.dimensions or {})
        dimensions["answer_correctness"] = {
            "is_correct": bool(payload.is_correct),
            "confidence": 1.0,
            "method": "manual_review",
            "label": "Проверено экспертом",
        }
        result.dimensions = dimensions
        result.updated_at = now
        db.add(
            AiQualityEvent(
                event_type="manual_review",
                severity="low",
                user_id=result.user_id,
                tutor_session_id=result.tutor_session_id,
                tutor_message_id=result.tutor_message_id,
                task_id=result.task_id,
                details={
                    "source": "admin_manual_review",
                    "result_id": str(result.id),
                    "admin_id": str(admin.id),
                    "is_correct": bool(payload.is_correct),
                    "note": note,
                    "previous": previous,
                },
                status="open",
                created_at=now,
            )
        )
        await db.flush()

    await audit(
        db,
        admin,
        "verification.manual_review",
        "verification_result",
        result.id,
        {
            "is_correct": bool(payload.is_correct),
            "note": note,
            "previous": previous,
            "task_id": str(result.task_id) if result.task_id else None,
            "service": "verification" if helper_used else "fallback",
        },
        request=request,
    )
    await db.commit()
    return await admin_get_verification_result(db, result_id)


__all__ = [
    "TASKS_CSV_HEADERS",
    "admin_get_task",
    "admin_get_verification_result",
    "admin_list_skills",
    "admin_list_tasks",
    "admin_list_verification_results",
    "admin_list_verification_rules",
    "admin_review_verification_result",
    "admin_tasks_csv_rows",
    "admin_update_task",
    "admin_update_verification_rule",
]
