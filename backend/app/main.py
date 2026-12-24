"""Точка входа FastAPI: приложение, middleware, обработчики ошибок, lifespan."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.health import router as health_router
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import (
    AppError,
    error_envelope,
    validation_details,
)
from app.core.logging import configure_logging, get_logger
from app.core.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from app.core.rate_limit import RateLimitMiddleware, shutdown_limiter
from app.db.session import dispose_engine

logger = get_logger("exam_tutor.app")

API_DESCRIPTION = """
ЭкзамТьютор — подготовка к ОГЭ/ЕГЭ по математике: каталог проверенных заданий,
детерминированная проверка ответов, адаптивная диагностика, индивидуальный
план, ИИ-тьютор с опорой на официальные материалы ФИПИ и прогресс с
индикатором готовности (не прогнозом балла).

* Все ошибки — в едином формате `{"error": {"code", "message", "details"?}}`.
* Аутентификация — `Authorization: Bearer <access_token>`; refresh-токены
  ротируются.
* Время — ISO 8601 UTC.
""".strip()

OPENAPI_TAGS = [
    {"name": "auth", "description": "Регистрация, вход, refresh-ротация, выход."},
    {"name": "users", "description": "Пользователь, профиль подготовки, удаление аккаунта."},
    {"name": "catalog", "description": "Предметы, темы, задания (без ответов и решений)."},
    {"name": "attempts", "description": "Самостоятельная проверка ответа и запись попытки."},
    {"name": "diagnostics", "description": "Адаптивная диагностика: 10 вопросов, 900 секунд."},
    {"name": "study-plan", "description": "Индивидуальный план и его обновление."},
    {"name": "progress", "description": "Статистика и индикатор готовности с gating."},
    {"name": "AI Tutor", "description": "ИИ-тьютор (learning/practice); в exam — только попытки."},
    {"name": "RAG", "description": "Поиск по официальным материалам ФИПИ (служебный маршрут)."},
    {"name": "health", "description": "Liveness/readiness."},
]


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = getattr(app.state, "settings", None) or get_settings()
    logger.info("startup", extra={"event": "startup", **settings.safe_summary()})
    if not settings.is_production and settings.signing_key == "":
        logger.warning("no_jwt_secret_configured")
    if settings.seed_on_startup:
        try:
            from app.db.seed import seed_all
            from app.db.session import async_session_factory

            async with async_session_factory() as session:
                report = await seed_all(session, commit=True)
            logger.info(
                "startup_seed_done",
                extra={
                    "event": "startup_seed_done",
                    "topics": report.topics,
                    "tasks": report.tasks,
                    "rag_documents": report.rag_documents,
                    "rag_chunks": report.rag_chunks,
                },
            )
        except Exception as exc:  # noqa: BLE001 - старт не должен падать из-за сида
            logger.exception("startup_seed_failed", extra={"event": "startup_seed_failed", "error": type(exc).__name__})
    # Extension v2: сверка подписок при старте (продления mock/истечения).
    # Best-effort: ошибка не должна мешать запуску API.
    if settings.billing_enabled:
        try:
            from app.db.session import async_session_factory
            from app.services.billing import reconcile_due_subscriptions

            async with async_session_factory() as reconcile_session:
                reconcile_summary = await reconcile_due_subscriptions(reconcile_session)
            logger.info(
                "billing_reconcile_done",
                extra={"event": "billing_reconcile_done", "summary": str(reconcile_summary)[:300]},
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "billing_reconcile_failed",
                extra={"event": "billing_reconcile_failed", "error": type(exc).__name__},
            )
    else:
        logger.info("billing_disabled", extra={"event": "billing_disabled", "mode": "free_release"})
    try:
        yield
    finally:
        try:
            await shutdown_limiter()
        finally:
            await dispose_engine()
        logger.info("shutdown", extra={"event": "shutdown"})


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_envelope(),
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        details = validation_details(exc.errors())
        return JSONResponse(
            status_code=422,
            content=error_envelope(
                "validation_error",
                "Проверьте правильность заполнения полей.",
                details,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        status_code = int(exc.status_code)
        detail = exc.detail if isinstance(exc.detail, str) else None
        code_map = {
            400: "bad_request",
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            405: "bad_request",
            409: "conflict",
            413: "payload_too_large",
            429: "rate_limited",
        }
        default_messages = {
            400: "Некорректный запрос.",
            401: "Требуется авторизация.",
            403: "Доступ запрещён.",
            404: "Ресурс не найден.",
            405: "Метод не поддерживается.",
            409: "Конфликт состояния ресурса.",
            413: "Тело запроса слишком большое.",
            429: "Слишком много запросов. Попробуйте позже.",
        }
        code = code_map.get(status_code, "bad_request" if status_code < 500 else "internal_error")
        message = default_messages.get(status_code, "Ошибка запроса.")
        # Технические detail'ы Starlette (например, "Not Found") не показываем как есть.
        if detail and status_code not in (404, 405):
            message = detail
        headers: dict[str, str] = {}
        if exc.headers:
            headers.update({str(k): str(v) for k, v in exc.headers.items()})
        if status_code == 401 and "WWW-Authenticate" not in headers:
            headers["WWW-Authenticate"] = "Bearer"
        return JSONResponse(
            status_code=status_code,
            content=error_envelope(code, message),
            headers=headers or None,
        )

    @app.exception_handler(Exception)
    async def _unhandled_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_exception", extra={"event": "unhandled_exception", "error": type(exc).__name__})
        return JSONResponse(
            status_code=500,
            content=error_envelope("internal_error", "Внутренняя ошибка сервера."),
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Фабрика приложения (используется тестами и uvicorn)."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, json_logs=settings.log_json)

    app = FastAPI(
        title="ЭкзамТьютор API",
        description=API_DESCRIPTION,
        version=settings.app_version,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
        openapi_tags=OPENAPI_TAGS,
        lifespan=_lifespan,
        contact={"name": "ЭкзамТьютор"},
        license_info={"name": "Proprietary"},
    )
    app.state.settings = settings

    # --- Middleware (порядок: CORS снаружи, затем request-id/security, rate limit, body limit) ---
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(RequestContextMiddleware)
    origins = settings.cors_origins_list
    allow_all = "*" in origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if allow_all else origins,
        allow_credentials=False if allow_all else True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Request-ID",
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
        ],
    )

    _register_exception_handlers(app)

    # Release 1.0: в бесплатном режиме платёжные/подписочные API недоступны.
    @app.middleware("http")
    async def _billing_disabled_guard(request: Request, call_next: Any):
        if not settings.billing_enabled:
            path = request.url.path.rstrip("/")
            billing_prefix = settings.api_v1_prefix.rstrip("/") + "/billing"
            admin_prefix = settings.api_v1_prefix.rstrip("/") + "/admin"
            blocked = path == billing_prefix or path.startswith(billing_prefix + "/")
            blocked = blocked or path in {
                admin_prefix + "/plans",
                admin_prefix + "/subscriptions",
                admin_prefix + "/billing/reconcile",
            } or path.startswith(admin_prefix + "/plans/") or path.startswith(admin_prefix + "/subscriptions/")
            if blocked:
                return JSONResponse(
                    status_code=403,
                    content=error_envelope(
                        "billing_disabled",
                        "Платежи и подписки отключены: «ЭкзамТьютор» сейчас полностью бесплатный.",
                    ),
                )
        return await call_next(request)

    app.include_router(health_router)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    # Отдельное веб-приложение администратора: GET /admin (SPA), /admin/assets/*.
    from app.admin_web_router import router as admin_web_router

    app.include_router(admin_web_router)
    return app


app = create_app()


__all__ = ["app", "create_app"]
