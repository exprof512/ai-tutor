"""HTTP-middleware: request id, лимит размера тела, security headers, access-лог."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any, Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings
from app.core.errors import error_envelope
from app.core.logging import get_logger

logger = get_logger("exam_tutor.http")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_PAYLOAD_TOO_LARGE_BODY = json.dumps(
    error_envelope("payload_too_large", "Тело запроса слишком большое."), ensure_ascii=False
).encode("utf-8")


def _security_headers(is_production: bool, path: str) -> dict[str, str]:
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Cross-Origin-Opener-Policy": "same-origin",
        "X-Permitted-Cross-Domain-Policies": "none",
    }
    if path.startswith("/api/"):
        headers["Cache-Control"] = "no-store"
    if is_production:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers


class RequestContextMiddleware(BaseHTTPMiddleware):
    """X-Request-ID, security headers, access-лог и безопасный 500-envelope."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:  # type: ignore[override]
        settings = get_settings()
        incoming_id = request.headers.get("x-request-id", "")
        request_id = incoming_id if _REQUEST_ID_RE.match(incoming_id) else uuid.uuid4().hex
        request.state.request_id = request_id
        started = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001 - последний рубеж, детали не утекают клиенту
            logger.exception(
                "unhandled_exception",
                extra={
                    "event": "unhandled_exception",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                },
            )
            response = JSONResponse(
                status_code=500,
                content=error_envelope("internal_error", "Внутренняя ошибка сервера."),
            )

        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        response.headers["X-Request-ID"] = request_id
        for header, value in _security_headers(settings.is_production, request.url.path).items():
            response.headers.setdefault(header, value)

        user_id: Any = None
        try:
            user_id = getattr(request.state, "user_id", None)
        except Exception:  # pragma: no cover
            user_id = None

        logger.info(
            "http_request",
            extra={
                "event": "http_request",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
                "client_ip": request.client.host if request.client else None,
                "user_id": str(user_id) if user_id else None,
            },
        )
        return response


class BodySizeLimitMiddleware:
    """Ограничение размера тела запроса (чистый ASGI, до чтения приложением).

    Тела API — небольшие JSON; буферизуем их, проверяем лимит и отдаём
    приложению уже готовый ``http.request``. Для запросов без тела (GET и т.п.)
    ничего не буферизуется.
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int = 1024 * 1024) -> None:
        self.app = app
        self.max_bytes = int(max_bytes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") in {"GET", "HEAD", "OPTIONS", "DELETE"}:
            await self.app(scope, receive, send)
            return

        content_length = None
        for name, value in scope.get("headers", []):
            if name.lower() == b"content-length":
                try:
                    content_length = int(value)
                except (TypeError, ValueError):
                    content_length = None
                break
        if content_length is not None and content_length > self.max_bytes:
            await self._send_too_large(send)
            return

        chunks: list[bytes] = []
        total = 0
        more_body = True
        while more_body:
            message: Message = await receive()
            if message["type"] == "http.disconnect":
                # Клиент ушёл — дальше обработка не имеет смысла.
                return
            if message["type"] != "http.request":
                continue
            body = message.get("body", b"") or b""
            total += len(body)
            if total > self.max_bytes:
                await self._send_too_large(send)
                return
            chunks.append(body)
            more_body = bool(message.get("more_body", False))

        buffered_body = b"".join(chunks)
        delivered = False

        async def replay_receive() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": buffered_body, "more_body": False}
            return {"type": "http.disconnect"}

        await self.app(scope, replay_receive, send)

    async def _send_too_large(self, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(_PAYLOAD_TOO_LARGE_BODY)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": _PAYLOAD_TOO_LARGE_BODY, "more_body": False})


__all__ = ["BodySizeLimitMiddleware", "RequestContextMiddleware"]
