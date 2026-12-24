"""Семейный доступ: привязка родитель↔ученик, разрешения, чтение данных ребёнка.

Контракт: ``docs/EXTENSION_SPEC.md`` §1, §2.1, §3.

Инварианты приватности:

* привязка создаётся только по запросу родителя и активируется **явным**
  подтверждением ученика; до этого ребёнок не добавляется в ``family_members``;
* родитель видит данные только при ``status='active'`` и только в пределах
  ``parental_permissions``; чужие/непривязанные → 404 ``child_not_found``,
  запрещённый раздел → 403 ``permission_denied``;
* отзыв (``DELETE /family/links/{id}``) действует немедленно: статус
  ``revoked``, ребёнок удаляется из ``family_members``, разрешения больше
  не проверяются как активные;
* ``share_history`` — денормализованное зеркало ``view_tutor_history``;
* после ``revoked``/``rejected`` можно отправить новую заявку.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, conflict, not_found, validation_error
from app.core.roles import require_parent, require_student
from app.core.security import utcnow
from app.models import (
    DiagnosticAnswer,
    DiagnosticSession,
    FamilyGroup,
    FamilyLinkEvent,
    FamilyMember,
    Notification,
    ParentStudentLink,
    ParentalPermission,
    SkillMastery,
    SkillNode,
    Task,
    TaskAttempt,
    TutorSession,
    User,
    UserProfile,
)
from app.schemas.diagnostics import DiagnosticResult
from app.schemas.family import (
    PERMISSION_FIELDS,
    ActivityDayOut,
    DiagnosticSessionSummary,
    FamilyChildDiagnosticsOut,
    FamilyChildOverview,
    FamilyChildProgressOut,
    FamilyChildrenOut,
    FamilyChildSummary,
    FamilyLinkEventOut,
    FamilyLinkOut,
    FamilyLinkRequestsOut,
    FamilyLinksOut,
    FamilyReportOut,
    FamilyUserBrief,
    LastActivityOut,
    LinkCreateRequest,
    LinkRespondRequest,
    PeriodStatsOut,
    PermissionsOut,
    PermissionsUpdateRequest,
    ReportComparisonOut,
)
from app.schemas.history import HistoryDetailOut, HistoryListOut, MistakeListOut
from app.schemas.notifications import NotificationOut  # noqa: F401 - реэкспорт для удобства
from app.schemas.study_plan import StudyPlanOut
from app.schemas.users import UserProfileOut
from app.services.diagnostics import get_diagnostic_result
from app.services.domain.scoring import accuracy_percent, status_for_mastery, statement_preview
from app.services.history import (
    EffectiveLimits,
    get_effective_limits,
    get_history_detail,
    list_history,
    list_mistakes,
)
from app.services.learning import get_latest_completed_diagnostic
from app.services.notifications import create_notification
from app.services.planner import get_plan_out
from app.services.progress import build_progress

logger = logging.getLogger("exam_tutor.family")

# Версии текста согласия (фиксируются в parent_student_links).
PARENT_CONSENT_VERSION = "v1"
STUDENT_CONSENT_VERSION = "v1"

# Коды ошибок.
CODE_ROLE_FORBIDDEN = "role_forbidden"
CODE_PERMISSION_DENIED = "permission_denied"
CODE_CHILD_NOT_FOUND = "child_not_found"
CODE_LINK_NOT_FOUND = "link_not_found"
CODE_STUDENT_NOT_FOUND = "student_not_found"
CODE_LINK_ALREADY_EXISTS = "link_already_exists"
CODE_QUOTA_EXCEEDED = "quota_exceeded"
CODE_CANNOT_LINK_SELF = "cannot_link_self"
CODE_LINK_REQUEST_NOT_FOUND = "link_request_not_found"
CODE_LINK_NOT_PENDING = "link_not_pending"
CODE_LINK_NOT_ACTIVE = "link_not_active"

_PERMISSION_DENIED_MESSAGE = "Ученик не разрешил просмотр этого раздела."


# ---------------------------------------------------------------------------
# Роли и базовые представления
# ---------------------------------------------------------------------------
def _user_brief(user: User) -> FamilyUserBrief:
    return FamilyUserBrief(
        id=user.id,
        display_name=user.display_name,
        email=user.email,
        role=user.role,
    )


def _permission_values(link: ParentStudentLink) -> dict[str, bool]:
    """Значения разрешений; при отсутствии строки — безопасные дефолты."""
    perm = link.permissions
    if perm is None:
        return {
            "view_progress": True,
            "view_diagnostics": True,
            "view_plan": True,
            "view_tutor_history": bool(link.share_history),
            "view_statistics": True,
            "receive_notifications": True,
        }
    return {name: bool(getattr(perm, name)) for name in PERMISSION_FIELDS}


def _permissions_out(link: ParentStudentLink) -> PermissionsOut:
    return PermissionsOut(**_permission_values(link))


def _event_out(event: FamilyLinkEvent) -> FamilyLinkEventOut:
    return FamilyLinkEventOut.model_validate(event)


async def _events_for_links(
    db: AsyncSession, link_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[FamilyLinkEventOut]]:
    result: dict[uuid.UUID, list[FamilyLinkEventOut]] = {}
    ids = [link_id for link_id in link_ids if link_id is not None]
    if not ids:
        return result
    rows = (
        await db.scalars(
            select(FamilyLinkEvent)
            .where(FamilyLinkEvent.link_id.in_(ids))
            .order_by(FamilyLinkEvent.created_at.asc(), FamilyLinkEvent.id.asc())
        )
    ).all()
    for event in rows:
        result.setdefault(event.link_id, []).append(_event_out(event))
    return result


def _link_out(
    link: ParentStudentLink,
    viewer: User,
    events: Sequence[FamilyLinkEventOut] | None = None,
) -> FamilyLinkOut:
    parent = link.parent
    student = link.student
    if parent is None or student is None:  # pragma: no cover - пользователь удаляется каскадом
        raise not_found(CODE_LINK_NOT_FOUND, "Связь не найдена.")
    is_parent = viewer.id == link.parent_user_id
    counterpart = student if is_parent else parent
    return FamilyLinkOut(
        id=link.id,
        parent_user_id=link.parent_user_id,
        student_user_id=link.student_user_id,
        family_group_id=link.family_group_id,
        status=link.status,  # type: ignore[arg-type]
        share_history=bool(link.share_history),
        permissions=_permissions_out(link),
        parent=_user_brief(parent),
        student=_user_brief(student),
        counterpart=_user_brief(counterpart),
        counterpart_role=counterpart.role,
        my_role="parent" if is_parent else "student",
        direction="outgoing" if is_parent else "incoming",
        requested_at=link.requested_at,
        accepted_at=link.accepted_at,
        rejected_at=link.rejected_at,
        revoked_at=link.revoked_at,
        revoked_by_user_id=link.revoked_by_user_id,
        parent_consent_accepted_at=link.parent_consent_accepted_at,
        parent_consent_version=link.parent_consent_version,
        student_consent_accepted_at=link.student_consent_accepted_at,
        student_consent_version=link.student_consent_version,
        created_at=link.created_at,
        updated_at=link.updated_at,
        events=list(events or []),
    )


async def _fresh_link_out(
    db: AsyncSession, link_id: uuid.UUID, viewer: User
) -> FamilyLinkOut:
    """Перечитать связь после commit (selectin-связи + события) → FamilyLinkOut."""
    link = await db.scalar(
        select(ParentStudentLink)
        .where(ParentStudentLink.id == link_id)
        .execution_options(populate_existing=True)
    )
    if link is None:
        raise not_found(CODE_LINK_NOT_FOUND, "Связь не найдена.")
    events = await _events_for_links(db, [link.id])
    return _link_out(link, viewer, events.get(link.id, []))


async def _ensure_family_group(db: AsyncSession, parent: User) -> FamilyGroup:
    """Гарантировать семейную группу родителя и его membership (parent)."""
    group = await db.scalar(
        select(FamilyGroup)
        .where(FamilyGroup.owner_user_id == parent.id)
        .order_by(FamilyGroup.created_at.asc(), FamilyGroup.id.asc())
        .limit(1)
    )
    if group is None:
        name = (f"Семья {parent.display_name}".strip() or "Семья")[:60]
        group = FamilyGroup(owner_user_id=parent.id, name=name)
        db.add(group)
        await db.flush()
    member = await db.scalar(
        select(FamilyMember).where(
            FamilyMember.family_group_id == group.id,
            FamilyMember.user_id == parent.id,
        )
    )
    if member is None:
        db.add(
            FamilyMember(
                family_group_id=group.id,
                user_id=parent.id,
                member_role="parent",
                joined_at=utcnow(),
            )
        )
        await db.flush()
    return group


def _link_already_exists_error(existing: ParentStudentLink) -> AppError:
    if existing.status == "active":
        return conflict(CODE_LINK_ALREADY_EXISTS, "Этот ученик уже привязан к вашему аккаунту.")
    return conflict(
        CODE_LINK_ALREADY_EXISTS,
        "Запрос на привязку этому ученику уже отправлен и ожидает ответа.",
    )


# ---------------------------------------------------------------------------
# Запросы на привязку
# ---------------------------------------------------------------------------
async def create_link_request(
    db: AsyncSession, parent: User, payload: LinkCreateRequest
) -> FamilyLinkOut:
    """POST /family/link-requests — родитель отправляет заявку ученику."""
    require_parent(parent)
    email = str(payload.student_email).strip().lower()
    if email == (parent.email or "").strip().lower():
        raise AppError(
            CODE_CANNOT_LINK_SELF,
            "Нельзя отправить запрос на привязку к самому себе.",
            422,
        )

    student = await db.scalar(select(User).where(User.email == email))
    if (
        student is None
        or student.id == parent.id
        or student.role != "student"
        or not student.is_active
    ):
        # Не раскрываем, что email принадлежит родителю/админу.
        raise not_found(CODE_STUDENT_NOT_FOUND, "Ученик с таким email не найден.")

    existing = await db.scalar(
        select(ParentStudentLink)
        .where(
            ParentStudentLink.parent_user_id == parent.id,
            ParentStudentLink.student_user_id == student.id,
            ParentStudentLink.status.in_(("pending_student", "active")),
        )
        .limit(1)
    )
    if existing is not None:
        raise _link_already_exists_error(existing)

    # Квота: active + pending < max_children (для родителя — только его собственный план).
    limits: EffectiveLimits = await get_effective_limits(db, parent)
    max_children = limits.max_children
    used = int(
        await db.scalar(
            select(func.count())
            .select_from(ParentStudentLink)
            .where(
                ParentStudentLink.parent_user_id == parent.id,
                ParentStudentLink.status.in_(("pending_student", "active")),
            )
        )
        or 0
    )
    if used >= max_children:
        billing_on = bool(get_settings().billing_enabled)
        message = (
            f"Лимит привязанных детей достигнут: {max_children}."
            + (" Оформите тариф Family, чтобы добавить больше детей." if billing_on else " Изменить лимит может администратор сервиса.")
        )
        details = {
            "metric": "max_children",
            "limit": max_children,
            "used": used,
            "period": "total",
            "resets_at": None,
            "upgrade_required": billing_on,
            "message": message,
        }
        # 402 quota_exceeded: details-объект по EXTENSION_SPEC §2.4.
        try:
            from app.services.billing.errors import BillingError
        except Exception:  # noqa: BLE001 - billing опционален
            raise AppError(CODE_QUOTA_EXCEEDED, message, 402, details=[details]) from None
        raise BillingError(CODE_QUOTA_EXCEEDED, message, 402, details=details)

    now = utcnow()
    group = await _ensure_family_group(db, parent)
    link = ParentStudentLink(
        parent_user_id=parent.id,
        student_user_id=student.id,
        family_group_id=group.id,
        status="pending_student",
        requested_at=now,
        parent_consent_accepted_at=now,
        parent_consent_version=PARENT_CONSENT_VERSION,
        share_history=bool(payload.share_history),
        created_at=now,
        updated_at=now,
    )
    link.parent = parent
    link.student = student
    db.add(link)
    try:
        await db.flush()
        db.add(
            FamilyLinkEvent(
                link_id=link.id,
                actor_user_id=parent.id,
                event="requested",
                details={
                    "share_history": bool(payload.share_history),
                    "consent_version": PARENT_CONSENT_VERSION,
                },
                created_at=now,
            )
        )
        await create_notification(
            db,
            student.id,
            "family_link",
            "Запрос на привязку от родителя",
            f"{parent.display_name} хочет видеть вашу учебную статистику. "
            "Откройте приложение, чтобы подтвердить или отклонить запрос.",
            {
                "link_id": str(link.id),
                "event": "requested",
                "parent_id": str(parent.id),
            },
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            CODE_LINK_ALREADY_EXISTS,
            "Запрос на привязку этому ученику уже отправлен и ожидает ответа.",
        )
    logger.info(
        "family_link_requested",
        extra={"event": "family_link_requested", "link_id": str(link.id), "parent_id": str(parent.id)},
    )
    return await _fresh_link_out(db, link.id, parent)


async def get_link_requests(db: AsyncSession, student: User) -> FamilyLinkRequestsOut:
    """GET /family/link-requests — входящие pending-заявки ученика."""
    require_student(student)
    links = (
        await db.scalars(
            select(ParentStudentLink)
            .where(
                ParentStudentLink.student_user_id == student.id,
                ParentStudentLink.status == "pending_student",
            )
            .order_by(ParentStudentLink.requested_at.desc(), ParentStudentLink.id.desc())
        )
    ).all()
    events = await _events_for_links(db, [link.id for link in links])
    items = [_link_out(link, student, events.get(link.id, [])) for link in links]
    return FamilyLinkRequestsOut(items=items, total=len(items), generated_at=utcnow())


async def respond_link_request(
    db: AsyncSession, student: User, link_id: uuid.UUID, payload: LinkRespondRequest
) -> FamilyLinkOut:
    """POST /family/link-requests/{id}/respond — только адресат и только pending."""
    require_student(student)
    link = await db.scalar(
        select(ParentStudentLink)
        .where(ParentStudentLink.id == link_id)
        .execution_options(populate_existing=True)
    )
    if link is None or link.student_user_id != student.id:
        # Чужая заявка неотличима от несуществующей.
        raise not_found(CODE_LINK_REQUEST_NOT_FOUND, "Запрос на привязку не найден.")
    if link.status != "pending_student":
        raise conflict(CODE_LINK_NOT_PENDING, "Запрос на привязку уже обработан.")

    now = utcnow()
    parent = link.parent
    if payload.accept:
        share = bool(link.share_history if payload.share_history is None else payload.share_history)
        link.status = "active"
        link.accepted_at = now
        link.student_consent_accepted_at = now
        link.student_consent_version = STUDENT_CONSENT_VERSION
        link.share_history = share
        link.updated_at = now

        perm = link.permissions
        if perm is None:
            perm = await db.scalar(
                select(ParentalPermission).where(ParentalPermission.link_id == link.id)
            )
        if perm is None:
            perm = ParentalPermission(
                link_id=link.id,
                view_progress=True,
                view_diagnostics=True,
                view_plan=True,
                view_tutor_history=share,
                view_statistics=True,
                receive_notifications=True,
                updated_by_user_id=student.id,
                updated_at=now,
            )
            db.add(perm)
            link.permissions = perm
        else:
            perm.view_tutor_history = share
            perm.updated_by_user_id = student.id
            perm.updated_at = now

        # Ребёнок добавляется в family_members только теперь (при accept).
        group_id = link.family_group_id
        if group_id is None and parent is not None:
            group = await _ensure_family_group(db, parent)
            group_id = group.id
            link.family_group_id = group_id
        if group_id is not None:
            existing_member = await db.scalar(
                select(FamilyMember.id)
                .where(
                    FamilyMember.family_group_id == group_id,
                    FamilyMember.user_id == student.id,
                )
                .limit(1)
            )
            if existing_member is None:
                db.add(
                    FamilyMember(
                        family_group_id=group_id,
                        user_id=student.id,
                        member_role="child",
                        joined_at=now,
                    )
                )

        db.add(
            FamilyLinkEvent(
                link_id=link.id,
                actor_user_id=student.id,
                event="accepted",
                details={
                    "share_history": share,
                    "student_consent_version": STUDENT_CONSENT_VERSION,
                },
                created_at=now,
            )
        )
        if parent is not None:
            await create_notification(
                db,
                parent.id,
                "family_link",
                "Привязка подтверждена",
                f"{student.display_name} подтвердил(а) привязку. "
                "Теперь вам доступна учебная статистика ребёнка.",
                {
                    "link_id": str(link.id),
                    "child_id": str(student.id),
                    "event": "accepted",
                },
            )
    else:
        link.status = "rejected"
        link.rejected_at = now
        link.updated_at = now
        db.add(
            FamilyLinkEvent(
                link_id=link.id,
                actor_user_id=student.id,
                event="rejected",
                details={"share_history": bool(link.share_history)},
                created_at=now,
            )
        )
        if parent is not None:
            await create_notification(
                db,
                parent.id,
                "family_link",
                "Запрос на привязку отклонён",
                f"{student.display_name} отклонил(а) запрос на привязку.",
                {
                    "link_id": str(link.id),
                    "child_id": str(student.id),
                    "event": "rejected",
                },
            )

    await db.commit()
    logger.info(
        "family_link_answered",
        extra={
            "event": "family_link_answered",
            "link_id": str(link.id),
            "accepted": bool(payload.accept),
        },
    )
    return await _fresh_link_out(db, link.id, student)


# ---------------------------------------------------------------------------
# Связи / разрешения / отзыв
# ---------------------------------------------------------------------------
async def get_family_links(db: AsyncSession, user: User) -> FamilyLinksOut:
    """GET /family/links — обе роли: свои связи + входящие/исходящие pending."""
    links = (
        await db.scalars(
            select(ParentStudentLink)
            .where(
                or_(
                    ParentStudentLink.parent_user_id == user.id,
                    ParentStudentLink.student_user_id == user.id,
                )
            )
            .order_by(ParentStudentLink.created_at.desc(), ParentStudentLink.id.desc())
        )
    ).all()
    events = await _events_for_links(db, [link.id for link in links])
    items = [_link_out(link, user, events.get(link.id, [])) for link in links]
    pending = [item for item in items if item.status == "pending_student"]
    return FamilyLinksOut(
        links=items,
        items=items,
        pending_requests=pending,
        active_count=sum(1 for item in items if item.status == "active"),
        pending_count=len(pending),
        generated_at=utcnow(),
    )


async def update_link_permissions(
    db: AsyncSession,
    student: User,
    link_id: uuid.UUID,
    payload: PermissionsUpdateRequest,
) -> FamilyLinkOut:
    """PATCH /family/links/{id}/permissions — только ученик и только active."""
    require_student(student)
    link = await db.scalar(
        select(ParentStudentLink)
        .where(ParentStudentLink.id == link_id)
        .execution_options(populate_existing=True)
    )
    if link is None or link.student_user_id != student.id:
        raise not_found(CODE_LINK_NOT_FOUND, "Связь не найдена.")
    if link.status != "active":
        raise conflict(CODE_LINK_NOT_ACTIVE, "Разрешения можно менять только для активной привязки.")
    if link.parent_user_id == student.id:  # pragma: no cover - защита от битых данных
        raise AppError(CODE_ROLE_FORBIDDEN, "Действие доступно только ученику.", 403)

    now = utcnow()
    perm = link.permissions
    if perm is None:
        perm = await db.scalar(
            select(ParentalPermission).where(ParentalPermission.link_id == link.id)
        )
    if perm is None:
        perm = ParentalPermission(
            link_id=link.id,
            view_progress=True,
            view_diagnostics=True,
            view_plan=True,
            view_tutor_history=bool(link.share_history),
            view_statistics=True,
            receive_notifications=True,
            updated_by_user_id=student.id,
            updated_at=now,
        )
        db.add(perm)
        link.permissions = perm

    changes = payload.changes()
    for name, value in changes.items():
        setattr(perm, name, bool(value))
    perm.updated_by_user_id = student.id
    perm.updated_at = now
    # share_history — зеркало view_tutor_history (в т.ч. если менялось только оно).
    link.share_history = bool(perm.view_tutor_history)
    link.updated_at = now
    db.add(
        FamilyLinkEvent(
            link_id=link.id,
            actor_user_id=student.id,
            event="permissions_changed",
            details={
                "changed": changes,
                "permissions": {name: bool(getattr(perm, name)) for name in PERMISSION_FIELDS},
                "share_history": bool(link.share_history),
            },
            created_at=now,
        )
    )
    await db.commit()
    logger.info(
        "family_permissions_changed",
        extra={
            "event": "family_permissions_changed",
            "link_id": str(link.id),
            "changed": sorted(changes),
        },
    )
    return await _fresh_link_out(db, link.id, student)


async def revoke_link(db: AsyncSession, user: User, link_id: uuid.UUID) -> None:
    """DELETE /family/links/{id} — отзыв родителем или учеником; 204, немедленно."""
    link = await db.scalar(
        select(ParentStudentLink)
        .where(
            ParentStudentLink.id == link_id,
            or_(
                ParentStudentLink.parent_user_id == user.id,
                ParentStudentLink.student_user_id == user.id,
            ),
        )
        .execution_options(populate_existing=True)
    )
    if link is None:
        raise not_found(CODE_LINK_NOT_FOUND, "Связь не найдена.")
    # Идемпотентность DELETE: уже отозванная/отклонённая связь — no-op.
    if link.status in ("revoked", "rejected"):
        return

    now = utcnow()
    old_status = link.status
    link.status = "revoked"
    link.revoked_at = now
    link.revoked_by_user_id = user.id
    link.updated_at = now

    removed_member = False
    if link.family_group_id is not None:
        member = await db.scalar(
            select(FamilyMember).where(
                FamilyMember.family_group_id == link.family_group_id,
                FamilyMember.user_id == link.student_user_id,
            )
        )
        if member is not None and member.member_role == "child":
            await db.delete(member)
            removed_member = True

    by_parent = user.id == link.parent_user_id
    db.add(
        FamilyLinkEvent(
            link_id=link.id,
            actor_user_id=user.id,
            event="revoked",
            details={
                "previous_status": old_status,
                "removed_family_member": removed_member,
                "by_role": "parent" if by_parent else "student",
            },
            created_at=now,
        )
    )

    # Уведомить вторую сторону (не себя).
    if by_parent:
        await create_notification(
            db,
            link.student_user_id,
            "family_link",
            "Привязка отозвана",
            f"{user.display_name} отозвал(а) доступ к вашей учебной статистике.",
            {"link_id": str(link.id), "event": "revoked", "parent_id": str(user.id)},
        )
    else:
        perm = link.permissions
        # Нет строки разрешений (legacy active-связь) → дефолт receive_notifications=true.
        if perm is None or perm.receive_notifications:
            await create_notification(
                db,
                link.parent_user_id,
                "family_link",
                "Ученик отозвал привязку",
                f"{user.display_name} отозвал(а) доступ родителя к учебной статистике.",
                {
                    "link_id": str(link.id),
                    "child_id": str(link.student_user_id),
                    "event": "revoked",
                },
            )

    await db.commit()
    logger.info(
        "family_link_revoked",
        extra={
            "event": "family_link_revoked",
            "link_id": str(link.id),
            "by_role": "parent" if by_parent else "student",
        },
    )


# ---------------------------------------------------------------------------
# Проверка доступа родителя к ребёнку
# ---------------------------------------------------------------------------
async def _get_active_link_for_parent(
    db: AsyncSession, parent: User, student_id: uuid.UUID
) -> ParentStudentLink:
    require_parent(parent)
    link = await db.scalar(
        select(ParentStudentLink)
        .where(
            ParentStudentLink.parent_user_id == parent.id,
            ParentStudentLink.student_user_id == student_id,
            ParentStudentLink.status == "active",
        )
        .order_by(ParentStudentLink.accepted_at.desc(), ParentStudentLink.created_at.desc())
        .limit(1)
    )
    if link is None:
        # Не раскрываем существование чужого ребёнка / неактивной связи.
        raise not_found(CODE_CHILD_NOT_FOUND, "Ребёнок не найден или привязка не активна.")
    return link


def _require_permission(link: ParentStudentLink, permission: str) -> None:
    values = _permission_values(link)
    if not values.get(permission, False):
        raise AppError(
            CODE_PERMISSION_DENIED,
            _PERMISSION_DENIED_MESSAGE,
            403,
            details=[
                {
                    "field": "permission",
                    "permission": permission,
                    "message": _PERMISSION_DENIED_MESSAGE,
                }
            ],
        )


async def _child_for_link(db: AsyncSession, link: ParentStudentLink) -> User:
    child = await db.get(User, link.student_user_id)
    if child is None or child.role != "student":
        raise not_found(CODE_CHILD_NOT_FOUND, "Ребёнок не найден или привязка не активна.")
    return child


# ---------------------------------------------------------------------------
# Вспомогательные агрегаты для кабинета родителя
# ---------------------------------------------------------------------------
async def _unread_by_child(
    db: AsyncSession, parent_id: uuid.UUID
) -> tuple[dict[str, int], int]:
    rows = (
        await db.execute(
            select(Notification.data).where(
                Notification.user_id == parent_id, Notification.read_at.is_(None)
            )
        )
    ).all()
    counts: dict[str, int] = {}
    total = 0
    for (data,) in rows:
        total += 1
        if isinstance(data, dict) and data.get("child_id"):
            key = str(data["child_id"])
            counts[key] = counts.get(key, 0) + 1
    return counts, total


async def _last_activity(db: AsyncSession, child_id: uuid.UUID) -> LastActivityOut | None:
    candidates: list[LastActivityOut] = []

    attempt_row = (
        await db.execute(
            select(TaskAttempt, Task)
            .join(Task, Task.id == TaskAttempt.task_id)
            .where(TaskAttempt.user_id == child_id, TaskAttempt.reverted_at.is_(None))
            .order_by(TaskAttempt.created_at.desc(), TaskAttempt.id.desc())
            .limit(1)
        )
    ).first()
    if attempt_row is not None:
        attempt, task = attempt_row
        if attempt.is_correct:
            attempt_result = "correct"
        elif float(attempt.score or 0.0) > 0.0:
            attempt_result = "partial"
        else:
            attempt_result = "incorrect"
        candidates.append(
            LastActivityOut(
                at=attempt.created_at,
                activity_type="task_attempt",
                id=attempt.id,
                title=statement_preview(task.statement, 120),
                result=attempt_result,
            )
        )

    session_row = (
        await db.execute(
            select(TutorSession, Task)
            .join(Task, Task.id == TutorSession.task_id)
            .where(TutorSession.user_id == child_id)
            .order_by(TutorSession.updated_at.desc(), TutorSession.id.desc())
            .limit(1)
        )
    ).first()
    if session_row is not None:
        session, task = session_row
        at = session.last_activity_at or session.updated_at or session.created_at
        candidates.append(
            LastActivityOut(
                at=at,
                activity_type="tutor_session",
                id=session.id,
                title=statement_preview(task.statement, 120),
                result=session.status,
            )
        )

    diagnostic = await db.scalar(
        select(DiagnosticSession)
        .where(DiagnosticSession.user_id == child_id)
        .order_by(DiagnosticSession.created_at.desc(), DiagnosticSession.id.desc())
        .limit(1)
    )
    if diagnostic is not None:
        at = diagnostic.completed_at or diagnostic.updated_at or diagnostic.created_at
        candidates.append(
            LastActivityOut(
                at=at,
                activity_type="diagnostic",
                id=diagnostic.id,
                title=f"Диагностика · {(diagnostic.exam_type or '').upper()}",
                result=diagnostic.status,
            )
        )

    if not candidates:
        return None
    return max(candidates, key=lambda item: item.at)


async def _latest_completed_diagnostic(
    db: AsyncSession, child: User, profile: UserProfile | None
) -> DiagnosticSession | None:
    if profile is not None:
        found = await get_latest_completed_diagnostic(
            db,
            child.id,
            exam_type=profile.exam_type,
            subject_code=profile.subject_code,
        )
        if found is not None:
            return found
    return await db.scalar(
        select(DiagnosticSession)
        .where(
            DiagnosticSession.user_id == child.id,
            DiagnosticSession.status == "completed",
        )
        .order_by(DiagnosticSession.completed_at.desc(), DiagnosticSession.created_at.desc())
        .limit(1)
    )


def _safe_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _diagnostic_session_summary(session: DiagnosticSession) -> DiagnosticSessionSummary:
    result = session.result if isinstance(session.result, dict) else {}
    readiness_percent = (
        int(session.readiness_percent)
        if session.readiness_percent is not None
        else result.get("readiness_percent")
    )
    confidence_label = result.get("confidence") if isinstance(result.get("confidence"), str) else None
    return DiagnosticSessionSummary(
        id=session.id,
        session_id=session.id,
        exam_type=session.exam_type,
        subject_code=session.subject_code,
        status=session.status,
        created_at=session.created_at,
        started_at=session.started_at,
        completed_at=session.completed_at,
        total_questions=int(session.total_questions or 0),
        answered_count=int(session.answered_count or 0),
        correct_count=int(session.correct_count or 0),
        time_limit_seconds=int(session.time_limit_seconds or 0),
        ability_estimate=float(session.ability_estimate or 0.0),
        readiness_percent=readiness_percent,
        readiness_level=result.get("readiness_level") or result.get("overall_level"),
        overall_level=result.get("overall_level"),
        confidence=confidence_label,
        confidence_score=float(session.confidence) if session.confidence is not None else None,
        stop_reason=session.stop_reason or result.get("stop_reason"),
        summary=result.get("summary") if isinstance(result.get("summary"), str) else None,
        plan_id=_safe_uuid(result.get("plan_id")),
        critical_gaps=list(result.get("critical_gaps") or []),
        weaknesses=list(result.get("weaknesses") or []),
        strengths=list(result.get("strengths") or []),
    )


async def _load_skills(db: AsyncSession, child_id: uuid.UUID) -> list[dict[str, Any]] | None:
    """Агрегат skill_mastery, если skills-слой уже наполняется.

    Возвращает ``None``, если таблицы/данных нет — не выдумываем навыки.
    Статус — по тем же порогам, что и темы (``status_for_mastery``).
    """
    try:
        rows = (
            await db.execute(
                select(SkillMastery, SkillNode)
                .join(SkillNode, SkillNode.id == SkillMastery.skill_id)
                .where(SkillMastery.user_id == child_id)
                .order_by(SkillNode.order_index.asc(), SkillNode.id.asc())
            )
        ).all()
    except Exception as exc:  # noqa: BLE001 - слой навыков опционален для family API
        logger.info("family_skills_unavailable: %s: %s", type(exc).__name__, str(exc)[:200])
        return None
    if not rows:
        return None
    skills: list[dict[str, Any]] = []
    for mastery, node in rows:
        attempts = int(mastery.attempts or 0)
        value = float(mastery.mastery or 0.0)
        skills.append(
            {
                "skill_id": node.id,
                "skill_code": node.code,
                "code": node.code,
                "title": node.title,
                "topic_id": node.topic_id,
                "exam_type": node.exam_type,
                "mastery": value,
                "mastery_percent": round(value * 100),
                "confidence": float(mastery.confidence or 0.0),
                "attempts": attempts,
                "correct": int(mastery.correct or 0),
                "status": status_for_mastery(value) if attempts > 0 else "not_assessed",
                "last_assessed_at": mastery.last_assessed_at.isoformat()
                if mastery.last_assessed_at is not None
                else None,
            }
        )
    return skills


async def _skills_for_progress(
    db: AsyncSession, progress: Any, child_id: uuid.UUID
) -> list[dict[str, Any]] | None:
    skills = getattr(progress, "skills", None)
    if skills:
        try:
            return [
                item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                for item in skills
            ]
        except Exception:  # noqa: BLE001
            return list(skills)
    return await _load_skills(db, child_id)


# ---------------------------------------------------------------------------
# GET /family/children
# ---------------------------------------------------------------------------
async def get_children(db: AsyncSession, parent: User) -> FamilyChildrenOut:
    """Список активных детей с краткими сводками (+ исходящие pending-заявки)."""
    require_parent(parent)
    now = utcnow()
    links = (
        await db.scalars(
            select(ParentStudentLink)
            .where(
                ParentStudentLink.parent_user_id == parent.id,
                ParentStudentLink.status == "active",
            )
            .order_by(ParentStudentLink.accepted_at.desc(), ParentStudentLink.created_at.desc())
        )
    ).all()
    pending_links = (
        await db.scalars(
            select(ParentStudentLink)
            .where(
                ParentStudentLink.parent_user_id == parent.id,
                ParentStudentLink.status == "pending_student",
            )
            .order_by(ParentStudentLink.requested_at.desc(), ParentStudentLink.created_at.desc())
        )
    ).all()
    events = await _events_for_links(db, [link.id for link in list(links) + list(pending_links)])
    pending_out = [_link_out(link, parent, events.get(link.id, [])) for link in pending_links]
    unread_by_child, unread_total = await _unread_by_child(db, parent.id)

    items: list[FamilyChildSummary] = []
    for link in links:
        child = link.student
        if child is None:
            continue
        perms = _permission_values(link)
        entry = FamilyChildSummary(
            link_id=link.id,
            student=_user_brief(child),
            accepted_at=link.accepted_at,
            linked_at=link.accepted_at,
            share_history=bool(link.share_history),
            permissions=PermissionsOut(**perms),
            unread_notifications=int(unread_by_child.get(str(child.id), 0)),
        )
        if perms["view_progress"]:
            progress = await build_progress(db, child, days=30)
            entry.summary = progress.summary
            entry.readiness = progress.exam_readiness
            entry.weak_topics = progress.weak_topics
            entry.plan_progress = progress.plan_progress
            entry.last_activity = await _last_activity(db, child.id)
            entry.restricted = False
        else:
            entry.restricted = True
            if perms["view_statistics"]:
                entry.last_activity = await _last_activity(db, child.id)
        items.append(entry)

    return FamilyChildrenOut(
        items=items,
        children=items,
        pending_requests=pending_out,
        pending_requests_count=len(pending_out),
        unread_notifications_total=unread_total,
        generated_at=now,
    )


# ---------------------------------------------------------------------------
# GET /family/children/{student_id}/overview
# ---------------------------------------------------------------------------
async def get_overview(
    db: AsyncSession, parent: User, student_id: uuid.UUID
) -> FamilyChildOverview:
    link = await _get_active_link_for_parent(db, parent, student_id)
    # overview — базовая сводка прогресса; без view_progress раздел недоступен.
    _require_permission(link, "view_progress")
    child = await _child_for_link(db, link)
    now = utcnow()
    perms = _permission_values(link)

    profile = await db.get(UserProfile, child.id)
    profile_out = UserProfileOut.model_validate(profile) if profile is not None else None
    progress = await build_progress(db, child, days=30)
    skills = await _skills_for_progress(db, progress, child.id)

    statistics: dict[str, Any] | None = None
    if perms["view_statistics"]:
        statistics = {
            "summary": progress.summary.model_dump(mode="json"),
            "dynamics": [point.model_dump(mode="json") for point in progress.dynamics],
            "topics": [topic.model_dump(mode="json") for topic in progress.topics],
            "weak_topics": [topic.model_dump(mode="json") for topic in progress.weak_topics],
            "recent_attempts": [attempt.model_dump(mode="json") for attempt in progress.recent_attempts],
            "plan_progress": progress.plan_progress.model_dump(mode="json"),
            "skills": skills,
        }

    latest_diagnostic: DiagnosticSessionSummary | None = None
    if perms["view_diagnostics"]:
        diagnostic = await _latest_completed_diagnostic(db, child, profile)
        if diagnostic is not None:
            latest_diagnostic = _diagnostic_session_summary(diagnostic)

    plan: StudyPlanOut | None = None
    if perms["view_plan"]:
        plan = await get_plan_out(db, child)

    mistakes = await list_mistakes(db, child, status="all", limit=5, offset=0)
    unread_by_child, _unread_total = await _unread_by_child(db, parent.id)

    return FamilyChildOverview(
        student=_user_brief(child),
        link_id=link.id,
        accepted_at=link.accepted_at,
        permissions=PermissionsOut(**perms),
        profile=profile_out,
        goal=profile_out,
        progress=progress,
        summary=progress.summary,
        readiness=progress.exam_readiness,
        weak_topics=progress.weak_topics,
        latest_diagnostic=latest_diagnostic,
        plan=plan,
        plan_progress=progress.plan_progress,
        mistakes=mistakes.items,
        mistakes_count=mistakes.open_count + mistakes.resolved_count,
        open_mistakes_count=mistakes.open_count,
        statistics=statistics,
        skills=skills,
        unread_notifications=int(unread_by_child.get(str(child.id), 0)),
        generated_at=now,
    )


# ---------------------------------------------------------------------------
# GET /family/children/{student_id}/progress
# ---------------------------------------------------------------------------
async def get_child_progress(
    db: AsyncSession, parent: User, student_id: uuid.UUID, *, days: int = 30
) -> FamilyChildProgressOut:
    link = await _get_active_link_for_parent(db, parent, student_id)
    _require_permission(link, "view_progress")
    child = await _child_for_link(db, link)
    progress = await build_progress(db, child, days=days)
    skills = await _skills_for_progress(db, progress, child.id)
    data = progress.model_dump()
    data.pop("skills", None)
    return FamilyChildProgressOut(
        **data,
        skills=skills,
        student=_user_brief(child),
        permissions=PermissionsOut(**_permission_values(link)),
    )


# ---------------------------------------------------------------------------
# Диагностика / план
# ---------------------------------------------------------------------------
async def get_child_diagnostics(
    db: AsyncSession, parent: User, student_id: uuid.UUID
) -> FamilyChildDiagnosticsOut:
    link = await _get_active_link_for_parent(db, parent, student_id)
    _require_permission(link, "view_diagnostics")
    child = await _child_for_link(db, link)
    sessions = (
        await db.scalars(
            select(DiagnosticSession)
            .where(
                DiagnosticSession.user_id == child.id,
                DiagnosticSession.status == "completed",
            )
            .order_by(DiagnosticSession.completed_at.desc(), DiagnosticSession.created_at.desc())
        )
    ).all()
    items = [_diagnostic_session_summary(session) for session in sessions]
    return FamilyChildDiagnosticsOut(items=items, total=len(items), generated_at=utcnow())


async def get_child_diagnostic_result(
    db: AsyncSession, parent: User, student_id: uuid.UUID, session_id: uuid.UUID
) -> DiagnosticResult:
    link = await _get_active_link_for_parent(db, parent, student_id)
    _require_permission(link, "view_diagnostics")
    child = await _child_for_link(db, link)
    # Existing ownership service: чужая/несуществующая сессия → 404 diagnostic_not_found;
    # незавершённая → 409 diagnostic_not_completed.
    return await get_diagnostic_result(db, child, session_id)


async def get_child_plan(
    db: AsyncSession, parent: User, student_id: uuid.UUID
) -> StudyPlanOut:
    link = await _get_active_link_for_parent(db, parent, student_id)
    _require_permission(link, "view_plan")
    child = await _child_for_link(db, link)
    plan = await get_plan_out(db, child)
    if plan is None:
        raise not_found(
            "plan_not_found",
            "План ещё не сформирован. Ученику нужно заполнить профиль и пройти диагностику.",
        )
    return plan


# ---------------------------------------------------------------------------
# История / ошибки ребёнка
# ---------------------------------------------------------------------------
async def get_child_history(
    db: AsyncSession, parent: User, student_id: uuid.UUID, **filters: Any
) -> HistoryListOut:
    link = await _get_active_link_for_parent(db, parent, student_id)
    _require_permission(link, "view_tutor_history")
    child = await _child_for_link(db, link)
    # effective plan ребёнка включает план родителя (FAMILY/PRO → больше history_days).
    return await list_history(db, child, **filters)


async def get_child_history_detail(
    db: AsyncSession,
    parent: User,
    student_id: uuid.UUID,
    activity_type: str,
    item_id: uuid.UUID,
) -> HistoryDetailOut:
    link = await _get_active_link_for_parent(db, parent, student_id)
    _require_permission(link, "view_tutor_history")
    child = await _child_for_link(db, link)
    return await get_history_detail(db, child, activity_type, item_id)


async def get_child_mistakes(
    db: AsyncSession, parent: User, student_id: uuid.UUID, **filters: Any
) -> MistakeListOut:
    link = await _get_active_link_for_parent(db, parent, student_id)
    _require_permission(link, "view_progress")
    child = await _child_for_link(db, link)
    return await list_mistakes(db, child, **filters)


# ---------------------------------------------------------------------------
# GET /family/children/{student_id}/report?days=30
# ---------------------------------------------------------------------------
async def _collect_activity(
    db: AsyncSession,
    child_id: uuid.UUID,
    period_start: date,
    period_end: date,
) -> tuple[list[ActivityDayOut], PeriodStatsOut]:
    """Активность по дням + итоги периода (попытки, тьютор, диагностика)."""
    start_dt = datetime.combine(period_start, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=timezone.utc)
    days_count = (period_end - period_start).days + 1
    buckets: dict[date, dict[str, Any]] = {}
    for offset in range(max(0, days_count)):
        day = period_start + timedelta(days=offset)
        buckets[day] = {
            "attempts": 0,
            "correct": 0,
            "study_ms": 0,
            "task_ids": set(),
            "tutor_sessions": 0,
            "tutor_solved": 0,
            "diagnostic_answers": 0,
        }

    attempt_rows = (
        await db.execute(
            select(
                TaskAttempt.created_at,
                TaskAttempt.is_correct,
                TaskAttempt.response_time_ms,
                TaskAttempt.task_id,
            ).where(
                TaskAttempt.user_id == child_id,
                TaskAttempt.reverted_at.is_(None),
                TaskAttempt.created_at >= start_dt,
                TaskAttempt.created_at < end_dt,
            )
        )
    ).all()
    for created_at, is_correct, response_time_ms, task_id in attempt_rows:
        day = created_at.astimezone(timezone.utc).date()
        bucket = buckets.get(day)
        if bucket is None:  # pragma: no cover - границы уже отфильтрованы SQL
            continue
        bucket["attempts"] += 1
        if is_correct:
            bucket["correct"] += 1
        bucket["study_ms"] += int(response_time_ms or 0)
        if is_correct:
            bucket["task_ids"].add(task_id)

    tutor_rows = (
        await db.execute(
            select(TutorSession.created_at, TutorSession.status).where(
                TutorSession.user_id == child_id,
                TutorSession.created_at >= start_dt,
                TutorSession.created_at < end_dt,
            )
        )
    ).all()
    for created_at, status in tutor_rows:
        bucket = buckets.get(created_at.astimezone(timezone.utc).date())
        if bucket is None:
            continue
        bucket["tutor_sessions"] += 1
        if status == "solved":
            bucket["tutor_solved"] += 1

    diagnostic_answer_rows = (
        await db.execute(
            select(DiagnosticAnswer.created_at).where(
                DiagnosticAnswer.user_id == child_id,
                DiagnosticAnswer.created_at >= start_dt,
                DiagnosticAnswer.created_at < end_dt,
            )
        )
    ).all()
    for (created_at,) in diagnostic_answer_rows:
        bucket = buckets.get(created_at.astimezone(timezone.utc).date())
        if bucket is not None:
            bucket["diagnostic_answers"] += 1

    diagnostic_count = int(
        await db.scalar(
            select(func.count())
            .select_from(DiagnosticSession)
            .where(
                DiagnosticSession.user_id == child_id,
                DiagnosticSession.status == "completed",
                DiagnosticSession.completed_at >= start_dt,
                DiagnosticSession.completed_at < end_dt,
            )
        )
        or 0
    )

    activity_by_day: list[ActivityDayOut] = []
    total_attempts = 0
    total_correct = 0
    total_study_ms = 0
    total_task_ids: set[uuid.UUID] = set()
    total_tutor = 0
    total_tutor_solved = 0
    for day in sorted(buckets):
        bucket = buckets[day]
        activity_by_day.append(
            ActivityDayOut(
                date=day,
                attempts=bucket["attempts"],
                correct=bucket["correct"],
                accuracy_percent=accuracy_percent(bucket["correct"], bucket["attempts"]),
                study_minutes=int(round(bucket["study_ms"] / 60000)),
                tutor_sessions=bucket["tutor_sessions"],
                diagnostic_answers=bucket["diagnostic_answers"],
                total_events=bucket["attempts"]
                + bucket["tutor_sessions"]
                + bucket["diagnostic_answers"],
            )
        )
        total_attempts += bucket["attempts"]
        total_correct += bucket["correct"]
        total_study_ms += bucket["study_ms"]
        total_task_ids.update(bucket["task_ids"])
        total_tutor += bucket["tutor_sessions"]
        total_tutor_solved += bucket["tutor_solved"]

    period_stats = PeriodStatsOut(
        date_from=period_start,
        date_to=period_end,
        attempts=total_attempts,
        correct=total_correct,
        accuracy_percent=accuracy_percent(total_correct, total_attempts),
        study_minutes=int(round(total_study_ms / 60000)),
        tasks_solved=len(total_task_ids),
        tutor_sessions=total_tutor,
        tutor_solved=total_tutor_solved,
        diagnostics=diagnostic_count,
    )
    return activity_by_day, period_stats


def _build_recommendations(
    progress: Any,
    diagnostic_summary: DiagnosticSessionSummary | None,
    critical_gaps: Sequence[Any],
) -> list[str]:
    """Детерминированные рекомендации строго из имеющихся данных (без прогнозов)."""
    recommendations: list[str] = []
    readiness = progress.exam_readiness
    if diagnostic_summary is None:
        recommendations.append(
            "Пройдите диагностику, чтобы оценить готовность и получить персональные рекомендации."
        )
    elif readiness.status == "insufficient_data":
        recommendations.append(
            "Для уверенной оценки готовности нужно больше данных: продолжайте решать задания."
        )

    for gap in list(critical_gaps)[:3]:
        if not isinstance(gap, dict):
            continue
        title = gap.get("title") or gap.get("skill_title") or gap.get("skill_code") or gap.get("code")
        recommendation = gap.get("recommendation")
        if recommendation:
            recommendations.append(str(recommendation))
        elif title:
            recommendations.append(
                f"Проработайте навык «{title}»: он отмечен как критический пробел."
            )

    for topic in list(progress.weak_topics)[:3]:
        recommendations.append(
            f"Повторите тему «{topic.title}»: освоено {topic.mastery_percent}%."
        )

    plan_progress = progress.plan_progress
    if plan_progress.total_items > 0:
        if plan_progress.completed_items >= plan_progress.total_items:
            recommendations.append(
                "План выполнен — обновите диагностику и составьте новый план."
            )
        else:
            recommendations.append(
                f"Продолжайте план: выполнено {plan_progress.completed_items} "
                f"из {plan_progress.total_items} пунктов."
            )

    summary = progress.summary
    if summary.attempts_count == 0 and diagnostic_summary is None:
        recommendations.append("Начните с диагностики или решите первое задание из каталога.")
    elif summary.attempts_count > 0:
        recommendations.append(
            f"Регулярность важнее объёма: точность {summary.accuracy_percent:.0f}% "
            f"на {summary.attempts_count} попытках."
        )

    deduped: list[str] = []
    for recommendation in recommendations:
        if recommendation not in deduped:
            deduped.append(recommendation)
    if not deduped:
        deduped.append("Продолжайте регулярные тренировки и следите за динамикой.")
    return deduped[:6]


async def get_child_report(
    db: AsyncSession, parent: User, student_id: uuid.UUID, *, days: int = 30
) -> FamilyReportOut:
    """GET /family/children/{id}/report?days=30 — агрегированный отчёт.

    Доступ: active-связь + ``view_progress``. Расширенная часть (сравнение с
    предыдущим периодом, динамика, навыки) — только при feature
    ``family_reports`` (FAMILY); иначе ``extended=false`` и поля ``null``.
    """
    link = await _get_active_link_for_parent(db, parent, student_id)
    _require_permission(link, "view_progress")
    child = await _child_for_link(db, link)
    now = utcnow()
    safe_days = max(1, min(int(days), 365))
    today = now.astimezone(timezone.utc).date()
    period_end = today
    period_start = today - timedelta(days=safe_days - 1)

    progress = await build_progress(db, child, days=safe_days)
    profile = await db.get(UserProfile, child.id)
    limits = await get_effective_limits(db, parent)
    extended = bool(limits.family_reports)

    diagnostic = await _latest_completed_diagnostic(db, child, profile)
    diagnostic_summary = _diagnostic_session_summary(diagnostic) if diagnostic is not None else None
    critical_gaps: list[Any] = []
    if diagnostic is not None and isinstance(diagnostic.result, dict):
        critical_gaps = list(diagnostic.result.get("critical_gaps") or [])

    activity_by_day, current_stats = await _collect_activity(
        db, child.id, period_start, period_end
    )

    comparison: ReportComparisonOut | None = None
    dynamics = None
    skills: list[dict[str, Any]] | None = None
    if extended:
        previous_end = period_start - timedelta(days=1)
        previous_start = previous_end - timedelta(days=safe_days - 1)
        _previous_activity, previous_stats = await _collect_activity(
            db, child.id, previous_start, previous_end
        )
        deltas: dict[str, float] = {
            "attempts": float(current_stats.attempts - previous_stats.attempts),
            "correct": float(current_stats.correct - previous_stats.correct),
            "accuracy_percent": round(
                float(current_stats.accuracy_percent) - float(previous_stats.accuracy_percent), 1
            ),
            "study_minutes": float(current_stats.study_minutes - previous_stats.study_minutes),
            "tasks_solved": float(current_stats.tasks_solved - previous_stats.tasks_solved),
            "tutor_sessions": float(current_stats.tutor_sessions - previous_stats.tutor_sessions),
            "diagnostics": float(current_stats.diagnostics - previous_stats.diagnostics),
        }
        comparison = ReportComparisonOut(
            current=current_stats, previous=previous_stats, deltas=deltas
        )
        dynamics = list(progress.dynamics)
        skills = await _load_skills(db, child.id)

    recommendations = _build_recommendations(progress, diagnostic_summary, critical_gaps)

    return FamilyReportOut(
        student=_user_brief(child),
        link_id=link.id,
        generated_at=now,
        days=safe_days,
        period_start=period_start,
        period_end=period_end,
        extended=extended,
        plan_code=limits.plan_code,
        permissions=PermissionsOut(**_permission_values(link)),
        summary=progress.summary,
        readiness=progress.exam_readiness,
        weak_topics=progress.weak_topics,
        critical_gaps=critical_gaps,
        activity_by_day=activity_by_day,
        plan_progress=progress.plan_progress,
        diagnostic_summary=diagnostic_summary,
        recommendations=recommendations,
        comparison=comparison,
        dynamics=dynamics,
        skills=skills,
    )


__all__ = [
    "PARENT_CONSENT_VERSION",
    "STUDENT_CONSENT_VERSION",
    "create_link_request",
    "get_child_diagnostic_result",
    "get_child_diagnostics",
    "get_child_history",
    "get_child_history_detail",
    "get_child_mistakes",
    "get_child_plan",
    "get_child_progress",
    "get_child_report",
    "get_children",
    "get_family_links",
    "get_link_requests",
    "get_overview",
    "require_parent",
    "require_student",
    "respond_link_request",
    "revoke_link",
    "update_link_permissions",
]
