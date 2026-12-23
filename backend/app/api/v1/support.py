"""Поддержка: вложения, обращения, сообщения, закрытие, мета.

Вложения отдаются только владельцу (uploader) или администратору: для
скачивания принимается либо access-токен пользователя-владельца, либо
admin_access-токен администратора.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.v1.deps import CurrentUser, DbSession, get_current_user
from app.api.v1.responses import PROTECTED_RESPONSES
from app.core.errors import AppError, unauthorized
from app.schemas.common import ErrorResponse
from app.schemas.feedback import (
    AttachmentOut,
    SupportMeta,
    TicketCategory,
    TicketCreate,
    TicketDetail,
    TicketList,
    TicketMessageCreate,
    TicketMessageCreated,
    TicketStatus,
    support_meta,
)
from app.services.feedback import (
    attachment_file_path,
    attachment_out,
    close_ticket,
    create_ticket,
    get_attachment_by_id,
    get_attachment_for_user,
    get_ticket_detail,
    list_tickets,
    reply_ticket,
    save_attachment,
)

router = APIRouter(prefix="/support", tags=["support"], responses=PROTECTED_RESPONSES)

# Необязательная авторизация: токен может быть как пользовательским, так и admin.
_optional_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="SupportAttachmentBearer",
    bearerFormat="JWT",
    description="Access-токен владельца вложения или admin_access-токен администратора.",
)


@router.get("/meta", response_model=SupportMeta, summary="Категории, статусы и лимиты поддержки")
async def get_support_meta() -> SupportMeta:
    """Статическая мета (без авторизации; не содержит пользовательских данных)."""
    return support_meta()


@router.post(
    "/attachments",
    response_model=AttachmentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Загрузить вложение (PNG/JPEG/WebP/PDF, до 5 МБ)",
    responses={
        413: {"model": ErrorResponse, "description": "Файл больше 5 МБ."},
        415: {"model": ErrorResponse, "description": "Недопустимый тип файла (magic bytes)."},
    },
)
async def upload_attachment(
    user: CurrentUser,
    db: DbSession,
    file: UploadFile = File(..., description="Файл: png, jpeg, webp или pdf (до 5 МБ)."),
) -> AttachmentOut:
    row = await save_attachment(db, user, file)
    return attachment_out(row)


@router.get(
    "/attachments/{attachment_id}",
    response_class=FileResponse,
    summary="Скачать вложение (владелец или администратор)",
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "Файл вложения."},
        404: {"model": ErrorResponse, "description": "Вложение не найдено (в т.ч. чужое)."},
    },
)
async def download_attachment(
    attachment_id: uuid.UUID,
    request: Request,
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_optional_bearer)],
) -> FileResponse:
    if credentials is None or not credentials.credentials:
        raise unauthorized("Требуется авторизация: access-токен владельца или admin-токен.")
    token = credentials.credentials

    # 1) admin-токен (валидный) → доступ к любому вложению.
    from app.api.v1.admin import resolve_admin_from_token

    admin = await resolve_admin_from_token(db, token)
    if admin is not None:
        row = await get_attachment_by_id(db, attachment_id)
    else:
        # 2) обычный access-токен → только владелец; чужие/несуществующие → 404.
        user = await get_current_user(request, credentials, db)
        row = await get_attachment_for_user(db, user, attachment_id)

    path = attachment_file_path(row)
    return FileResponse(
        path,
        media_type=row.content_type,
        filename=row.filename,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )


@router.post(
    "/tickets",
    response_model=TicketDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Создать обращение в поддержку",
    responses={
        404: {"model": ErrorResponse, "description": "Задание/сессия/вложение не найдены."},
        409: {"model": ErrorResponse, "description": "Дубликат обращения (duplicate_ticket)."},
        429: {"model": ErrorResponse, "description": "Дневной лимит обращений (Retry-After)."},
    },
)
async def post_ticket(payload: TicketCreate, user: CurrentUser, db: DbSession) -> TicketDetail:
    return await create_ticket(db, user, payload)


@router.get("/tickets", response_model=TicketList, summary="Мои обращения")
async def get_tickets(
    user: CurrentUser,
    db: DbSession,
    status: TicketStatus | None = Query(default=None),
    category: TicketCategory | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> TicketList:
    return await list_tickets(
        db, user, status=status, category=category, limit=limit, offset=offset
    )


@router.get(
    "/tickets/{ticket_id}",
    response_model=TicketDetail,
    summary="Обращение: переписка и вложения (без внутренних заметок)",
    responses={404: {"model": ErrorResponse, "description": "Обращение не найдено (в т.ч. чужое)."}},
)
async def get_ticket(
    ticket_id: uuid.UUID, user: CurrentUser, db: DbSession
) -> TicketDetail:
    return await get_ticket_detail(db, user, ticket_id)


@router.post(
    "/tickets/{ticket_id}/messages",
    response_model=TicketMessageCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Ответить в обращении",
    responses={
        404: {"model": ErrorResponse, "description": "Обращение/вложение не найдены."},
        409: {"model": ErrorResponse, "description": "Обращение закрыто (ticket_closed)."},
    },
)
async def post_ticket_message(
    ticket_id: uuid.UUID,
    payload: TicketMessageCreate,
    user: CurrentUser,
    db: DbSession,
) -> TicketMessageCreated:
    return await reply_ticket(db, user, ticket_id, payload)


@router.post(
    "/tickets/{ticket_id}/close",
    response_model=TicketDetail,
    summary="Закрыть своё обращение",
    responses={404: {"model": ErrorResponse, "description": "Обращение не найдено."}},
)
async def post_close_ticket(
    ticket_id: uuid.UUID, user: CurrentUser, db: DbSession
) -> TicketDetail:
    return await close_ticket(db, user, ticket_id)


__all__ = ["router"]
