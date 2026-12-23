"""Каталог: предметы, темы, задания и безопасные представления."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Exam, Subject, Task, Topic
from app.schemas.catalog import (
    ChoiceOut,
    ExamOut,
    PagedTasks,
    SourceOut,
    SubjectList,
    SubjectOut,
    TaskDetail,
    TaskListItem,
    TopicBrief,
    TopicList,
    TopicOut,
    criteria_from_any,
)


# ---------------------------------------------------------------------------
# Сериализация
# ---------------------------------------------------------------------------
def _topic_brief(task: Task) -> TopicBrief:
    return TopicBrief(id=task.topic.id, title=task.topic.title)


def _source_out(task: Task) -> SourceOut | None:
    source = task.source
    if source is None:
        return None
    return SourceOut(
        kind=source.kind,
        label=source.label,
        url=source.url,
        publication_year=source.publication_year,
    )


def task_to_list_item(task: Task) -> TaskListItem:
    """Task → элемент списка. Без ответа/решения/подсказок."""
    return TaskListItem(
        id=task.id,
        exam_type=task.exam_type,
        subject_code=task.subject_code,
        topic=_topic_brief(task),
        exam_number=task.exam_number,
        difficulty=task.difficulty,
        task_type=task.task_type,
        answer_format=task.answer_format,
        statement=task.statement,
        has_formula=bool(task.has_formula),
        unit=task.unit,
        is_verified=bool(task.is_verified),
        source=_source_out(task),
    )


def task_to_detail(task: Task) -> TaskDetail:
    """Task → TaskDetail (для /tasks/{id} и TutorSessionOut.task).

    Не отдаёт correct_answer, solution, hint_ladder, concept_explanation.
    """
    answer = task.answer
    choices: list[ChoiceOut] | None = None
    if task.choices:
        choices = [ChoiceOut(key=str(item.get("key")), text=str(item.get("text", ""))) for item in task.choices]
    criteria = criteria_from_any(answer.criteria) if answer is not None else None
    hint_count = len(answer.hint_ladder) if answer is not None and answer.hint_ladder else 0
    base = task_to_list_item(task)
    return TaskDetail(
        **base.model_dump(),
        choices=choices,
        hint_count=hint_count,
        criteria=criteria,
    )


# ---------------------------------------------------------------------------
# Запросы
# ---------------------------------------------------------------------------
async def list_subjects(db: AsyncSession) -> SubjectList:
    subjects = (await db.scalars(select(Subject).order_by(Subject.id))).all()
    items: list[SubjectOut] = []
    for subject in subjects:
        exams = sorted(subject.exams, key=lambda item: item.id)
        items.append(
            SubjectOut(
                id=subject.id,
                code=subject.code,
                name=subject.name,
                description=subject.description or "",
                exams=[
                    ExamOut(
                        id=exam.id,
                        code=exam.code,
                        exam_type=exam.exam_type,
                        title=exam.title,
                        max_primary_score=exam.max_primary_score,
                        duration_minutes=exam.duration_minutes,
                    )
                    for exam in exams
                ],
            )
        )
    return SubjectList(items=items)


async def list_topics(
    db: AsyncSession,
    *,
    exam_type: str | None = None,
    subject_code: str | None = None,
) -> TopicList:
    counts = (
        select(Task.topic_id.label("topic_id"), func.count(Task.id).label("task_count"))
        .where(Task.is_verified.is_(True))
        .group_by(Task.topic_id)
        .subquery()
    )
    stmt = (
        select(Topic, func.coalesce(counts.c.task_count, 0).label("task_count"))
        .outerjoin(counts, counts.c.topic_id == Topic.id)
        .order_by(Topic.order_index.asc(), Topic.id.asc())
    )
    if exam_type is not None:
        stmt = stmt.where(Topic.exam_type == exam_type)
    if subject_code is not None:
        stmt = stmt.where(Topic.subject_code == subject_code)
    rows = (await db.execute(stmt)).all()
    items = [
        TopicOut(
            id=topic.id,
            code=topic.code,
            title=topic.title,
            description=topic.description or "",
            exam_type=topic.exam_type,
            subject_code=topic.subject_code,
            order_index=topic.order_index,
            task_count=int(task_count or 0),
        )
        for topic, task_count in rows
    ]
    return TopicList(items=items)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def list_tasks(
    db: AsyncSession,
    *,
    exam_type: str | None = None,
    subject_code: str | None = None,
    topic_id: int | None = None,
    difficulty: int | None = None,
    exam_number: int | None = None,
    task_type: str | None = None,
    search: str | None = None,
    page: int = 1,
    size: int = 20,
) -> PagedTasks:
    conditions: list[Any] = [Task.is_verified.is_(True)]
    if exam_type is not None:
        conditions.append(Task.exam_type == exam_type)
    if subject_code is not None:
        conditions.append(Task.subject_code == subject_code)
    if topic_id is not None:
        conditions.append(Task.topic_id == topic_id)
    if difficulty is not None:
        conditions.append(Task.difficulty == difficulty)
    if exam_number is not None:
        conditions.append(Task.exam_number == exam_number)
    if task_type is not None:
        conditions.append(Task.task_type == task_type)
    if search is not None and search.strip():
        pattern = f"%{_escape_like(search.strip())}%"
        conditions.append(Task.statement.ilike(pattern, escape="\\"))

    total = int(await db.scalar(select(func.count()).select_from(Task).where(*conditions)) or 0)
    offset = (page - 1) * size
    rows = (
        await db.scalars(
            select(Task)
            .where(*conditions)
            .order_by(Task.exam_number.asc(), Task.difficulty.asc(), Task.id.asc())
            .offset(offset)
            .limit(size)
        )
    ).all()
    pages = (total + size - 1) // size if total > 0 else 0
    return PagedTasks(
        items=[task_to_list_item(task) for task in rows],
        total=total,
        page=page,
        size=size,
        pages=pages,
    )


async def get_verified_task(db: AsyncSession, task_id: UUID) -> Task | None:
    """Найти проверенное задание по id (ствол/ответ/источник подгружаются selectin)."""
    return await db.scalar(select(Task).where(Task.id == task_id, Task.is_verified.is_(True)))


async def get_verified_task_or_none(db: AsyncSession, task_id: UUID) -> Task | None:
    return await get_verified_task(db, task_id)


__all__ = [
    "get_verified_task",
    "list_subjects",
    "list_tasks",
    "list_topics",
    "task_to_detail",
    "task_to_list_item",
]
