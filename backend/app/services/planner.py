"""Индивидуальный план: генерация, refresh, авто-обновление после попыток и rewind.

Чистые алгоритмы — в ``app.services.domain.planner``; здесь персистентность,
версионирование, rationale (AI с детерминированным fallback) и статусы.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import (
    KnowledgeMap,
    StudyPlan,
    StudyPlanItem,
    Task,
    TaskAttempt,
    Topic,
    User,
    UserProfile,
)
from app.schemas.catalog import TopicBrief
from app.schemas.study_plan import StudyPlanItemOut, StudyPlanOut
from app.services.domain.planner import (
    PlanItemDraft,
    PlanTopicInput,
    build_plan_items,
    plan_signature,
)

MAX_PLAN_ITEMS = 8
MASTERY_STRONG = 0.75


# ---------------------------------------------------------------------------
# Входные данные для алгоритма
# ---------------------------------------------------------------------------
async def _load_topic_inputs(db: AsyncSession, user_id: uuid.UUID, profile: UserProfile) -> list[PlanTopicInput]:
    topics = (
        await db.scalars(
            select(Topic)
            .where(Topic.exam_type == profile.exam_type, Topic.subject_code == profile.subject_code)
            .order_by(Topic.order_index.asc(), Topic.id.asc())
        )
    ).all()
    if not topics:
        return []
    topic_ids = [topic.id for topic in topics]

    knowledge_rows = (
        await db.scalars(select(KnowledgeMap).where(KnowledgeMap.user_id == user_id))
    ).all()
    knowledge = {row.topic_id: row for row in knowledge_rows}

    tasks = (
        await db.scalars(
            select(Task)
            .where(Task.topic_id.in_(topic_ids), Task.is_verified.is_(True))
            .order_by(Task.difficulty.asc(), Task.exam_number.asc(), Task.id.asc())
        )
    ).all()
    tasks_by_topic: dict[int, list[Task]] = {}
    for task in tasks:
        tasks_by_topic.setdefault(task.topic_id, []).append(task)

    attempt_rows = (
        await db.scalars(
            select(TaskAttempt)
            .where(TaskAttempt.user_id == user_id, TaskAttempt.reverted_at.is_(None))
            .order_by(TaskAttempt.created_at.asc(), TaskAttempt.id.asc())
        )
    ).all()
    attempts_by_task: dict[uuid.UUID, list[TaskAttempt]] = {}
    for row in attempt_rows:
        attempts_by_task.setdefault(row.task_id, []).append(row)

    inputs: list[PlanTopicInput] = []
    for topic in topics:
        km = knowledge.get(topic.id)
        attempts = km.attempts if km is not None else 0
        correct = km.correct if km is not None else 0
        mastery = km.mastery if km is not None else 0.0
        status = km.status if km is not None else "not_assessed"
        topic_tasks = tasks_by_topic.get(topic.id, [])

        unresolved_wrong: list[uuid.UUID] = []
        unattempted: list[uuid.UUID] = []
        for task in topic_tasks:
            history = attempts_by_task.get(task.id)
            if not history:
                unattempted.append(task.id)
            elif not history[-1].is_correct:
                unresolved_wrong.append(task.id)
        recommended: uuid.UUID | None = None
        if unresolved_wrong:
            recommended = unresolved_wrong[0]
        elif unattempted:
            recommended = unattempted[0]
        elif topic_tasks:
            recommended = topic_tasks[0].id

        inputs.append(
            PlanTopicInput(
                topic_id=topic.id,
                title=topic.title,
                order_index=topic.order_index,
                mastery=float(mastery or 0.0),
                status=status,
                attempts=int(attempts or 0),
                correct=int(correct or 0),
                has_wrong_attempt=bool(unresolved_wrong),
                recommended_task_id=str(recommended) if recommended is not None else None,
            )
        )
    return inputs


# ---------------------------------------------------------------------------
# Rationale
# ---------------------------------------------------------------------------
def _fallback_rationale(profile: UserProfile, inputs: list[PlanTopicInput]) -> str:
    weak = [topic for topic in inputs if topic.attempts > 0 and topic.mastery < MASTERY_STRONG]
    weak.sort(key=lambda topic: (topic.mastery, topic.order_index, topic.topic_id))
    names = [f"«{topic.title}»" for topic in weak[:3]]
    if names:
        focus = "В первую очередь — " + ", ".join(names) + "."
    else:
        focus = "Все темы с данными уже освоены уверенно — план поддерживает навык."
    deadline = (
        f" до {profile.exam_date.isoformat()}" if profile.exam_date is not None else ""
    )
    return (
        f"План составлен по результатам диагностики и текущей карте знаний. {focus} "
        f"Цель — {profile.target_score} первичных баллов{deadline}; занимайтесь по "
        f"{profile.daily_minutes} минут в день. После каждой попытки план обновляется: "
        "освоенные темы закрываются, а ошибки добавляют шаг «Работа над ошибками»."
    )


def _rationale_context(
    profile: UserProfile, inputs: list[PlanTopicInput], drafts: list[PlanItemDraft]
) -> dict[str, Any]:
    by_topic = {topic.topic_id: topic for topic in inputs}
    weak = [
        {"title": topic.title, "mastery": topic.mastery, "status": topic.status}
        for topic in sorted(inputs, key=lambda item: (item.mastery, item.order_index))
        if topic.attempts > 0 and topic.mastery < MASTERY_STRONG
    ][:5]
    return {
        "exam_type": profile.exam_type,
        "subject_code": profile.subject_code,
        "target_score": profile.target_score,
        "exam_date": profile.exam_date.isoformat() if profile.exam_date else None,
        "daily_minutes": profile.daily_minutes,
        "items": [
            {
                "position": index,
                "title": draft.title,
                "topic_title": by_topic[draft.topic_id].title if draft.topic_id in by_topic else "",
                "priority": draft.priority,
                "mastery_at_plan": draft.mastery_at_plan,
            }
            for index, draft in enumerate(drafts, start=1)
        ],
        "weak_topics": weak,
    }


async def _generate_rationale(
    profile: UserProfile,
    inputs: list[PlanTopicInput],
    drafts: list[PlanItemDraft],
    user_id: uuid.UUID,
) -> str:
    """AI rationale (Planner Agent) с fallback на детерминированный текст."""
    try:
        from app.services.ai.integration import generate_plan_rationale

        context = _rationale_context(profile, inputs, drafts)
        text = await generate_plan_rationale(context, user_id=user_id)
        if isinstance(text, str) and text.strip():
            return text.strip()[:2000]
    except Exception:  # noqa: BLE001 - AI не должен ломать план
        pass
    return _fallback_rationale(profile, inputs)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
async def _archive_other_plans(
    db: AsyncSession, user_id: uuid.UUID, profile: UserProfile
) -> StudyPlan | None:
    """Оставить один активный план текущего экзамена; остальные архивировать."""
    now = utcnow()
    active = (
        await db.scalars(
            select(StudyPlan)
            .where(StudyPlan.user_id == user_id, StudyPlan.status == "active")
            .order_by(StudyPlan.created_at.desc(), StudyPlan.id.desc())
        )
    ).all()
    keep: StudyPlan | None = None
    for plan in active:
        if (
            keep is None
            and plan.exam_type == profile.exam_type
            and plan.subject_code == profile.subject_code
        ):
            keep = plan
        else:
            plan.status = "archived"
            plan.archived_at = now
    if active:
        await db.flush()
    return keep


async def _sync_plan(
    db: AsyncSession,
    user_id: uuid.UUID,
    profile: UserProfile,
    *,
    regenerate_rationale: bool,
) -> tuple[StudyPlan, bool]:
    """Синхронизировать активный план с картой знаний. Возвращает (plan, changed)."""
    now = utcnow()
    plan = await _archive_other_plans(db, user_id, profile)
    is_new = plan is None
    if plan is None:
        plan = StudyPlan(
            user_id=user_id,
            exam_type=profile.exam_type,
            subject_code=profile.subject_code,
            target_score=profile.target_score,
            exam_date=profile.exam_date,
            daily_minutes=profile.daily_minutes,
            status="active",
            version=1,
            generated_at=now,
            updated_at=now,
            rationale="",
            items_signature=None,
        )
        db.add(plan)
        await db.flush()
    plan_id = plan.id

    inputs = await _load_topic_inputs(db, user_id, profile)
    drafts = build_plan_items(inputs, daily_minutes=profile.daily_minutes, max_items=MAX_PLAN_ITEMS)
    new_signature = plan_signature([(draft.kind, draft.topic_id) for draft in drafts])
    old_signature = plan.items_signature
    composition_changed = bool(is_new or old_signature != new_signature)

    existing_items = (
        await db.scalars(select(StudyPlanItem).where(StudyPlanItem.plan_id == plan_id))
    ).all()
    existing_by_key = {(item.kind, item.topic_id): item for item in existing_items}
    desired_keys = {(draft.kind, draft.topic_id) for draft in drafts}

    for item in existing_items:
        if (item.kind, item.topic_id) not in desired_keys:
            await db.delete(item)
    # Временно уводим позиции, чтобы не конфликтовать с unique(plan_id, position).
    for item in existing_items:
        if (item.kind, item.topic_id) in desired_keys:
            item.position = int(item.position) + 1_000_000
    await db.flush()

    inputs_by_topic = {topic.topic_id: topic for topic in inputs}
    for index, draft in enumerate(drafts, start=1):
        topic_input = inputs_by_topic.get(draft.topic_id)
        mastery = topic_input.mastery if topic_input is not None else draft.mastery_at_plan
        attempts = topic_input.attempts if topic_input is not None else 0
        recommended = topic_input.recommended_task_id if topic_input is not None else None

        item = existing_by_key.get((draft.kind, draft.topic_id))
        if item is None:
            item = StudyPlanItem(
                plan_id=plan_id, kind=draft.kind, topic_id=draft.topic_id, status="not_started"
            )
            db.add(item)
        item.position = index
        item.priority = draft.priority
        item.title = draft.title
        item.description = draft.description
        item.estimated_minutes = draft.estimated_minutes
        item.mastery_at_plan = draft.mastery_at_plan
        item.recommended_task_id = uuid.UUID(recommended) if recommended else None

        if mastery >= MASTERY_STRONG:
            item.status = "completed"
            if item.completed_at is None:
                item.completed_at = now
        else:
            if item.status == "completed" or item.status is None:
                item.status = "in_progress" if attempts > 0 else "not_started"
                item.completed_at = None
            elif item.status == "not_started" and attempts > 0:
                item.status = "in_progress"

    if is_new:
        plan.version = 1
    elif composition_changed:
        plan.version = int(plan.version or 1) + 1

    plan.exam_type = profile.exam_type
    plan.subject_code = profile.subject_code
    plan.target_score = profile.target_score
    plan.exam_date = profile.exam_date
    plan.daily_minutes = profile.daily_minutes
    plan.status = "active"
    plan.items_signature = new_signature
    plan.updated_at = now
    if composition_changed:
        plan.generated_at = now

    if regenerate_rationale or not (plan.rationale or "").strip():
        plan.rationale = await _generate_rationale(profile, inputs, drafts, user_id)

    await db.flush()
    return plan, composition_changed


async def _active_plan_for(
    db: AsyncSession, user_id: uuid.UUID, profile: UserProfile
) -> StudyPlan | None:
    return await db.scalar(
        select(StudyPlan)
        .where(
            StudyPlan.user_id == user_id,
            StudyPlan.status == "active",
            StudyPlan.exam_type == profile.exam_type,
            StudyPlan.subject_code == profile.subject_code,
        )
        .order_by(StudyPlan.created_at.desc())
        .limit(1)
    )


async def generate_plan_for_user(
    db: AsyncSession, user_id: uuid.UUID, profile: UserProfile
) -> StudyPlan:
    """Создать/обновить план после диагностики. Не коммитит."""
    plan, _changed = await _sync_plan(
        db, user_id, profile, regenerate_rationale=True
    )
    return plan


async def update_plan_after_attempt(
    db: AsyncSession, user: User, task: Task, attempt: TaskAttempt
) -> bool:
    """Авто-обновление плана после попытки. Возвращает plan_updated."""
    profile = await db.get(UserProfile, user.id)
    if profile is None:
        return False
    plan = await _active_plan_for(db, user.id, profile)
    if plan is None:
        return False

    await _sync_plan(db, user.id, profile, regenerate_rationale=False)

    # Привязать попытку к элементу плана по теме (review приоритетнее).
    items = (
        await db.scalars(
            select(StudyPlanItem)
            .where(StudyPlanItem.plan_id == plan.id, StudyPlanItem.topic_id == task.topic_id)
            .order_by(StudyPlanItem.position.asc())
        )
    ).all()
    chosen: StudyPlanItem | None = None
    for item in items:
        if item.kind == "review":
            chosen = item
            break
    if chosen is None and items:
        chosen = items[0]
    if chosen is not None:
        attempt.plan_item_id = chosen.id
    await db.flush()
    return True


async def sync_plan_after_rewind(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Пересчитать план после rewind (состав/статусы). Не коммитит."""
    profile = await db.get(UserProfile, user_id)
    if profile is None:
        return
    plan = await _active_plan_for(db, user_id, profile)
    if plan is None:
        return
    await _sync_plan(db, user_id, profile, regenerate_rationale=False)


async def refresh_plan(db: AsyncSession, user: User) -> StudyPlanOut | None:
    """POST /study-plan/refresh: пересчитать knowledge_map и план."""
    profile = await db.get(UserProfile, user.id)
    if profile is None:
        return None
    plan = await _active_plan_for(db, user.id, profile)
    if plan is None:
        return None

    from app.services.learning import recompute_knowledge_for_exam

    await recompute_knowledge_for_exam(db, user.id, profile.exam_type, profile.subject_code)
    await _sync_plan(db, user.id, profile, regenerate_rationale=True)
    await db.commit()
    return await get_plan_out(db, user)


# ---------------------------------------------------------------------------
# Представление
# ---------------------------------------------------------------------------
async def get_plan_out(db: AsyncSession, user: User) -> StudyPlanOut | None:
    """Активный план пользователя в форме ответа API (или None)."""
    profile = await db.get(UserProfile, user.id)
    if profile is None:
        return None
    plan = await _active_plan_for(db, user.id, profile)
    if plan is None:
        return None

    items = (
        await db.scalars(
            select(StudyPlanItem)
            .where(StudyPlanItem.plan_id == plan.id)
            .order_by(StudyPlanItem.position.asc(), StudyPlanItem.id.asc())
        )
    ).all()
    topic_ids = {item.topic_id for item in items}
    topics = (
        await db.scalars(select(Topic).where(Topic.id.in_(topic_ids))) if topic_ids else []
    )
    topic_map = {topic.id: topic for topic in topics}

    total_items = len(items)
    completed_items = sum(1 for item in items if item.status == "completed")
    percent = round(100 * completed_items / total_items) if total_items else 0

    return StudyPlanOut(
        id=plan.id,
        exam_type=plan.exam_type,
        subject_code=plan.subject_code,
        target_score=plan.target_score,
        exam_date=plan.exam_date,
        daily_minutes=plan.daily_minutes,
        status=plan.status,
        version=plan.version,
        generated_at=plan.generated_at,
        updated_at=plan.updated_at,
        rationale=plan.rationale or "",
        progress_percent=percent,
        completed_items=completed_items,
        total_items=total_items,
        items=[
            StudyPlanItemOut(
                id=item.id,
                position=item.position,
                topic=TopicBrief(
                    id=item.topic_id,
                    title=topic_map[item.topic_id].title if item.topic_id in topic_map else "",
                ),
                title=item.title,
                description=item.description,
                kind=item.kind,
                priority=item.priority,
                estimated_minutes=item.estimated_minutes,
                status=item.status,
                mastery_at_plan=item.mastery_at_plan,
                recommended_task_id=item.recommended_task_id,
                completed_at=item.completed_at,
            )
            for item in items
        ],
    )


__all__ = [
    "generate_plan_for_user",
    "get_plan_out",
    "refresh_plan",
    "sync_plan_after_rewind",
    "update_plan_after_attempt",
]
