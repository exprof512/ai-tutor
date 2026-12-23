"""RAG-маршруты: GET /api/v1/rag/search (docs/API.md §8).

Только аутентифицированный пользователь; AI-лимит не применяется (это не
AI-вызов). Фильтры: q, exam_type (если не задан — из профиля/темы),
subject_code (math), topic_code → title темы, limit 1–10.

При недоступном Qdrant/эмбеддере возвращает 200 с ``items=[]`` (graceful),
в лог — warning; это отладочный/служебный маршрут, тьютор тоже продолжает
работу без RAG-контекста.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.v1.deps import CurrentUser, DbSession
from app.core.errors import AppError
from app.models import Topic
from app.schemas.rag import RagSearchResponse
from app.services.rag.service import RAGService, get_rag_service

router = APIRouter(prefix="/rag", tags=["RAG"])


def _profile_defaults(user: CurrentUser) -> tuple[str | None, str | None]:
    """(exam_type, subject_code) из профиля, если доступны."""
    try:
        profile = user.profile
    except Exception:  # noqa: BLE001
        profile = None
    if profile is None:
        return None, None
    return getattr(profile, "exam_type", None), getattr(profile, "subject_code", None)


@router.get(
    "/search",
    response_model=RagSearchResponse,
    summary="Поиск по проверенным фрагментам ФИПИ (RAG)",
)
async def rag_search(
    user: CurrentUser,
    db: DbSession,
    q: str = Query(min_length=3, max_length=500, description="Поисковый запрос, 3–500 символов"),
    exam_type: Literal["oge", "ege"] | None = Query(default=None),
    subject_code: str | None = Query(default=None, max_length=32),
    topic_code: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=4, ge=1, le=10),
    rag_service: RAGService = Depends(get_rag_service),
) -> RagSearchResponse:
    query = (q or "").strip()
    if len(query) < 3:
        raise AppError(
            "validation_error",
            "Проверьте правильность заполнения полей.",
            422,
            details=[{"field": "query.q", "message": "Запрос должен содержать минимум 3 символа."}],
        )
    profile_exam, profile_subject = _profile_defaults(user)

    topic_title: str | None = None
    subject = (subject_code or profile_subject or "math").strip() or "math"
    resolved_exam = exam_type or (profile_exam if profile_exam in {"oge", "ege"} else None)

    if topic_code:
        topic = await db.scalar(select(Topic).where(Topic.code == topic_code))
        if topic is None:
            raise AppError("topic_not_found", "Тема не найдена.", 404)
        if resolved_exam is None:
            resolved_exam = topic.exam_type
        if exam_type is not None and topic.exam_type != exam_type:
            raise AppError("topic_not_found", "Тема не найдена для указанного экзамена.", 404)
        topic_title = topic.title
        subject = topic.subject_code or subject

    if resolved_exam not in {"oge", "ege"}:
        raise AppError(
            "validation_error",
            "Проверьте правильность заполнения полей.",
            422,
            details=[
                {
                    "field": "query.exam_type",
                    "message": "Укажите exam_type=oge|ege или заполните профиль.",
                }
            ],
        )

    chunks = await rag_service.search(
        query,
        exam_type=resolved_exam,
        subject_code=subject,
        topic=topic_title,
        limit=limit,
    )
    return RagSearchResponse(query=query, items=rag_service.search_items(chunks))


__all__ = ["router"]
