"""Health-маршруты: /healthz (liveness) и /readyz (readiness с проверками)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import async_session_factory

logger = get_logger("exam_tutor.health")

router = APIRouter(tags=["health"])


@router.get("/healthz", summary="Liveness (без зависимостей)")
async def healthz() -> dict[str, Any]:
    settings = get_settings()
    return {"status": "ok", "service": settings.app_name, "version": settings.app_version}


async def _check_database() -> bool:
    try:
        async def _probe() -> None:
            async with async_session_factory() as session:
                await session.execute(text("SELECT 1"))

        await asyncio.wait_for(_probe(), timeout=3.0)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("readiness_database_failed", extra={"event": "readiness_db_failed", "error": type(exc).__name__})
        return False


async def _check_redis() -> bool | None:
    settings = get_settings()
    if not settings.redis_url.strip():
        return None
    try:
        from redis.asyncio import from_url

        client = from_url(
            settings.redis_url,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
            decode_responses=True,
        )
        try:
            await asyncio.wait_for(client.ping(), timeout=1.5)
            return True
        finally:
            await client.aclose()
    except Exception:  # noqa: BLE001
        return False


def _check_qdrant_local(path: str) -> bool | None:
    from pathlib import Path

    if not path:
        return None
    directory = Path(path)
    if not directory.exists():
        return None
    try:
        from qdrant_client import QdrantClient

        client = QdrantClient(path=str(directory))
        try:
            client.get_collections()
            return True
        finally:
            client.close()
    except Exception:  # noqa: BLE001 - local lock/format issues → считаем неизвестным
        return None


async def _check_qdrant() -> bool | None:
    settings = get_settings()
    if settings.qdrant_url.strip():
        try:
            headers = {}
            if settings.qdrant_api_key:
                headers["api-key"] = settings.qdrant_api_key
            async with httpx.AsyncClient(timeout=1.5) as client:
                response = await client.get(
                    f"{settings.qdrant_url.rstrip('/')}/collections", headers=headers
                )
            return response.status_code < 500
        except Exception:  # noqa: BLE001
            return False
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_check_qdrant_local, settings.qdrant_path), timeout=2.0
        )
    except Exception:  # noqa: BLE001
        return None


@router.get("/readyz", summary="Readiness: БД обязательна, Redis/Qdrant — по возможности")
async def readyz() -> JSONResponse:
    settings = get_settings()
    database = await _check_database()
    redis_ok = await _check_redis() if database else (None if not settings.redis_url else False)
    qdrant_ok = await _check_qdrant() if database else (None if not settings.qdrant_url else False)
    checks = {
        "database": database,
        "redis": redis_ok,
        "qdrant": qdrant_ok,
        "ai_configured": bool(settings.ai_configured),
    }
    degraded = (not database) or (redis_ok is False) or (qdrant_ok is False)
    status = "degraded" if degraded else "ready"
    payload = {"status": status, "checks": checks}
    if not database:
        return JSONResponse(status_code=503, content=payload)
    return JSONResponse(status_code=200, content=payload)


__all__ = ["router"]
