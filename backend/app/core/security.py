"""Безопасность: Argon2id-хеширование паролей и JWT access/refresh.

* Пароли хешируются ``pwdlib`` (Argon2id) — открытый пароль нигде не хранится.
* JWT подписываются HS256; в payload есть ``sub``, ``type`` (access|refresh),
  ``jti``, ``iat``, ``exp``, ``iss``, ``aud`` и ``role``.
* Refresh-токены дополнительно хранятся в БД (jti + sha256-хеш) для ротации и
  отзыва. Сравнение хешей — ``hmac.compare_digest``.
* Токены и пароли никогда не логируются.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import Settings, get_settings

# pwdlib.recommended() → Argon2id (m=65536, t=3, p=4) + безопасные параметры.
_password_hasher = PasswordHash.recommended()

# Фиктивный Argon2id-хеш для выравнивания времени ответа при несуществующем email.
_DUMMY_HASH = _password_hasher.hash("exam-tutor-dummy-password-0")


def utcnow() -> datetime:
    """Текущее время в UTC (aware)."""
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    """Захешировать пароль Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Проверить пароль по хешу; при повреждённом хеше вернуть False."""
    if not password or not password_hash:
        return False
    try:
        return bool(_password_hasher.verify(password, password_hash))
    except Exception:
        return False


def dummy_verify() -> None:
    """Выполнить проверку по фиктивному хешу (защита от timing-энумерации)."""
    try:
        _password_hasher.verify("exam-tutor-dummy-password-0", _DUMMY_HASH)
    except Exception:  # pragma: no cover
        pass


def constant_time_compare(left: str, right: str) -> bool:
    """Сравнение строк за постоянное (относительно длины) время."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def hash_token(token: str) -> str:
    """SHA-256 от токена для хранения в БД (сам токен не хранится)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_jti() -> str:
    return secrets.token_hex(16)


class TokenError(Exception):
    """Токен отсутствует, просрочен, повреждён или имеет неверный тип."""


@dataclass(frozen=True, slots=True)
class TokenClaims:
    sub: str
    jti: str
    type: str
    exp: datetime
    iat: datetime
    role: str | None = None

    @property
    def user_id(self) -> uuid.UUID:
        return uuid.UUID(self.sub)


def _encode(
    *,
    user_id: uuid.UUID,
    token_type: str,
    ttl_seconds: int,
    jti: str,
    role: str | None,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    issued_at = now or utcnow()
    expires_at = issued_at + timedelta(seconds=int(ttl_seconds))
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "type": token_type,
        "jti": jti,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    if role:
        payload["role"] = role
    if token_type == "refresh":
        payload["tv"] = 1  # версия схемы refresh-токена
    token = jwt.encode(payload, settings.signing_key, algorithm=settings.jwt_algorithm)
    return token, expires_at


def create_access_token(
    user_id: uuid.UUID,
    role: str | None = None,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> tuple[str, str, datetime]:
    """Создать access-токен. Возвращает ``(token, jti, expires_at)``."""
    settings = settings or get_settings()
    jti = new_jti()
    token, expires_at = _encode(
        user_id=user_id,
        token_type="access",
        ttl_seconds=settings.access_ttl_seconds,
        jti=jti,
        role=role,
        settings=settings,
        now=now,
    )
    return token, jti, expires_at


def create_refresh_token(
    user_id: uuid.UUID,
    role: str | None = None,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> tuple[str, str, datetime]:
    """Создать refresh-токен. Возвращает ``(token, jti, expires_at)``."""
    settings = settings or get_settings()
    jti = new_jti()
    token, expires_at = _encode(
        user_id=user_id,
        token_type="refresh",
        ttl_seconds=settings.refresh_ttl_seconds,
        jti=jti,
        role=role,
        settings=settings,
        now=now,
    )
    return token, jti, expires_at


def decode_token(
    token: str,
    *,
    expected_type: str | None = None,
    settings: Settings | None = None,
) -> TokenClaims:
    """Проверить подпись/срок/издателя и вернуть claims. Бросает TokenError."""
    settings = settings or get_settings()
    if not token or not isinstance(token, str):
        raise TokenError("empty token")
    try:
        payload = jwt.decode(
            token,
            settings.signing_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["exp", "iat", "sub", "type", "jti"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError("invalid token") from exc

    token_type = str(payload.get("type") or "")
    if expected_type is not None and token_type != expected_type:
        raise TokenError("wrong token type")
    sub = str(payload.get("sub") or "")
    jti = str(payload.get("jti") or "")
    try:
        uuid.UUID(sub)
        exp = datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc)
        iat = datetime.fromtimestamp(int(payload["iat"]), tz=timezone.utc)
    except (ValueError, KeyError, TypeError) as exc:
        raise TokenError("malformed claims") from exc
    if not jti:
        raise TokenError("missing jti")
    return TokenClaims(sub=sub, jti=jti, type=token_type, exp=exp, iat=iat, role=payload.get("role"))


def decode_access_token(token: str, *, settings: Settings | None = None) -> TokenClaims:
    return decode_token(token, expected_type="access", settings=settings)


def decode_refresh_token(token: str, *, settings: Settings | None = None) -> TokenClaims:
    return decode_token(token, expected_type="refresh", settings=settings)


__all__ = [
    "TokenClaims",
    "TokenError",
    "constant_time_compare",
    "create_access_token",
    "create_refresh_token",
    "decode_access_token",
    "decode_refresh_token",
    "decode_token",
    "dummy_verify",
    "hash_password",
    "hash_token",
    "new_jti",
    "utcnow",
    "verify_password",
]
