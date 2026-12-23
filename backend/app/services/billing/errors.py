"""Доменные ошибки биллинга.

Наследуем :class:`app.core.errors.AppError`, чтобы единый обработчик ошибок
FastAPI отдал стандартный конверт ``{"error": {"code", "message", "details"?}}``.

Особенность: для 402-ошибок квот спецификация требует ``details`` **объектом**
(``{metric, limit, period, used, resets_at, upgrade_required, message}``), а
базовый ``AppError`` умеет только список. Поэтому ``BillingError`` переопределяет
``to_envelope`` и сохраняет ``details`` как есть. ``isinstance(exc, AppError)``
остаётся истинным.
"""

from __future__ import annotations

from typing import Any, Mapping

from app.core.errors import AppError


class BillingError(AppError):
    """Ошибка биллинга с произвольным ``details`` (объект или список)."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: Mapping[str, Any] | list[Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        # details передаём отдельно: базовый класс нормализует его в список.
        super().__init__(code, message, status_code=status_code, details=None, headers=headers)
        self.details = dict(details) if isinstance(details, Mapping) else details

    def to_envelope(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            error["details"] = self.details
        return {"error": error}


# ---------------------------------------------------------------------------
# Частые ошибки биллинга
# ---------------------------------------------------------------------------
def billing_not_configured(
    message: str = "Платёжный провайдер не настроен. Обратитесь в поддержку.",
) -> BillingError:
    return BillingError("billing_not_configured", message, 503)


def plan_not_found() -> BillingError:
    return BillingError("plan_not_found", "Тариф не найден.", 404)


def subscription_not_found() -> BillingError:
    return BillingError("subscription_not_found", "Подписка не найдена.", 404)


def payment_not_found() -> BillingError:
    return BillingError("payment_not_found", "Платёж не найден.", 404)


def subscription_exists() -> BillingError:
    return BillingError(
        "subscription_exists",
        "У вас уже есть активная подписка. Сначала отмените её, затем оформите новую.",
        409,
    )


def plan_not_purchasable(message: str = "Этот тариф нельзя оформить как подписку.") -> BillingError:
    return BillingError("plan_not_purchasable", message, 422)


__all__ = [
    "BillingError",
    "billing_not_configured",
    "payment_not_found",
    "plan_not_found",
    "plan_not_purchasable",
    "subscription_exists",
    "subscription_not_found",
]
