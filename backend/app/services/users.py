"""Профиль пользователя и удаление аккаунта."""

from __future__ import annotations

from sqlalchemy import delete as sa_delete
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, validation_error
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Exam, StudyPlan, Subject, User, UserProfile
from app.schemas.users import ProfileUpdateRequest, UserMe, UserProfileOut, UserUpdateRequest

logger = get_logger("exam_tutor.users")


async def update_user(db: AsyncSession, user: User, payload: UserUpdateRequest) -> UserMe:
    """PATCH /users/me — обновить display_name."""
    if payload.display_name is not None:
        user.display_name = payload.display_name
    await db.commit()
    await db.refresh(user)
    return UserMe.from_orm_user(user)


async def upsert_profile(
    db: AsyncSession, user: User, payload: ProfileUpdateRequest
) -> UserProfileOut:
    """PUT /users/me/profile — идемпотентный upsert профиля.

    * Проверяет существование предмета и экзамена.
    * При смене exam_type/subject_code: сбрасывает diagnostic_completed и
      архивирует активный план (диагностика другого экзамена не учитывается).
    * При первом заполнении выставляет onboarding_completed=true.
    """
    # Родитель не проходит профиль ученика (profile = null) и не может его создать.
    if user.role != "student":
        raise AppError(
            "role_forbidden",
            "Профиль подготовки доступен только ученику. Родителю профиль не требуется.",
            403,
        )
    subject = await db.scalar(select(Subject).where(Subject.code == payload.subject_code))
    exam = None
    if subject is not None:
        exam = await db.scalar(
            select(Exam).where(
                Exam.subject_id == subject.id, Exam.exam_type == payload.exam_type
            )
        )
    if subject is None or exam is None:
        raise validation_error(
            details=[
                {
                    "field": "body.subject_code",
                    "message": "Предмет или экзамен для указанного типа не найдены.",
                }
            ]
        )

    now = utcnow()
    profile = await db.get(UserProfile, user.id)
    exam_changed = False
    if profile is None:
        profile = UserProfile(
            user_id=user.id,
            exam_type=payload.exam_type,
            subject_code=payload.subject_code,
            target_score=payload.target_score,
            exam_date=payload.exam_date,
            daily_minutes=payload.daily_minutes,
            onboarding_completed=True,
            diagnostic_completed=False,
        )
        db.add(profile)
        user.profile = profile
    else:
        exam_changed = (
            profile.exam_type != payload.exam_type
            or profile.subject_code != payload.subject_code
        )
        profile.exam_type = payload.exam_type
        profile.subject_code = payload.subject_code
        profile.target_score = payload.target_score
        profile.exam_date = payload.exam_date
        profile.daily_minutes = payload.daily_minutes
        profile.onboarding_completed = True
        if exam_changed:
            profile.diagnostic_completed = False

    if exam_changed:
        await db.execute(
            update(StudyPlan)
            .where(StudyPlan.user_id == user.id, StudyPlan.status == "active")
            .values(status="archived", archived_at=now)
        )
    else:
        # Активный план следует за целью/датой/нагрузкой профиля.
        await db.execute(
            update(StudyPlan)
            .where(StudyPlan.user_id == user.id, StudyPlan.status == "active")
            .values(
                target_score=payload.target_score,
                exam_date=payload.exam_date,
                daily_minutes=payload.daily_minutes,
                updated_at=now,
            )
        )
    await db.flush()
    await db.commit()
    await db.refresh(profile)
    return UserProfileOut.model_validate(profile)


async def delete_account(db: AsyncSession, user: User) -> None:
    """DELETE /users/me — каскадно удалить пользователя и все его данные.

    Каскады определены на уровне БД (ON DELETE CASCADE/SET NULL) во всех
    пользовательских таблицах; чужые данные не затрагиваются.
    """
    user_id = user.id
    await db.execute(sa_delete(User).where(User.id == user_id))
    await db.commit()
    logger.info("account_deleted", extra={"event": "account_deleted", "user_id": str(user_id)})


__all__ = ["delete_account", "update_user", "upsert_profile"]
