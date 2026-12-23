"""Отдача Admin SPA (отдельное веб-приложение) на ``/admin``.

Подключается БЕЗ префикса ``/api/v1``::

    from app.admin_web_router import router as admin_web_router
    app.include_router(admin_web_router)

Маршруты:
* ``GET /admin``      → 307 redirect на ``/admin/``;
* ``GET /admin/``     → ``backend/admin_web/index.html`` (CSP, no-store);
* ``GET /admin/assets/{path}`` → статические файлы из ``backend/admin_web``
  (app.js, styles.css, favicon.svg); path traversal запрещён.

SPA не использует внешние CDN/сеть: только локальные ассеты, CSP без inline.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.core.config import BACKEND_DIR

ADMIN_WEB_DIR = (BACKEND_DIR / "admin_web").resolve()

router = APIRouter(include_in_schema=False)

_ASSET_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}

_HTML_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data: blob:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)

_CSP_HEADERS = {
    "Content-Security-Policy": _HTML_CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache, no-store, must-revalidate",
}


def _asset_file(relative_path: str) -> Path | None:
    """Безопасно разрешить путь внутри admin_web (никакого выхода за каталог)."""
    if not relative_path or "\x00" in relative_path:
        return None
    raw = relative_path.replace("\\", "/")
    if raw.startswith("/") or ".." in raw.split("/"):
        return None
    base = ADMIN_WEB_DIR
    candidate = (base / raw).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


def _asset_response(path: Path, *, html: bool = False) -> FileResponse:
    media_type = _ASSET_TYPES.get(path.suffix.lower(), "application/octet-stream")
    headers = dict(_CSP_HEADERS)
    if not html:
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'self'"
        headers["Cache-Control"] = "no-cache"
    return FileResponse(path, media_type=media_type, headers=headers)


@router.get("/admin", include_in_schema=False)
async def admin_redirect() -> RedirectResponse:
    """``/admin`` → ``/admin/`` (относительный редирект сохраняет схему/хост)."""
    return RedirectResponse(url="/admin/", status_code=307)


@router.get("/admin/", include_in_schema=False)
async def admin_index() -> Response:
    index = ADMIN_WEB_DIR / "index.html"
    if not index.is_file():  # pragma: no cover - защита от неполной поставки
        return Response(
            content="Admin SPA не установлена (backend/admin_web/index.html отсутствует).",
            status_code=503,
            media_type="text/plain; charset=utf-8",
        )
    return _asset_response(index.resolve(), html=True)


@router.get("/admin/assets/{asset_path:path}", include_in_schema=False)
async def admin_asset(asset_path: str) -> Response:
    file_path = _asset_file(asset_path)
    if file_path is None:
        return Response(content="Not Found", status_code=404, media_type="text/plain")
    return _asset_response(file_path)


@router.get("/admin/favicon.ico", include_in_schema=False)
async def admin_favicon() -> Response:
    file_path = _asset_file("favicon.svg")
    if file_path is None:
        return Response(status_code=204)
    return _asset_response(file_path)


__all__ = ["ADMIN_WEB_DIR", "router"]
