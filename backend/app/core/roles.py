"""Проверки ролей приложения (Extension v2: student / parent).

Публичная регистрация и JWT-пользователи бывают только ``student`` или
``parent``; администраторы живут в отдельной таблице ``admin_users``.
Родитель не должен создавать ученические данные (попытки, диагностики,
тьютор-сессии, профиль подготовки) — соответствующие маршруты вызывают
:func:`require_student` и возвращают 403 ``role_forbidden``.
"""

from __future__ import annotations

from typing import Any

from app.core.errors import AppError

ROLE_FORBIDDEN = "role_forbidden"


def require_role(user: Any, *roles: str) -> None:
    """Разрешить действие только указанным ролям (иначе 403 role_forbidden)."""
    user_role = getattr(user, "role", None)
    if user_role in roles:
        return
    if roles == ("student",):
        message = "Действие доступно только ученику."
    elif roles == ("parent",):
        message = "Действие доступно только родителю."
    else:
        message = "Действие недоступно для вашей роли."
    raise AppError(ROLE_FORBIDDEN, message, 403, details=[{"role": str(user_role or "")}])


def require_student(user: Any) -> None:
    require_role(user, "student")


def require_parent(user: Any) -> None:
    require_role(user, "parent")


__all__ = ["ROLE_FORBIDDEN", "require_parent", "require_role", "require_student"]
