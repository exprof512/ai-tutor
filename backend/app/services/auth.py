"""Регистрация, вход, refresh-ротация и logout."""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, conflict, invalid_credentials, invalid_refresh_token
from app.core.logging import get_logger
from app.core.security import (
    TokenError,
    constant_time_compare,
    create_access_token,
    create_refresh_token,
    decode_refresh_token,
    dummy_verify,
    hash_password,
    hash_token,
    utcnow,
    verify_password,
)
from app.models import RefreshToken, User, UserProfile
from app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
)
from app.schemas.users import UserMe, UserProfileOut

logger = get_logger("exam_tutor.auth")


def _user_me(user: User, profile: UserProfile | None) -> UserMe:
    return UserMe(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        created_at=user.created_at,
        profile=UserProfileOut.model_validate(profile) if profile is not None else None,
    )


async def _issue_auth_response(
    db: AsyncSession,
    user: User,
    profile: UserProfile | None,
) -> AuthResponse:
    """Выпустить пару токенов и сохранить refresh-токен (jti + sha256)."""
    settings = get_settings()
    access_token, _access_jti, _access_exp = create_access_token(
        user.id, user.role, settings=settings
    )
    refresh_token, refresh_jti, refresh_exp = create_refresh_token(
        user.id, user.role, settings=settings
    )
    db.add(
        RefreshToken(
            user_id=user.id,
            jti=refresh_jti,
            token_hash=hash_token(refresh_token),
            expires_at=refresh_exp,
            created_at=utcnow(),
        )
    )
    await db.flush()
    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.access_ttl_seconds,
        user=_user_me(user, profile),
    )


async def register_user(db: AsyncSession, payload: RegisterRequest) -> AuthResponse:
    """POST /auth/register → 201 AuthResponse."""
    email = str(payload.email).strip().lower()
    role = str(getattr(payload, "role", "student") or "student").strip().lower()
    if role not in ("student", "parent"):
        # Публичная регистрация администратора запрещена (admin_users — отдельно).
        raise AppError(
            "role_forbidden",
            "Публичная регистрация доступна только ученику или родителю.",
            403,
        )
    existing_id = await db.scalar(select(User.id).where(User.email == email))
    if existing_id is not None:
        raise conflict("email_already_registered", "Этот email уже зарегистрирован.")
    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name,
        role=role,
        is_active=True,
    )
    db.add(user)
    try:
        await db.flush()
        response = await _issue_auth_response(db, user, None)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("email_already_registered", "Этот email уже зарегистрирован.")
    logger.info("user_registered", extra={"event": "user_registered", "user_id": str(user.id)})
    return response


async def login_user(db: AsyncSession, payload: LoginRequest) -> AuthResponse:
    """POST /auth/login → 200 AuthResponse. Ошибка не раскрывает, что неверно."""
    email = str(payload.email).strip().lower()
    user = await db.scalar(select(User).where(User.email == email))
    if user is None:
        dummy_verify()
        raise invalid_credentials()
    if not verify_password(payload.password, user.password_hash):
        raise invalid_credentials()
    if not user.is_active:
        raise invalid_credentials()
    response = await _issue_auth_response(db, user, user.profile)
    await db.commit()
    logger.info("user_logged_in", extra={"event": "user_logged_in", "user_id": str(user.id)})
    return response


async def refresh_auth(db: AsyncSession, payload: RefreshRequest) -> AuthResponse:
    """POST /auth/refresh → ротация refresh-токена (старый отзывается)."""
    token = payload.refresh_token
    try:
        claims = decode_refresh_token(token)
    except TokenError:
        raise invalid_refresh_token()

    now = utcnow()
    row = await db.scalar(select(RefreshToken).where(RefreshToken.jti == claims.jti))
    if (
        row is None
        or row.user_id != claims.user_id
        or row.revoked_at is not None
        or row.expires_at <= now
        or not constant_time_compare(row.token_hash, hash_token(token))
    ):
        raise invalid_refresh_token()

    user = await db.scalar(select(User).where(User.id == row.user_id))
    if user is None or not user.is_active:
        raise invalid_refresh_token()

    settings = get_settings()
    access_token, _access_jti, _access_exp = create_access_token(
        user.id, user.role, settings=settings
    )
    new_refresh, new_jti, new_exp = create_refresh_token(user.id, user.role, settings=settings)

    # Атомарный отзыв: повторное использование того же refresh при гонке получит 0 строк.
    result = await db.execute(
        update(RefreshToken)
        .where(RefreshToken.jti == row.jti, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now, replaced_by_jti=new_jti)
    )
    if result.rowcount != 1:
        await db.rollback()
        raise invalid_refresh_token()

    db.add(
        RefreshToken(
            user_id=user.id,
            jti=new_jti,
            token_hash=hash_token(new_refresh),
            expires_at=new_exp,
            created_at=now,
        )
    )
    await db.commit()
    logger.info("token_refreshed", extra={"event": "token_refreshed", "user_id": str(user.id)})
    return AuthResponse(
        access_token=access_token,
        refresh_token=new_refresh,
        token_type="bearer",
        expires_in=settings.access_ttl_seconds,
        user=_user_me(user, user.profile),
    )


async def logout_user(db: AsyncSession, user: User, payload: LogoutRequest) -> None:
    """POST /auth/logout → идемпотентно отозвать refresh, если он принадлежит пользователю."""
    token = payload.refresh_token
    try:
        claims = decode_refresh_token(token)
    except TokenError:
        return
    if claims.sub != str(user.id):
        return
    await db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.jti == claims.jti,
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
    )
    await db.commit()
    logger.info("user_logged_out", extra={"event": "user_logged_out", "user_id": str(user.id)})


__all__ = ["login_user", "logout_user", "refresh_auth", "register_user"]
