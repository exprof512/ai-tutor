"""Маршруты аутентификации: /auth/*."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import AUTH_RESPONSES
from app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
)
from app.schemas.common import ErrorResponse
from app.services.auth import login_user, logout_user, refresh_auth, register_user

router = APIRouter(prefix="/auth", tags=["auth"], responses=AUTH_RESPONSES)


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Регистрация",
    responses={409: {"model": ErrorResponse, "description": "Email уже зарегистрирован."}},
)
async def register(payload: RegisterRequest, db: DbSession) -> AuthResponse:
    """Создать аккаунт и вернуть пару access/refresh токенов."""
    return await register_user(db, payload)


@router.post(
    "/login",
    response_model=AuthResponse,
    summary="Вход",
    responses={401: {"model": ErrorResponse, "description": "Неверный email или пароль."}},
)
async def login(payload: LoginRequest, db: DbSession) -> AuthResponse:
    """Войти по email и паролю. Ошибка не раскрывает, что именно неверно."""
    return await login_user(db, payload)


@router.post(
    "/refresh",
    response_model=AuthResponse,
    summary="Обновить пару токенов (ротация refresh)",
    responses={401: {"model": ErrorResponse, "description": "Refresh-токен недействителен или отозван."}},
)
async def refresh(payload: RefreshRequest, db: DbSession) -> AuthResponse:
    """Отозвать старый refresh и выдать новую пару access/refresh."""
    return await refresh_auth(db, payload)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Выход (отзыв refresh)",
    responses={401: {"model": ErrorResponse, "description": "Требуется access-токен."}},
)
async def logout(payload: LogoutRequest, user: CurrentUser, db: DbSession) -> Response:
    """Идемпотентно отозвать refresh, если он принадлежит текущему пользователю."""
    await logout_user(db, user, payload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
