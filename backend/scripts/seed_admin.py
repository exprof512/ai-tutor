"""Идемпотентный seed администратора админ-панели.

Источник учётных данных — только переменные окружения ``ADMIN_EMAIL``,
``ADMIN_PASSWORD``, ``ADMIN_NAME`` (или те же ключи в ``.env`` / ``backend/.env``).
Пароль по умолчанию НЕ задаётся; без ``ADMIN_EMAIL``/``ADMIN_PASSWORD``
администратор не создаётся (предупреждение в stderr).

Использование::

    cd backend
    .venv\\Scripts\\python.exe scripts/seed_admin.py

Хук для ``app.db.seed``: ``await seed_admin(db)`` — без commit (flush only).
Скрипт печатает только email и признак created; пароль/хеш не логируются.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

# Позволяет запускать файл напрямую: python scripts/seed_admin.py
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from pydantic_settings import BaseSettings, SettingsConfigDict  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.config import BACKEND_DIR as APP_BACKEND_DIR, ROOT_DIR  # noqa: E402
from app.core.logging import get_logger  # noqa: E402
from app.core.security import hash_password, utcnow, verify_password  # noqa: E402
from app.models import AdminUser  # noqa: E402

logger = get_logger("exam_tutor.seed_admin")

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256
DEFAULT_ADMIN_NAME = "Администратор"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AdminSeedSettings(BaseSettings):
    """Только ADMIN_* ключи; читает process env, backend/.env, корневой .env."""

    model_config = SettingsConfigDict(
        env_file=(str(APP_BACKEND_DIR / ".env"), str(ROOT_DIR / ".env")),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    admin_email: str = ""
    admin_password: str = ""
    admin_name: str = ""


def _load_env_values() -> tuple[str, str, str]:
    settings = AdminSeedSettings()
    return (
        (settings.admin_email or "").strip(),
        settings.admin_password or "",
        (settings.admin_name or "").strip(),
    )


def _validate_email(email: str) -> str:
    normalized = email.strip().lower()
    if len(normalized) > 254 or not _EMAIL_RE.match(normalized):
        raise ValueError("ADMIN_EMAIL: некорректный email.")
    return normalized


def _validate_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"ADMIN_PASSWORD слишком короткий: минимум {MIN_PASSWORD_LENGTH} символов."
        )
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"ADMIN_PASSWORD слишком длинный: максимум {MAX_PASSWORD_LENGTH} символов."
        )
    return password


async def seed_admin(
    db: AsyncSession,
    *,
    email: str | None = None,
    password: str | None = None,
    display_name: str | None = None,
    commit: bool = False,
) -> AdminUser | None:
    """Создать/обновить администратора. Идемпотентно; flush (commit — по флагу).

    * Нет ``ADMIN_EMAIL`` или ``ADMIN_PASSWORD`` → предупреждение, ``None``.
    * Невалидный email / пароль короче 10 → ``ValueError``.
    * Существующий admin: обновляются display_name (если задан), is_active=True,
      пароль (если отличается от env); роль не понижается.
    * Пароль/хеш никогда не логируются и не печатаются.
    """
    env_email, env_password, env_name = _load_env_values()
    raw_email = (email if email is not None else env_email).strip()
    raw_password = password if password is not None else env_password
    raw_name = (display_name if display_name is not None else env_name).strip()

    if not raw_email or not raw_password:
        logger.warning(
            "seed_admin_skipped_no_credentials",
            extra={"event": "seed_admin_skipped_no_credentials"},
        )
        return None

    admin_email = _validate_email(raw_email)
    admin_password = _validate_password(raw_password)
    admin_name = (raw_name or DEFAULT_ADMIN_NAME)[:60]

    existing = await db.scalar(select(AdminUser).where(AdminUser.email == admin_email))
    if existing is None:
        admin = AdminUser(
            email=admin_email,
            password_hash=hash_password(admin_password),
            display_name=admin_name,
            role="superadmin",
            is_active=True,
        )
        db.add(admin)
        await db.flush()
        logger.info(
            "seed_admin_created",
            extra={"event": "seed_admin_created", "admin_email": admin_email, "admin_created": True},
        )
        created = True
    else:
        admin = existing
        changed = False
        if raw_name and admin.display_name != admin_name:
            admin.display_name = admin_name
            changed = True
        if not admin.is_active:
            admin.is_active = True
            changed = True
        if not verify_password(admin_password, admin.password_hash):
            admin.password_hash = hash_password(admin_password)
            changed = True
        if changed:
            admin.updated_at = utcnow()
            await db.flush()
        logger.info(
            "seed_admin_exists",
            extra={"event": "seed_admin_exists", "admin_email": admin_email, "admin_created": False},
        )
        created = False

    if commit:
        await db.commit()
    try:
        print(f"{admin.email} created={str(created).lower()}")
    except Exception:  # pragma: no cover - stdout может отсутствовать
        pass
    return admin


async def _main() -> int:
    from app.db.session import async_session_factory, dispose_engine

    try:
        async with async_session_factory() as session:
            try:
                admin = await seed_admin(session)
            except ValueError as exc:
                print(f"Ошибка конфигурации ADMIN_*: {exc}", file=sys.stderr)
                return 1
            except Exception as exc:  # noqa: BLE001 - не печатаем секреты/стек с параметрами
                await session.rollback()
                print(
                    "Не удалось создать администратора. Проверьте, что миграции применены "
                    f"(таблица admin_users) и БД доступна: {type(exc).__name__}.",
                    file=sys.stderr,
                )
                return 1
        if admin is None:
            print(
                "ADMIN_EMAIL/ADMIN_PASSWORD не заданы — администратор не создан. "
                "Задайте их в окружении или .env (пароль — минимум 10 символов).",
                file=sys.stderr,
            )
        return 0
    finally:
        try:
            await dispose_engine()
        except Exception:  # pragma: no cover
            pass


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
