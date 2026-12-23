"""Маршруты пользователя: /users/me, профиль, удаление аккаунта."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.responses import PROTECTED_RESPONSES
from app.schemas.common import ErrorResponse
from app.schemas.users import ProfileUpdateRequest, UserMe, UserProfileOut, UserUpdateRequest
from app.services.users import delete_account, update_user, upsert_profile

router = APIRouter(prefix="/users", tags=["users"], responses=PROTECTED_RESPONSES)


@router.get("/me", response_model=UserMe, summary="Текущий пользователь и профиль")
async def get_me(user: CurrentUser) -> UserMe:
    return UserMe.from_orm_user(user)


@router.patch(
    "/me",
    response_model=UserMe,
    summary="Изменить отображаемое имя",
    responses={422: {"model": ErrorResponse, "description": "Нужно хотя бы одно поле (display_name)."}},
)
async def patch_me(payload: UserUpdateRequest, user: CurrentUser, db: DbSession) -> UserMe:
    return await update_user(db, user, payload)


@router.put(
    "/me/profile",
    response_model=UserProfileOut,
    summary="Создать или обновить профиль подготовки",
    responses={
        422: {"model": ErrorResponse, "description": "Ошибка валидации полей профиля или неизвестный предмет/экзамен."}
    },
)
async def put_profile(
    payload: ProfileUpdateRequest, user: CurrentUser, db: DbSession
) -> UserProfileOut:
    return await upsert_profile(db, user, payload)


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Удалить аккаунт и все пользовательские данные",
)
async def delete_me(user: CurrentUser, db: DbSession) -> Response:
    await delete_account(db, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
