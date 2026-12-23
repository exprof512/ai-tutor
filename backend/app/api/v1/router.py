"""Корневой роутер /api/v1: подключает все доменные маршруты."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    admin,
    ai_reports,
    attempts,
    auth,
    billing,
    catalog,
    diagnostics,
    family,
    feedback,
    history,
    notifications,
    progress,
    reviews,
    study_plan,
    support,
    users,
)
from app.core.logging import get_logger

logger = get_logger("exam_tutor.router")

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(catalog.router)
api_router.include_router(attempts.router)
api_router.include_router(diagnostics.router)
api_router.include_router(study_plan.router)
api_router.include_router(progress.router)
# Extension v2: family/parent, history, notifications, billing, feedback/support/admin.
api_router.include_router(family.router)
api_router.include_router(history.router)
api_router.include_router(notifications.router)
api_router.include_router(billing.router)
api_router.include_router(feedback.router)
api_router.include_router(reviews.router)
api_router.include_router(support.router)
api_router.include_router(ai_reports.router)
api_router.include_router(admin.router)

# AI-тьютор и RAG принадлежат ai-rag. Импортируем безопасно, чтобы backend-core
# мог работать и тестироваться до/без их появления; к финалу файлы существуют.
try:
    from app.api.v1 import rag as rag_routes
    from app.api.v1 import tutor as tutor_routes

    api_router.include_router(tutor_routes.router)
    api_router.include_router(rag_routes.router)
except ImportError as exc:  # pragma: no cover - только при отсутствии модулей ai-rag
    logger.warning(
        "ai_routers_not_connected",
        extra={"event": "ai_routers_not_connected", "error": str(exc)},
    )

__all__ = ["api_router"]
