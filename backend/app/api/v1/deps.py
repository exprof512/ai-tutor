"""Общие зависимости FastAPI: сессия БД и текущий пользователь."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import unauthorized
from app.core.security import TokenError, decode_access_token
from app.db.session import async_session_factory
from app.models import User

# Swagger UI: кнопка Authorize с Bearer JWT.
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="BearerAuth",
    bearerFormat="JWT",
    description="JWT access-токен: `Authorization: Bearer <access_token>`.",
)


async def get_db() -> AsyncIterator[AsyncSession]:
    """Сессия БД на запрос. Commit/rollback — ответственность сервиса/роута."""
    async with async_session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Проверить access-токен и вернуть пользователя. 401 — единый unauthorized."""
    if credentials is None or not credentials.credentials:
        raise unauthorized("Требуется авторизация. Передайте access-токен в заголовке Authorization.")
    try:
        claims = decode_access_token(credentials.credentials)
        user_id = claims.user_id
    except (TokenError, ValueError):
        raise unauthorized("Токен недействителен или истёк. Обновите access-токен.")
    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        raise unauthorized("Токен недействителен: пользователь не найден или деактивирован.")
    request.state.user_id = str(user.id)
    return user


DbSession = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]

__all__ = [
    "CurrentUser",
    "DbSession",
    "bearer_scheme",
    "get_current_user",
    "get_db",
]
