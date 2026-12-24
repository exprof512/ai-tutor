"""Обратная связь, отзывы, вложения, обращения поддержки и жалобы на AI.

Сервис пользовательских сценариев (ученик/родитель). Административные
операции — в ``app/services/admin_support.py``. Все проверки владения
выполняются здесь: чужие объекты дают 404 (не раскрываем существование).
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BACKEND_DIR
from app.core.errors import AppError, conflict, not_found, validation_error
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import (
    AiErrorReport,
    AiQualityEvent,
    AppReview,
    Feedback,
    SupportAttachment,
    SupportMessage,
    SupportTicket,
    Task,
    TutorMessage,
    TutorSession,
    User,
)
from app.schemas.feedback import (
    AI_REPORT_DAILY_LIMIT,
    ATTACHMENTS_PER_MESSAGE,
    ATTACHMENT_MAX_BYTES,
    FEEDBACK_DAILY_LIMIT,
    REVIEW_DAILY_LIMIT,
    TICKET_DAILY_LIMIT,
    AiReportContextOut,
    AiReportCreate,
    AiReportCreateResponse,
    AiReportList,
    AiReportOut,
    AttachmentOut,
    FeedbackCreate,
    FeedbackList,
    FeedbackOut,
    ReviewCreate,
    ReviewList,
    ReviewOut,
    TicketCreate,
    TicketDetail,
    TicketList,
    TicketListItem,
    TicketMessageCreate,
    TicketMessageCreated,
    TicketMessageOut,
)

logger = get_logger("exam_tutor.feedback")

# ---------------------------------------------------------------------------
# Лимиты и вспомогательные функции времени
# ---------------------------------------------------------------------------
TICKET_DUPLICATE_WINDOW_MINUTES = 5
TICKET_PREVIEW_LENGTH = 180
AI_REPORT_CONTEXT_VERSION = "v1"
AI_REPORT_TICKET_SUBJECT = "Жалоба на ответ ИИ"
AI_REPORT_TICKET_CATEGORY = "ai_answer"
AI_REPORT_DEFAULT_DESCRIPTION = "Пользователь не оставил пояснений."
AI_REPORT_MESSAGE_BODY_LIMIT = 4000
AI_REPORT_SOURCES_BODY_LIMIT = 2000
AI_REPORT_TASK_BODY_LIMIT = 300

_TICKET_NUMBER_RE = re.compile(r"^ET-(\d{4})-(\d{6,})$")


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def day_start(now: datetime | None = None) -> datetime:
    """Начало текущих суток UTC (для дневных лимитов)."""
    current = _ensure_utc(now or utcnow()) or utcnow()
    return current.replace(hour=0, minute=0, second=0, microsecond=0)


def seconds_until_next_day(now: datetime | None = None) -> int:
    current = _ensure_utc(now or utcnow()) or utcnow()
    start = day_start(current)
    return max(1, int((start + timedelta(days=1) - current).total_seconds()))


async def _enforce_daily_cap(
    db: AsyncSession,
    model: Any,
    user_id: uuid.UUID,
    limit: int,
    *,
    what: str,
    now: datetime | None = None,
) -> None:
    """429 rate_limited с Retry-After, если дневной лимит исчерпан."""
    current = _ensure_utc(now or utcnow()) or utcnow()
    used = await db.scalar(
        select(func.count())
        .select_from(model)
        .where(model.user_id == user_id, model.created_at >= day_start(current))
    )
    if int(used or 0) >= int(limit):
        retry_after = seconds_until_next_day(current)
        raise AppError(
            "rate_limited",
            f"Дневной лимит исчерпан: {what} — не более {limit} в сутки. Попробуйте завтра.",
            429,
            details=[
                {"field": "limit", "message": str(limit)},
                {"field": "retry_after_seconds", "message": str(retry_after)},
            ],
            headers={"Retry-After": str(retry_after)},
        )


def _clean_message(value: str) -> str:
    return " ".join(value.split())


def _preview(body: str | None, limit: int = TICKET_PREVIEW_LENGTH) -> str | None:
    if not body:
        return None
    text = " ".join(body.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


async def _commit(db: AsyncSession) -> None:
    """Commit с откатом при ошибке целостности (не оставляем «грязную» сессию)."""
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise


# ---------------------------------------------------------------------------
# Вложения (support_attachments, файлы вне webroot)
# ---------------------------------------------------------------------------
def upload_dir() -> Path:
    """Каталог загрузок: ``UPLOAD_DIR`` или ``backend/data/uploads``."""
    raw = os.getenv("UPLOAD_DIR", "").strip()
    if raw:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = (BACKEND_DIR / path).resolve()
    else:
        path = BACKEND_DIR / "data" / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _detect_file_type(data: bytes) -> tuple[str, str] | None:
    """Определить тип по magic bytes. Возвращает (content_type, extension)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    if data.startswith(b"%PDF-"):
        return "application/pdf", ".pdf"
    return None


def _safe_display_filename(raw: str | None) -> str:
    """Только имя файла для показа; храним под случайным ключом."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '"\r\n\t<>')
    name = name.strip().strip(".") or "file"
    if len(name) > 255:
        stem, ext = os.path.splitext(name)
        name = stem[: 255 - len(ext)] + ext
    return name


def _attachment_path(storage_key: str) -> Path:
    base = upload_dir().resolve()
    path = (base / storage_key).resolve()
    if path.parent != base:
        raise not_found("attachment_not_found", "Вложение не найдено.")
    return path


async def save_attachment(db: AsyncSession, user: User, upload: UploadFile) -> SupportAttachment:
    """Проверить magic bytes/размер и сохранить файл + метаданные."""
    raw_name = getattr(upload, "filename", None)
    try:
        data = await upload.read(ATTACHMENT_MAX_BYTES + 1)
    finally:
        try:
            await upload.close()
        except Exception:  # pragma: no cover - закрытие временного файла
            pass
    if not data:
        raise AppError("empty_file", "Файл пустой.", 422)
    if len(data) > ATTACHMENT_MAX_BYTES:
        raise AppError(
            "file_too_large",
            f"Файл слишком большой: максимум {ATTACHMENT_MAX_BYTES // (1024 * 1024)} МБ.",
            413,
        )
    detected = _detect_file_type(data)
    if detected is None:
        raise AppError(
            "unsupported_file_type",
            "Неподдерживаемый тип файла. Допустимы PNG, JPEG, WebP и PDF.",
            415,
        )
    content_type, ext = detected
    display_name = _safe_display_filename(raw_name)
    storage_key = f"{uuid.uuid4().hex}{ext}"
    path = _attachment_path(storage_key)
    path.write_bytes(data)
    row = SupportAttachment(
        user_id=user.id,
        filename=display_name,
        content_type=content_type,
        size_bytes=len(data),
        storage_key=storage_key,
        created_at=utcnow(),
    )
    db.add(row)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        try:
            path.unlink(missing_ok=True)
        except OSError:  # pragma: no cover
            pass
        raise
    logger.info(
        "support_attachment_saved",
        extra={"event": "support_attachment_saved", "user_id": str(user.id), "attachment_id": str(row.id)},
    )
    return row


async def get_attachment_for_user(db: AsyncSession, user: User, attachment_id: uuid.UUID) -> SupportAttachment:
    """Вложение, принадлежащее пользователю (чужие → 404)."""
    row = await db.scalar(
        select(SupportAttachment).where(
            SupportAttachment.id == attachment_id, SupportAttachment.user_id == user.id
        )
    )
    if row is None:
        raise not_found("attachment_not_found", "Вложение не найдено.")
    return row


async def get_attachment_by_id(db: AsyncSession, attachment_id: uuid.UUID) -> SupportAttachment:
    row = await db.scalar(select(SupportAttachment).where(SupportAttachment.id == attachment_id))
    if row is None:
        raise not_found("attachment_not_found", "Вложение не найдено.")
    return row


def attachment_file_path(row: SupportAttachment) -> Path:
    """Путь к файлу вложения; отсутствие файла → 404."""
    path = _attachment_path(row.storage_key)
    if not path.is_file():
        raise not_found("attachment_not_found", "Файл вложения не найден.")
    return path


def attachment_out(row: SupportAttachment) -> AttachmentOut:
    return AttachmentOut(
        id=row.id,
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        created_at=row.created_at,
    )


async def _load_owned_attachments(
    db: AsyncSession, user_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> list[SupportAttachment]:
    """Проверить, что все вложения существуют и принадлежат пользователю."""
    if not ids:
        return []
    unique_ids = list(dict.fromkeys(ids))
    rows = (
        await db.scalars(
            select(SupportAttachment).where(
                SupportAttachment.id.in_(unique_ids), SupportAttachment.user_id == user_id
            )
        )
    ).all()
    by_id = {row.id: row for row in rows}
    missing = [str(aid) for aid in unique_ids if aid not in by_id]
    if missing:
        # Не раскрываем, существует ли чужое вложение.
        raise not_found("attachment_not_found", "Вложение не найдено.")
    return [by_id[aid] for aid in unique_ids]


async def get_attachments_map(
    db: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, SupportAttachment]:
    unique_ids = list(dict.fromkeys(ids))
    if not unique_ids:
        return {}
    rows = (
        await db.scalars(select(SupportAttachment).where(SupportAttachment.id.in_(unique_ids)))
    ).all()
    return {row.id: row for row in rows}


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------
async def create_feedback(db: AsyncSession, user: User, payload: FeedbackCreate) -> FeedbackOut:
    await _enforce_daily_cap(
        db, Feedback, user.id, FEEDBACK_DAILY_LIMIT, what="отзывов обратной связи"
    )
    if payload.attachment_id is not None:
        await _load_owned_attachments(db, user.id, [payload.attachment_id])
    row = Feedback(
        user_id=user.id,
        category=payload.category,
        message=payload.message,
        rating=payload.rating,
        attachment_id=payload.attachment_id,
        status="new",
    )
    db.add(row)
    await _commit(db)
    return FeedbackOut.model_validate(row)


async def list_my_feedback(
    db: AsyncSession, user: User, *, limit: int = 20, offset: int = 0
) -> FeedbackList:
    cond = Feedback.user_id == user.id
    total = int(await db.scalar(select(func.count()).select_from(Feedback).where(cond)) or 0)
    rows = (
        await db.scalars(
            select(Feedback)
            .where(cond)
            .order_by(Feedback.created_at.desc(), Feedback.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return FeedbackList(
        items=[FeedbackOut.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# App reviews
# ---------------------------------------------------------------------------
async def create_review(db: AsyncSession, user: User, payload: ReviewCreate) -> ReviewOut:
    await _enforce_daily_cap(db, AppReview, user.id, REVIEW_DAILY_LIMIT, what="отзывов")
    row = AppReview(
        user_id=user.id,
        rating=payload.rating,
        text=payload.text,
        status="published",
    )
    db.add(row)
    await _commit(db)
    return ReviewOut.model_validate(row)


async def list_my_reviews(
    db: AsyncSession, user: User, *, limit: int = 20, offset: int = 0
) -> ReviewList:
    cond = AppReview.user_id == user.id
    total = int(await db.scalar(select(func.count()).select_from(AppReview).where(cond)) or 0)
    rows = (
        await db.scalars(
            select(AppReview)
            .where(cond)
            .order_by(AppReview.created_at.desc(), AppReview.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return ReviewList(
        items=[ReviewOut.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


async def delete_review(db: AsyncSession, user: User, review_id: uuid.UUID) -> None:
    row = await db.scalar(
        select(AppReview).where(AppReview.id == review_id, AppReview.user_id == user.id)
    )
    if row is None:
        raise not_found("review_not_found", "Отзыв не найден.")
    await db.delete(row)
    await _commit(db)


# ---------------------------------------------------------------------------
# Support tickets
# ---------------------------------------------------------------------------
async def _next_ticket_number(db: AsyncSession, now: datetime) -> str:
    """Следующий номер ``ET-YYYY-NNNNNN`` (по максимальному в текущем году)."""
    prefix = f"ET-{now.year}-"
    numbers = (
        await db.scalars(
            select(SupportTicket.ticket_number).where(SupportTicket.ticket_number.like(f"{prefix}%"))
        )
    ).all()
    max_seq = 0
    for number in numbers:
        match = _TICKET_NUMBER_RE.match(number or "")
        if match and int(match.group(1)) == now.year:
            max_seq = max(max_seq, int(match.group(2)))
    return f"{prefix}{max_seq + 1:06d}"


async def _insert_ticket_row(db: AsyncSession, *, now: datetime, **fields: Any) -> SupportTicket:
    """Вставить тикет с уникальным номером; при гонке — повтор с новым номером."""
    last_error: Exception | None = None
    priority = fields.pop("priority", "normal")
    for _attempt in range(8):
        number = await _next_ticket_number(db, now)
        ticket = SupportTicket(
            ticket_number=number,
            status="new",
            priority=priority,
            last_message_at=now,
            created_at=now,
            updated_at=now,
            **fields,
        )
        try:
            async with db.begin_nested():
                db.add(ticket)
                await db.flush()
            return ticket
        except IntegrityError as exc:  # гонка за номером — пробуем следующий
            last_error = exc
            continue
    logger.error("ticket_number_allocation_failed", extra={"event": "ticket_number_allocation_failed"})
    raise AppError(
        "ticket_number_allocation_failed",
        "Не удалось создать обращение. Попробуйте ещё раз.",
        503,
    ) from last_error


async def _check_duplicate_ticket(
    db: AsyncSession, user_id: uuid.UUID, category: str, message: str, now: datetime
) -> None:
    """Та же категория и текст в пределах 5 минут → 409 duplicate_ticket."""
    cutoff = now - timedelta(minutes=TICKET_DUPLICATE_WINDOW_MINUTES)
    candidates = (
        await db.execute(
            select(SupportTicket.id, SupportTicket.ticket_number)
            .where(
                SupportTicket.user_id == user_id,
                SupportTicket.category == category,
                SupportTicket.created_at >= cutoff,
            )
            .order_by(SupportTicket.created_at.desc())
        )
    ).all()
    target = message.strip()
    for ticket_id, ticket_number in candidates:
        first_body = await db.scalar(
            select(SupportMessage.body)
            .where(
                SupportMessage.ticket_id == ticket_id,
                SupportMessage.author_role == "user",
                SupportMessage.is_internal_note.is_(False),
            )
            .order_by(SupportMessage.created_at.asc(), SupportMessage.id.asc())
            .limit(1)
        )
        if first_body is not None and first_body.strip() == target:
            raise AppError(
                "duplicate_ticket",
                f"Похоже, это обращение уже создано ({ticket_number}). Проверьте раздел «Мои обращения».",
                409,
                details=[
                    {"field": "ticket_id", "message": str(ticket_id)},
                    {"field": "ticket_number", "message": ticket_number},
                ],
            )


def _ticket_messages(ticket: SupportTicket, *, include_internal: bool) -> list[SupportMessage]:
    messages = list(ticket.messages or [])
    if include_internal:
        return messages
    return [m for m in messages if not m.is_internal_note]


def _message_attachment_ids(message: SupportMessage) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    for raw in message.attachment_ids or []:
        try:
            ids.append(uuid.UUID(str(raw)))
        except (ValueError, TypeError, AttributeError):
            continue
    return ids


def _collect_attachment_ids(messages: Sequence[SupportMessage]) -> list[uuid.UUID]:
    seen: list[uuid.UUID] = []
    for message in messages:
        for aid in _message_attachment_ids(message):
            if aid not in seen:
                seen.append(aid)
    return seen


def message_to_out(
    message: SupportMessage,
    attachments: dict[uuid.UUID, SupportAttachment] | None = None,
    *,
    author_names: dict[uuid.UUID, str] | None = None,
) -> TicketMessageOut:
    attachments = attachments or {}
    ids = _message_attachment_ids(message)
    author_name: str | None = None
    if message.author_role == "admin":
        if author_names and message.author_admin_id in author_names:
            author_name = author_names[message.author_admin_id]
        elif not author_names:
            author_name = "Поддержка ЭкзамТьютор"
    return TicketMessageOut(
        id=message.id,
        ticket_id=message.ticket_id,
        author_role=message.author_role,
        author_user_id=message.author_user_id,
        author_admin_id=message.author_admin_id,
        author_name=author_name,
        body=message.body,
        is_internal_note=bool(message.is_internal_note),
        attachment_ids=ids,
        attachments=[attachment_out(attachments[aid]) for aid in ids if aid in attachments],
        created_at=message.created_at,
    )


def _ticket_base_fields(ticket: SupportTicket) -> dict[str, Any]:
    return {
        "id": ticket.id,
        "ticket_number": ticket.ticket_number,
        "category": ticket.category,
        "subject": ticket.subject,
        "status": ticket.status,
        "priority": ticket.priority,
        "created_at": ticket.created_at,
        "updated_at": ticket.updated_at,
        "last_message_at": ticket.last_message_at,
        "closed_at": ticket.closed_at,
        "task_id": ticket.task_id,
        "tutor_session_id": ticket.tutor_session_id,
        "ai_error_report_id": ticket.ai_error_report_id,
    }


def ticket_list_item(
    ticket: SupportTicket, *, include_internal: bool = False
) -> TicketListItem:
    """Элемент списка. ``ticket.messages`` должен быть загружен (selectin)."""
    messages = _ticket_messages(ticket, include_internal=include_internal)
    last = messages[-1] if messages else None
    preview = _preview(last.body) if last is not None else None
    if last is not None and last.is_internal_note and preview:
        preview = "[внутр.] " + preview
    return TicketListItem(
        **_ticket_base_fields(ticket),
        messages_count=len(messages),
        last_message_preview=preview,
        has_attachments=any(bool(m.attachment_ids) for m in messages),
    )


def ai_report_context(report: AiErrorReport) -> AiReportContextOut:
    """Безопасный для пользователя контекст жалобы (admin_note не входит)."""
    return AiReportContextOut(
        id=report.id,
        tutor_session_id=report.tutor_session_id,
        tutor_message_id=report.tutor_message_id,
        task_id=report.task_id,
        description=report.description,
        message_text=report.message_text,
        sources=report.sources,
        model=report.model,
        prompt_version=report.prompt_version,
        provider=report.provider,
        message_created_at=report.message_created_at,
        context_version=report.context_version,
        status=report.status,
        created_at=report.created_at,
    )


async def build_user_ticket_detail(db: AsyncSession, ticket: SupportTicket) -> TicketDetail:
    messages = _ticket_messages(ticket, include_internal=False)
    ids = _collect_attachment_ids(messages)
    attachments = await get_attachments_map(db, ids)
    ai_report: AiReportContextOut | None = None
    if ticket.ai_error_report_id is not None:
        report = await db.scalar(
            select(AiErrorReport).where(AiErrorReport.id == ticket.ai_error_report_id)
        )
        if report is not None and report.user_id == ticket.user_id:
            ai_report = ai_report_context(report)
    return TicketDetail(
        **_ticket_base_fields(ticket),
        **ticket_list_item(ticket, include_internal=False).model_dump(
            include={"messages_count", "last_message_preview", "has_attachments"}
        ),
        messages=[message_to_out(m, attachments) for m in messages],
        attachments=[attachment_out(attachments[aid]) for aid in ids if aid in attachments],
        ai_report=ai_report,
    )


async def create_ticket(db: AsyncSession, user: User, payload: TicketCreate) -> TicketDetail:
    """Создать обращение + первое сообщение. 409 при дубликате за 5 минут."""
    now = utcnow()
    attachment_ids = list(dict.fromkeys(payload.attachment_ids or []))[:ATTACHMENTS_PER_MESSAGE]
    await _load_owned_attachments(db, user.id, attachment_ids)
    if payload.task_id is not None:
        exists = await db.scalar(select(Task.id).where(Task.id == payload.task_id))
        if exists is None:
            raise not_found("task_not_found", "Задание не найдено.")
    if payload.tutor_session_id is not None:
        owned = await db.scalar(
            select(TutorSession.id).where(
                TutorSession.id == payload.tutor_session_id, TutorSession.user_id == user.id
            )
        )
        if owned is None:
            raise not_found("tutor_session_not_found", "Сессия тьютора не найдена.")
    await _enforce_daily_cap(db, SupportTicket, user.id, TICKET_DAILY_LIMIT, what="обращений", now=now)
    await _check_duplicate_ticket(db, user.id, payload.category, payload.message, now)

    ticket = await _insert_ticket_row(
        db,
        now=now,
        user_id=user.id,
        category=payload.category,
        subject=payload.subject,
        task_id=payload.task_id,
        tutor_session_id=payload.tutor_session_id,
    )
    db.add(
        SupportMessage(
            ticket_id=ticket.id,
            author_role="user",
            author_user_id=user.id,
            body=payload.message,
            is_internal_note=False,
            attachment_ids=[str(aid) for aid in attachment_ids] or None,
            created_at=now,
        )
    )
    await db.flush()
    await _commit(db)
    logger.info(
        "support_ticket_created",
        extra={
            "event": "support_ticket_created",
            "ticket_id": str(ticket.id),
            "user_id": str(user.id),
            "category": ticket.category,
        },
    )
    return await get_ticket_detail(db, user, ticket.id)


async def list_tickets(
    db: AsyncSession,
    user: User,
    *,
    status: str | None = None,
    category: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> TicketList:
    conds = [SupportTicket.user_id == user.id]
    if status:
        conds.append(SupportTicket.status == status)
    if category:
        conds.append(SupportTicket.category == category)
    total = int(await db.scalar(select(func.count()).select_from(SupportTicket).where(*conds)) or 0)
    tickets = (
        await db.scalars(
            select(SupportTicket)
            .where(*conds)
            .order_by(
                func.coalesce(SupportTicket.last_message_at, SupportTicket.created_at).desc(),
                SupportTicket.created_at.desc(),
                SupportTicket.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return TicketList(
        items=[ticket_list_item(ticket, include_internal=False) for ticket in tickets],
        total=total,
        limit=limit,
        offset=offset,
    )


async def _get_owned_ticket(db: AsyncSession, user: User, ticket_id: uuid.UUID) -> SupportTicket:
    ticket = await db.scalar(
        select(SupportTicket).where(
            SupportTicket.id == ticket_id, SupportTicket.user_id == user.id
        )
    )
    if ticket is None:
        raise not_found("ticket_not_found", "Обращение не найдено.")
    return ticket


async def get_ticket_detail(
    db: AsyncSession, user: User, ticket_id: uuid.UUID
) -> TicketDetail:
    ticket = await _get_owned_ticket(db, user, ticket_id)
    return await build_user_ticket_detail(db, ticket)


async def reply_ticket(
    db: AsyncSession, user: User, ticket_id: uuid.UUID, payload: TicketMessageCreate
) -> TicketMessageCreated:
    """Ответ пользователя. Закрытое обращение → 409 ticket_closed."""
    ticket = await _get_owned_ticket(db, user, ticket_id)
    if ticket.status == "closed":
        raise conflict(
            "ticket_closed",
            "Обращение закрыто. Создайте новое обращение, если проблема осталась.",
        )
    now = utcnow()
    attachment_ids = list(dict.fromkeys(payload.attachment_ids or []))[:ATTACHMENTS_PER_MESSAGE]
    await _load_owned_attachments(db, user.id, attachment_ids)
    message = SupportMessage(
        ticket_id=ticket.id,
        author_role="user",
        author_user_id=user.id,
        body=payload.message,
        is_internal_note=False,
        attachment_ids=[str(aid) for aid in attachment_ids] or None,
        created_at=now,
    )
    db.add(message)
    if ticket.status in {"new", "resolved", "waiting_user"}:
        ticket.status = "in_progress"
    ticket.last_message_at = now
    ticket.updated_at = now
    await db.flush()
    await _commit(db)

    attachments = await get_attachments_map(db, attachment_ids)
    base = message_to_out(message, attachments)
    return TicketMessageCreated(**base.model_dump(), ticket_status=ticket.status)


async def close_ticket(db: AsyncSession, user: User, ticket_id: uuid.UUID) -> TicketDetail:
    """Закрыть своё обращение. Повторный вызов идемпотентен."""
    ticket = await _get_owned_ticket(db, user, ticket_id)
    if ticket.status != "closed":
        now = utcnow()
        ticket.status = "closed"
        ticket.closed_at = now
        ticket.updated_at = now
        await _commit(db)
    return await build_user_ticket_detail(db, ticket)


# ---------------------------------------------------------------------------
# AI error reports
# ---------------------------------------------------------------------------
def _build_ai_report_ticket_message(
    *, description: str | None, message: TutorMessage, session: TutorSession, task: Task | None
) -> str:
    """Текст первого сообщения тикета: описание + безопасный снимок контекста.

    Включаем только сообщение тьютора, задание (slug + краткое условие),
    источники, модель/провайдер/версию промпта и время. Никакой истории
    диалога и ПДн.
    """
    lines: list[str] = [
        "Обращение создано автоматически из жалобы на ответ ИИ-тьютора.",
        "",
        "Описание пользователя:",
        (description or AI_REPORT_DEFAULT_DESCRIPTION),
        "",
        "Контекст ответа (снимок на момент жалобы):",
    ]
    if task is not None:
        statement = " ".join((task.statement or "").split())
        if len(statement) > AI_REPORT_TASK_BODY_LIMIT:
            statement = statement[: AI_REPORT_TASK_BODY_LIMIT - 1].rstrip() + "…"
        lines.append(f"Задание: {task.slug} — {statement}")
    else:
        lines.append("Задание: —")
    lines.append(f"Сессия тьютора: {session.id}")
    message_created = _ensure_utc(message.created_at)
    lines.append(f"Время ответа: {message_created.isoformat() if message_created else '—'}")
    lines.append(
        "Провайдер: {provider}; модель: {model}; версия промпта: {prompt}".format(
            provider=message.provider or "—",
            model=message.model or "—",
            prompt=message.prompt_version or "—",
        )
    )
    lines.extend(["", "Сообщение тьютора:"])
    body = message.content or ""
    if len(body) > AI_REPORT_MESSAGE_BODY_LIMIT:
        body = body[: AI_REPORT_MESSAGE_BODY_LIMIT - 1].rstrip() + "…"
    lines.append(body)
    if message.sources:
        try:
            sources_text = json.dumps(message.sources, ensure_ascii=False)
        except (TypeError, ValueError):  # pragma: no cover - защита от несериализуемых данных
            sources_text = str(message.sources)
        if len(sources_text) > AI_REPORT_SOURCES_BODY_LIMIT:
            sources_text = sources_text[: AI_REPORT_SOURCES_BODY_LIMIT - 1].rstrip() + "…"
        lines.extend(["", "Источники:", sources_text])
    return "\n".join(lines)


def ai_report_out(report: AiErrorReport) -> AiReportOut:
    return AiReportOut(
        id=report.id,
        ticket_id=report.ticket_id,
        tutor_session_id=report.tutor_session_id,
        tutor_message_id=report.tutor_message_id,
        task_id=report.task_id,
        description=report.description,
        message_text=report.message_text,
        sources=report.sources,
        model=report.model,
        prompt_version=report.prompt_version,
        provider=report.provider,
        message_created_at=report.message_created_at,
        context_version=report.context_version,
        status=report.status,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


async def create_ai_report(
    db: AsyncSession, user: User, payload: AiReportCreate
) -> AiReportCreateResponse:
    """Жалоба на ответ AI: снимок контекста + авто-тикет + quality event."""
    now = utcnow()
    session = await db.scalar(
        select(TutorSession).where(
            TutorSession.id == payload.tutor_session_id, TutorSession.user_id == user.id
        )
    )
    if session is None:
        raise not_found("tutor_session_not_found", "Сессия тьютора не найдена.")
    message = await db.scalar(
        select(TutorMessage).where(
            TutorMessage.id == payload.tutor_message_id,
            TutorMessage.session_id == session.id,
        )
    )
    if message is None or message.role != "assistant":
        raise not_found(
            "tutor_message_not_found", "Сообщение тьютора не найдено в указанной сессии."
        )
    await _enforce_daily_cap(
        db, AiErrorReport, user.id, AI_REPORT_DAILY_LIMIT, what="жалоб на ответ ИИ", now=now
    )
    await _enforce_daily_cap(
        db, SupportTicket, user.id, TICKET_DAILY_LIMIT, what="обращений", now=now
    )

    task = session.task if session.task_id is not None else None
    report_body = _build_ai_report_ticket_message(
        description=payload.description, message=message, session=session, task=task
    )

    # 1) Тикет (номер с retry), затем первое сообщение, затем отчёт и обратная ссылка.
    ticket = await _insert_ticket_row(
        db,
        now=now,
        user_id=user.id,
        category=AI_REPORT_TICKET_CATEGORY,
        subject=AI_REPORT_TICKET_SUBJECT,
        task_id=session.task_id,
        tutor_session_id=session.id,
    )
    db.add(
        SupportMessage(
            ticket_id=ticket.id,
            author_role="user",
            author_user_id=user.id,
            body=report_body,
            is_internal_note=False,
            attachment_ids=None,
            created_at=now,
        )
    )
    await db.flush()

    report = AiErrorReport(
        user_id=user.id,
        ticket_id=ticket.id,
        tutor_session_id=session.id,
        tutor_message_id=message.id,
        task_id=session.task_id,
        description=payload.description,
        message_text=message.content or "",
        sources=message.sources,
        model=message.model,
        prompt_version=message.prompt_version,
        provider=message.provider,
        message_created_at=message.created_at,
        context_version=AI_REPORT_CONTEXT_VERSION,
        status="new",
        created_at=now,
        updated_at=now,
    )
    db.add(report)
    await db.flush()
    ticket.ai_error_report_id = report.id

    event = AiQualityEvent(
        event_type="other",
        severity="medium",
        user_id=user.id,
        tutor_session_id=session.id,
        tutor_message_id=message.id,
        task_id=session.task_id,
        provider=message.provider,
        model=message.model,
        prompt_version=message.prompt_version,
        details={
            "source": "ai_error_report",
            "report_id": str(report.id),
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "description": payload.description,
            "attachments": 0,
        },
        status="open",
        created_at=now,
    )
    db.add(event)
    await db.flush()
    await _commit(db)

    logger.info(
        "ai_error_report_created",
        extra={
            "event": "ai_error_report_created",
            "report_id": str(report.id),
            "ticket_id": str(ticket.id),
            "user_id": str(user.id),
        },
    )
    return AiReportCreateResponse(
        report=ai_report_out(report),
        ticket_id=ticket.id,
        ticket_number=ticket.ticket_number,
    )


async def list_my_ai_reports(
    db: AsyncSession, user: User, *, limit: int = 20, offset: int = 0
) -> AiReportList:
    cond = AiErrorReport.user_id == user.id
    total = int(
        await db.scalar(select(func.count()).select_from(AiErrorReport).where(cond)) or 0
    )
    rows = (
        await db.scalars(
            select(AiErrorReport)
            .where(cond)
            .order_by(AiErrorReport.created_at.desc(), AiErrorReport.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return AiReportList(
        items=[ai_report_out(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


__all__ = [
    "AI_REPORT_TICKET_CATEGORY",
    "AI_REPORT_TICKET_SUBJECT",
    "TICKET_DUPLICATE_WINDOW_MINUTES",
    "ai_report_context",
    "ai_report_out",
    "attachment_file_path",
    "attachment_out",
    "build_user_ticket_detail",
    "close_ticket",
    "create_ai_report",
    "create_feedback",
    "create_review",
    "create_ticket",
    "day_start",
    "delete_review",
    "get_attachment_by_id",
    "get_attachment_for_user",
    "get_attachments_map",
    "get_ticket_detail",
    "list_my_ai_reports",
    "list_my_feedback",
    "list_my_reviews",
    "list_tickets",
    "message_to_out",
    "reply_ticket",
    "save_attachment",
    "seconds_until_next_day",
    "ticket_list_item",
    "upload_dir",
]
