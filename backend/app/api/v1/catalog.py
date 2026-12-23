"""Маршруты каталога: /subjects, /topics, /tasks, /tasks/{id}."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.core.errors import not_found
from app.schemas.catalog import PagedTasks, SubjectList, TaskDetail, TopicList
from app.schemas.common import ErrorResponse
from app.services.catalog import (
    get_verified_task,
    list_subjects,
    list_tasks,
    list_topics,
    task_to_detail,
)

router = APIRouter(tags=["catalog"], responses=PROTECTED_RESPONSES)


@router.get("/subjects", response_model=SubjectList, summary="Предметы и экзамены")
async def get_subjects(user: CurrentUser, db: DbSession) -> SubjectList:
    return await list_subjects(db)


@router.get("/topics", response_model=TopicList, summary="Темы кодификатора")
async def get_topics(
    user: CurrentUser,
    db: DbSession,
    exam_type: Literal["oge", "ege"] | None = Query(default=None, description="Тип экзамена"),
    subject_code: str | None = Query(default=None, min_length=1, max_length=32),
) -> TopicList:
    return await list_topics(db, exam_type=exam_type, subject_code=subject_code)


@router.get("/tasks", response_model=PagedTasks, summary="Каталог проверенных заданий")
async def get_tasks(
    user: CurrentUser,
    db: DbSession,
    exam_type: Literal["oge", "ege"] | None = Query(default=None),
    subject_code: str | None = Query(default=None, min_length=1, max_length=32),
    topic_id: int | None = Query(default=None, ge=1),
    difficulty: int | None = Query(default=None, ge=1, le=5),
    exam_number: int | None = Query(default=None, ge=1),
    task_type: Literal["single_choice", "short_answer", "open_response"] | None = Query(default=None),
    search: str | None = Query(default=None, max_length=100, description="Поиск по тексту условия"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=50),
) -> PagedTasks:
    return await list_tasks(
        db,
        exam_type=exam_type,
        subject_code=subject_code,
        topic_id=topic_id,
        difficulty=difficulty,
        exam_number=exam_number,
        task_type=task_type,
        search=search,
        page=page,
        size=size,
    )


@router.get(
    "/tasks/{task_id}",
    response_model=TaskDetail,
    summary="Задание: условие, варианты, источник (без ответа и решения)",
    responses={404: {"model": ErrorResponse, "description": "Задание не найдено."}},
)
async def get_task(task_id: UUID, user: CurrentUser, db: DbSession) -> TaskDetail:
    task = await get_verified_task(db, task_id)
    if task is None:
        raise not_found("task_not_found", "Задание не найдено.")
    return task_to_detail(task)


__all__ = ["router"]
