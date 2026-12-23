"""Google Play Billing: серверная проверка покупок и RTDN webhook.

Реализация best-effort и честная: без настроенных credentials (service-account
JSON + package name + установленный ``google-auth``) провайдер НЕ притворяется,
что проверил покупку, а выбрасывает ``billing_not_configured`` (503).

Используется Google Play Developer API:
* ``purchases.subscriptionsv2.get`` — чтение состояния подписки по purchase token;
* ``purchases.subscriptions.cancel`` / ``.revoke`` — отмена автопродления/отзыв.

Секреты (содержимое service-account JSON, webhook secret) читаются только из
окружения и никогда не логируются и не сохраняются в БД.

Переменные окружения:
* ``GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`` — JSON-строка service account или путь к файлу;
* ``GOOGLE_PLAY_PACKAGE_NAME`` — applicationId, например ``ru.examtutor.app``;
* ``GOOGLE_PLAY_WEBHOOK_SECRET`` — общий секрет для ``?token=`` RTDN webhook.

Для unit-тестов без сети предусмотрен DI: ``GooglePlayPaymentProvider(client=FakeClient())``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import importlib.util
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.services.billing.errors import BillingError, billing_not_configured
from app.services.billing.providers.base import (
    CheckoutIntent,
    PaymentProvider,
    ProviderResult,
    VerifiedPurchase,
    WebhookEvent,
)

API_BASE = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
SCOPE = "https://www.googleapis.com/auth/androidpublisher"
ENV_SERVICE_ACCOUNT = "GOOGLE_PLAY_SERVICE_ACCOUNT_JSON"
ENV_SERVICE_ACCOUNT_FILE = "GOOGLE_PLAY_SERVICE_ACCOUNT_FILE"
ENV_PACKAGE_NAME = "GOOGLE_PLAY_PACKAGE_NAME"
ENV_WEBHOOK_SECRET = "GOOGLE_PLAY_WEBHOOK_SECRET"

# Типы уведомлений RTDN (subscriptionNotification.notificationType).
NOTIFICATION_TYPES: dict[int, str] = {
    1: "recovered",
    2: "renewed",
    3: "canceled",
    4: "purchased",
    5: "on_hold",
    6: "in_grace_period",
    7: "restarted",
    8: "revoked",
    9: "expired",
    10: "paused",
    11: "pause_schedule_changed",
    12: "deferred",
    13: "pending_purchase_canceled",
}

# subscriptionState из purchases.subscriptionsv2 → нормализованный статус.
_STATE_MAP: dict[str, str] = {
    "SUBSCRIPTION_STATE_ACTIVE": "active",
    "SUBSCRIPTION_STATE_IN_GRACE_PERIOD": "past_due",
    "SUBSCRIPTION_STATE_ON_HOLD": "past_due",
    "SUBSCRIPTION_STATE_PAUSED": "past_due",
    "SUBSCRIPTION_STATE_CANCELED": "active",  # доступ до конца периода; autoRenew=false
    "SUBSCRIPTION_STATE_EXPIRED": "expired",
    "SUBSCRIPTION_STATE_PENDING": "pending",
    "SUBSCRIPTION_STATE_PENDING_PURCHASE_CANCELED": "canceled",
    "SUBSCRIPTION_STATE_UNSPECIFIED": "pending",
}


# ---------------------------------------------------------------------------
# Настройки из окружения (без утечки значений)
# ---------------------------------------------------------------------------
def get_package_name() -> str:
    return (os.getenv(ENV_PACKAGE_NAME) or "").strip()


def get_webhook_secret() -> str:
    return (os.getenv(ENV_WEBHOOK_SECRET) or "").strip()


def _load_service_account_info() -> dict[str, Any] | None:
    """Прочитать service-account JSON из env (JSON-строка или путь к файлу).

    Возвращает ``None`` при отсутствии/некорректности; текст ошибки не содержит
    содержимого секрета.
    """
    raw = (os.getenv(ENV_SERVICE_ACCOUNT) or "").strip()
    file_override = (os.getenv(ENV_SERVICE_ACCOUNT_FILE) or "").strip()
    if not raw and not file_override:
        return None
    try:
        if raw.startswith("{"):
            data = json.loads(raw)
        else:
            path = Path(raw or file_override).expanduser()
            if not path.is_file():
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("client_email") or not data.get("private_key"):
        return None
    return data


def _google_auth_available() -> bool:
    try:
        return (
            importlib.util.find_spec("google.oauth2") is not None
            and importlib.util.find_spec("google.auth.transport.requests") is not None
        )
    except (ImportError, ValueError):  # pragma: no cover - defensive
        return False


def is_google_play_configured() -> bool:
    """Настроен ли Google Play (env + google-auth). Ничего не раскрывает."""
    if not get_package_name() or _load_service_account_info() is None:
        return False
    return _google_auth_available()


# ---------------------------------------------------------------------------
# Разбор ответа purchases.subscriptionsv2.get
# ---------------------------------------------------------------------------
def parse_google_datetime(value: Any) -> datetime | None:
    """Разобрать RFC3339/ISO время Google в aware UTC."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _trim_play_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Безопасный (без purchase token) срез ответа Play для логов/событий."""
    items = []
    for item in data.get("lineItems") or []:
        if not isinstance(item, dict):
            continue
        plan = item.get("autoRenewingPlan") if isinstance(item.get("autoRenewingPlan"), dict) else {}
        items.append(
            {
                "productId": item.get("productId"),
                "expiryTime": item.get("expiryTime"),
                "autoRenewEnabled": bool(plan.get("autoRenewEnabled", False)),
            }
        )
    return {
        "subscriptionState": data.get("subscriptionState"),
        "latestOrderId": data.get("latestOrderId"),
        "startTime": data.get("startTime"),
        "acknowledgementState": data.get("acknowledgementState"),
        "lineItems": items,
    }


def map_subscription_v2(
    data: dict[str, Any],
    *,
    product_id: str,
    purchase_token: str,
    now: datetime | None = None,
) -> VerifiedPurchase:
    """Преобразовать ответ ``subscriptionsv2.get`` в :class:`VerifiedPurchase`.

    Не делает сетевых вызовов; используется провайдером и тестируется отдельно.
    """
    if not isinstance(data, dict):
        raise BillingError(
            "purchase_verification_failed",
            "Google Play вернул некорректный ответ при проверке покупки.",
            422,
        )
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)

    line_items = [item for item in (data.get("lineItems") or []) if isinstance(item, dict)]
    products = [str(item.get("productId")) for item in line_items if item.get("productId")]
    if line_items and product_id and product_id not in products:
        raise BillingError(
            "purchase_verification_failed",
            "Покупка Google Play оформлена для другого продукта.",
            422,
        )

    raw_state = str(data.get("subscriptionState") or "SUBSCRIPTION_STATE_UNSPECIFIED").upper()
    status = _STATE_MAP.get(raw_state, "pending")

    expiry_values = [
        parsed
        for parsed in (parse_google_datetime(item.get("expiryTime")) for item in line_items)
        if parsed is not None
    ]
    expiry_at = max(expiry_values) if expiry_values else None
    start_at = parse_google_datetime(data.get("startTime"))

    auto_renew = True
    if line_items:
        # autoRenewEnabled относится к autoRenewingPlan каждого lineItem.
        auto_renew = any(
            bool((item.get("autoRenewingPlan") or {}).get("autoRenewEnabled", False))
            for item in line_items
        )
    if raw_state == "SUBSCRIPTION_STATE_CANCELED":
        auto_renew = False

    cancel_at_period_end = not auto_renew and status in {"active", "trialing", "past_due"}

    # Play может вернуть ACTIVE для уже истёкшего периода (лагает состояние) —
    # не считаем такую покупку активной.
    if status in {"active", "trialing"} and expiry_at is not None and expiry_at <= moment:
        status = "expired"

    acknowledged = data.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"

    return VerifiedPurchase(
        provider="google_play",
        product_id=product_id or (products[0] if products else ""),
        purchase_token=purchase_token,
        status=status,
        order_id=(str(data["latestOrderId"]) if data.get("latestOrderId") else None),
        start_at=start_at,
        expiry_at=expiry_at,
        auto_renew=auto_renew,
        cancel_at_period_end=cancel_at_period_end,
        acknowledged=acknowledged,
        raw=_trim_play_payload(data),
    )


# ---------------------------------------------------------------------------
# Реальный HTTP-клиент Google Play Developer API (ленивая авторизация)
# ---------------------------------------------------------------------------
class GooglePlayApiClient:
    """Минимальный клиент Android Publisher API через httpx + google-auth.

    Создаётся лениво; import google-auth происходит только при первом вызове.
    """

    def __init__(
        self,
        *,
        package_name: str,
        service_account_info: dict[str, Any],
        timeout: float = 15.0,
    ) -> None:
        self.package_name = package_name
        self._info = service_account_info
        self._timeout = timeout
        self._credentials: Any = None

    def _build_credentials(self) -> Any:
        try:
            from google.auth.transport.requests import Request as GoogleAuthRequest
            from google.oauth2 import service_account
        except ImportError as exc:  # pragma: no cover - depends on optional dep
            raise billing_not_configured(
                "Google Play платежи не настроены: установите пакет google-auth "
                "(и requests) или используйте mock-провайдер."
            ) from exc
        try:
            self._credentials = service_account.Credentials.from_service_account_info(
                self._info, scopes=[SCOPE]
            )
        except Exception as exc:  # noqa: BLE001 - не раскрываем содержимое ключа
            raise billing_not_configured(
                "Google Play платежи не настроены: некорректный service-account JSON."
            ) from exc
        return self._credentials

    async def _access_token(self) -> str:
        if self._credentials is None:
            self._build_credentials()
        try:
            from google.auth.transport.requests import Request as GoogleAuthRequest

            await asyncio.to_thread(self._credentials.refresh, GoogleAuthRequest())
        except BillingError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise BillingError(
                "google_play_unavailable",
                "Не удалось авторизоваться в Google Play API. Попробуйте позже.",
                502,
            ) from exc
        token = getattr(self._credentials, "token", None)
        if not token:
            raise BillingError(
                "google_play_unavailable",
                "Не удалось получить access token Google Play API.",
                502,
            )
        return str(token)

    async def _request(
        self,
        method: str,
        url: str,
        *,
        token: str | None = None,
    ) -> dict[str, Any]:
        access_token = await self._access_token()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.request(
                    method,
                    url,
                    headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            raise BillingError(
                "google_play_unavailable",
                "Google Play API временно недоступен. Попробуйте позже.",
                502,
            ) from exc

        if response.status_code in (401, 403):
            raise billing_not_configured(
                "Google Play API отклонил credentials service account. Проверьте доступ в Play Console."
            )
        if response.status_code in (400, 404, 410):
            raise BillingError(
                "purchase_verification_failed",
                "Покупка Google Play не найдена или purchase token недействителен.",
                422,
            )
        if response.status_code >= 500:
            raise BillingError(
                "google_play_unavailable",
                "Google Play API временно недоступен. Попробуйте позже.",
                502,
            )
        if response.status_code >= 400:
            raise BillingError(
                "purchase_verification_failed",
                "Не удалось проверить покупку в Google Play.",
                422,
            )
        if not response.content:
            return {}
        try:
            payload = response.json()
        except ValueError as exc:
            raise BillingError(
                "google_play_unavailable", "Google Play API вернул некорректный ответ.", 502
            ) from exc
        return payload if isinstance(payload, dict) else {"value": payload}

    @staticmethod
    def _app_path(package_name: str) -> str:
        return f"{API_BASE}/{quote(package_name, safe='')}"

    async def get_subscription(self, package_name: str, purchase_token: str) -> dict[str, Any]:
        """``purchases.subscriptionsv2.get``."""
        url = (
            f"{self._app_path(package_name)}/purchases/subscriptionsv2/tokens/"
            f"{quote(purchase_token, safe='')}"
        )
        return await self._request("GET", url)

    async def cancel_subscription(
        self, package_name: str, product_id: str, purchase_token: str
    ) -> dict[str, Any]:
        """``purchases.subscriptions.cancel`` — отключить автопродление."""
        url = (
            f"{self._app_path(package_name)}/purchases/subscriptions/"
            f"{quote(product_id, safe='')}/tokens/{quote(purchase_token, safe='')}:cancel"
        )
        return await self._request("POST", url)

    async def revoke_subscription(
        self, package_name: str, product_id: str, purchase_token: str
    ) -> dict[str, Any]:
        """``purchases.subscriptions.revoke`` — отозвать доступ (для refund)."""
        url = (
            f"{self._app_path(package_name)}/purchases/subscriptions/"
            f"{quote(product_id, safe='')}/tokens/{quote(purchase_token, safe='')}:revoke"
        )
        return await self._request("POST", url)

    async def acknowledge_subscription(
        self, package_name: str, product_id: str, purchase_token: str
    ) -> dict[str, Any]:
        """``purchases.subscriptions.acknowledge`` — подтвердить покупку (3 дня)."""
        url = (
            f"{self._app_path(package_name)}/purchases/subscriptions/"
            f"{quote(product_id, safe='')}/tokens/{quote(purchase_token, safe='')}:acknowledge"
        )
        return await self._request("POST", url)


# ---------------------------------------------------------------------------
# RTDN webhook: разбор Pub/Sub push
# ---------------------------------------------------------------------------
def _sha_short(value: str, length: int = 40) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:length]


def _decode_pubsub_data(raw: str) -> dict[str, Any]:
    try:
        padded = raw + "=" * (-len(raw) % 4)
        decoded = base64.b64decode(padded.encode("ascii"), validate=False).decode("utf-8")
        data = json.loads(decoded)
    except (ValueError, UnicodeDecodeError) as exc:
        raise BillingError("invalid_webhook_payload", "Некорректные данные вебхука Google Play.", 400) from exc
    if not isinstance(data, dict):
        raise BillingError("invalid_webhook_payload", "Некорректные данные вебхука Google Play.", 400)
    return data


def parse_rtdn(payload: Any) -> WebhookEvent:
    """Разобрать RTDN-уведомление (Pub/Sub push или уже декодированный JSON).

    Поддерживаются ``subscriptionNotification``, ``voidedPurchaseNotification``,
    ``testNotification``. Секрет query-токена проверяется отдельно в сервисе.
    """
    if not isinstance(payload, dict):
        raise BillingError("invalid_webhook_payload", "Ожидается JSON-объект вебхука.", 400)

    message_id: str | None = None
    publish_time: datetime | None = None
    data: Any = None

    message = payload.get("message")
    if isinstance(message, dict):
        mid = message.get("messageId") or message.get("message_id")
        message_id = str(mid) if mid else None
        publish_time = parse_google_datetime(message.get("publishTime") or message.get("publish_time"))
        raw_data = message.get("data")
        if isinstance(raw_data, str):
            data = _decode_pubsub_data(raw_data)
        elif isinstance(raw_data, dict):
            data = raw_data
        else:
            data = None
    else:
        data = payload

    if not isinstance(data, dict):
        raise BillingError("invalid_webhook_payload", "В вебхуке отсутствуют данные уведомления.", 400)

    event_time_ms = data.get("eventTimeMillis")
    event_time = publish_time
    if event_time_ms is not None:
        try:
            event_time = datetime.fromtimestamp(int(event_time_ms) / 1000, tz=timezone.utc)
        except (TypeError, ValueError, OverflowError):
            pass

    package_name = data.get("packageName")
    base_raw: dict[str, Any] = {
        "packageName": package_name,
        "eventTimeMillis": event_time_ms,
        "messageId": message_id,
    }

    notification = data.get("subscriptionNotification")
    if isinstance(notification, dict) or (
        "purchaseToken" in data and "notificationType" in data
    ):
        sn = notification if isinstance(notification, dict) else data
        purchase_token = str(sn.get("purchaseToken") or "") or None
        product_id = sn.get("subscriptionId") or sn.get("productId")
        try:
            notification_type = int(sn.get("notificationType") or 0)
        except (TypeError, ValueError):
            notification_type = 0
        name = NOTIFICATION_TYPES.get(notification_type, f"notification_{notification_type}")
        if not purchase_token:
            raise BillingError("invalid_webhook_payload", "В уведомлении нет purchaseToken.", 400)
        event_id = message_id or f"rtdn_{_sha_short(f'{notification_type}:{purchase_token}:{event_time_ms}')}"
        raw = {
            **base_raw,
            "kind": "subscriptionNotification",
            "notificationType": notification_type,
            "productId": str(product_id) if product_id else None,
        }
        return WebhookEvent(
            provider="google_play",
            event_type=name,
            provider_event_id=event_id[:200],
            purchase_token=purchase_token,
            product_id=str(product_id) if product_id else None,
            notification_type=notification_type,
            event_time=event_time,
            raw=raw,
        )

    voided = data.get("voidedPurchaseNotification")
    if isinstance(voided, dict):
        purchase_token = str(voided.get("purchaseToken") or "") or None
        order_id = voided.get("orderId")
        event_id = message_id or f"voided_{_sha_short(f'{purchase_token}:{order_id}:{event_time_ms}')}"
        return WebhookEvent(
            provider="google_play",
            event_type="voided",
            provider_event_id=event_id[:200],
            purchase_token=purchase_token,
            order_id=str(order_id) if order_id else None,
            event_time=event_time,
            raw={**base_raw, "kind": "voidedPurchaseNotification", "orderId": order_id},
        )

    if data.get("testNotification") is not None:
        event_id = message_id or f"test_{_sha_short(f'{event_time_ms}:{package_name}')}"
        return WebhookEvent(
            provider="google_play",
            event_type="test",
            provider_event_id=event_id[:200],
            event_time=event_time,
            raw={**base_raw, "kind": "testNotification"},
        )

    raise BillingError("invalid_webhook_payload", "Неизвестный тип уведомления Google Play.", 400)


def verify_webhook_token(provided: str | None) -> None:
    """Constant-time проверка ``?token=`` для RTDN webhook.

    * секрет не настроен → 503 ``billing_not_configured``;
    * токен отсутствует/не совпал → 401 ``invalid_webhook_token``.
    """
    expected = get_webhook_secret()
    if not expected:
        raise billing_not_configured(
            "Вебхук Google Play не настроен: задайте GOOGLE_PLAY_WEBHOOK_SECRET."
        )
    candidate = provided if isinstance(provided, str) else ""
    if not candidate or not hmac.compare_digest(
        candidate.encode("utf-8"), expected.encode("utf-8")
    ):
        raise BillingError(
            "invalid_webhook_token",
            "Недействительный токен вебхука Google Play.",
            401,
        )


# ---------------------------------------------------------------------------
# Провайдер
# ---------------------------------------------------------------------------
class GooglePlayPaymentProvider(PaymentProvider):
    """Google Play Billing провайдер (реальная проверка + DI для тестов)."""

    name = "google_play"

    def __init__(self, *, client: Any = None, package_name: str | None = None) -> None:
        # client — объект с async get_subscription/cancel_subscription/revoke_subscription
        # (в тестах — fake; в проде создаётся лениво GooglePlayApiClient).
        self._client = client
        self._package_name = package_name
        self._resolved_client: Any = None

    @property
    def package_name(self) -> str:
        return self._package_name or get_package_name()

    @property
    def is_configured(self) -> bool:
        if self._client is not None:
            return True
        return is_google_play_configured()

    def _require_client(self) -> Any:
        if self._client is not None:
            return self._client
        if self._resolved_client is not None:
            return self._resolved_client
        package_name = self.package_name
        if not package_name:
            raise billing_not_configured(
                "Google Play платежи не настроены: задайте GOOGLE_PLAY_PACKAGE_NAME."
            )
        info = _load_service_account_info()
        if info is None:
            raise billing_not_configured(
                "Google Play платежи не настроены: задайте GOOGLE_PLAY_SERVICE_ACCOUNT_JSON "
                "(JSON-строку или путь к файлу service account)."
            )
        if not _google_auth_available():
            raise billing_not_configured(
                "Google Play платежи не настроены: установите пакет google-auth."
            )
        self._resolved_client = GooglePlayApiClient(package_name=package_name, service_account_info=info)
        return self._resolved_client

    async def create_checkout(
        self,
        *,
        user_id: Any,
        plan: Any,
        period: str,
        region: str | None = None,
    ) -> CheckoutIntent:
        product_id = (
            getattr(plan, "google_play_product_monthly", None)
            if period == "monthly"
            else getattr(plan, "google_play_product_yearly", None)
        )
        if not product_id:
            raise BillingError(
                "product_not_configured",
                "Для этого тарифа и периода не настроен продукт Google Play. Выберите другой период или обратитесь в поддержку.",
                422,
            )
        return CheckoutIntent(
            provider=self.name,
            requires_client_confirmation=True,
            product_id=str(product_id),
            message=(
                "Подтвердите покупку в Google Play, затем отправьте purchase_token "
                "на POST /billing/google-play/verify."
            ),
            raw={"plan_code": getattr(plan, "code", None), "period": period},
        )

    def _product_id_from_verified(self, subscription: Any, plan: Any = None) -> str | None:
        if plan is not None:
            attr = (
                "google_play_product_monthly"
                if getattr(subscription, "billing_period", "monthly") == "monthly"
                else "google_play_product_yearly"
            )
            product_id = getattr(plan, attr, None)
            if product_id:
                return str(product_id)
        return None

    async def verify_purchase(
        self,
        *,
        product_id: str,
        purchase_token: str,
        plan: Any = None,
    ) -> VerifiedPurchase:
        client = self._require_client()
        data = await client.get_subscription(self.package_name, purchase_token)
        return map_subscription_v2(data, product_id=product_id, purchase_token=purchase_token)

    async def _resolve_product_id(
        self, subscription: Any, product_id: str | None, plan: Any = None
    ) -> str:
        if product_id:
            return product_id
        from_plan = self._product_id_from_verified(subscription, plan)
        if from_plan:
            return from_plan
        token = getattr(subscription, "provider_subscription_id", None)
        if token:
            try:
                verified = await self.verify_purchase(
                    product_id="", purchase_token=str(token), plan=plan
                )
                if verified.product_id:
                    return verified.product_id
            except BillingError:
                pass
        raise BillingError(
            "provider_subscription_missing",
            "Не удалось определить продукт Google Play для подписки.",
            409,
        )

    async def cancel(
        self,
        *,
        subscription: Any,
        immediate: bool = False,
        product_id: str | None = None,
    ) -> ProviderResult:
        client = self._require_client()
        token = getattr(subscription, "provider_subscription_id", None)
        if not token:
            raise BillingError(
                "provider_subscription_missing",
                "Подписка не связана с Google Play (нет purchase token).",
                409,
            )
        resolved_product = await self._resolve_product_id(subscription, product_id)
        if immediate:
            await client.revoke_subscription(self.package_name, resolved_product, str(token))
            message = "Подписка Google Play отозвана немедленно."
        else:
            await client.cancel_subscription(self.package_name, resolved_product, str(token))
            message = (
                "Автопродление Google Play отключено; доступ сохранится до конца "
                "оплаченного периода."
            )
        return ProviderResult(ok=True, message=message, raw={"immediate": bool(immediate)})

    async def acknowledge(
        self, *, subscription: Any, product_id: str | None = None, plan: Any = None
    ) -> ProviderResult:
        """Подтвердить покупку в Google Play (best-effort, в течение 3 дней)."""
        client = self._require_client()
        token = getattr(subscription, "provider_subscription_id", None)
        if not token:
            raise BillingError(
                "provider_subscription_missing",
                "Подписка не связана с Google Play (нет purchase token).",
                409,
            )
        resolved_product = await self._resolve_product_id(
            subscription, product_id, plan or getattr(subscription, "plan", None)
        )
        await client.acknowledge_subscription(self.package_name, resolved_product, str(token))
        return ProviderResult(ok=True, message="Покупка подтверждена в Google Play.")

    async def resume(self, *, subscription: Any, plan: Any = None) -> ProviderResult:
        raise BillingError(
            "resume_not_supported",
            "Возобновление подписки Google Play выполняется повторной покупкой в приложении "
            "с последующей проверкой purchase_token.",
            409,
        )

    async def restore(
        self,
        *,
        user_id: Any,
        purchases: list[dict[str, str]],
    ) -> list[VerifiedPurchase]:
        verified: list[VerifiedPurchase] = []
        for item in purchases:
            if not isinstance(item, dict) or not item.get("product_id") or not item.get("purchase_token"):
                raise BillingError(
                    "invalid_restore_payload",
                    "Каждая покупка для восстановления должна содержать product_id и purchase_token.",
                    422,
                )
            verified.append(
                await self.verify_purchase(
                    product_id=str(item["product_id"]), purchase_token=str(item["purchase_token"])
                )
            )
        return verified

    async def refund(
        self,
        *,
        payment: Any,
        subscription: Any = None,
        amount_cents: int | None = None,
        reason: str | None = None,
    ) -> ProviderResult:
        client = self._require_client()
        if subscription is None:
            raise BillingError(
                "provider_subscription_missing",
                "Платёж Google Play не связан с подпиской — возврат через API невозможен.",
                409,
            )
        token = getattr(subscription, "provider_subscription_id", None)
        if not token:
            raise BillingError(
                "provider_subscription_missing",
                "Подписка не связана с Google Play (нет purchase token).",
                409,
            )
        plan = getattr(subscription, "plan", None)
        product_id = await self._resolve_product_id(subscription, None, plan)
        await client.revoke_subscription(self.package_name, product_id, str(token))
        return ProviderResult(
            ok=True,
            provider_refund_id=None,
            message=(
                "Подписка отозвана в Google Play. Возврат средств оформляется в Google Play "
                "Console (API не выполняет денежный возврат)."
            ),
            raw={"revoked": True, "amount_cents": amount_cents, "reason": reason},
        )

    async def parse_webhook(
        self,
        payload: Any,
        headers: dict[str, str] | None = None,
    ) -> WebhookEvent:
        return parse_rtdn(payload)

    async def reconcile(
        self,
        *,
        subscription: Any,
        now: datetime | None = None,
    ) -> ProviderResult:
        token = getattr(subscription, "provider_subscription_id", None)
        if not token or not self.is_configured:
            return ProviderResult(
                ok=True,
                message="Google Play не настроен: внешняя сверка пропущена.",
                raw={"skipped": "billing_not_configured"},
            )
        try:
            verified = await self.verify_purchase(product_id="", purchase_token=str(token))
        except BillingError as exc:
            return ProviderResult(ok=False, code=exc.code, message=exc.message, raw={"error": exc.code})
        return ProviderResult(ok=True, raw={"verified": verified.raw, "status": verified.status})


__all__ = [
    "ENV_PACKAGE_NAME",
    "ENV_SERVICE_ACCOUNT",
    "ENV_SERVICE_ACCOUNT_FILE",
    "ENV_WEBHOOK_SECRET",
    "GooglePlayApiClient",
    "GooglePlayPaymentProvider",
    "NOTIFICATION_TYPES",
    "get_package_name",
    "get_webhook_secret",
    "is_google_play_configured",
    "map_subscription_v2",
    "parse_google_datetime",
    "parse_rtdn",
    "verify_webhook_token",
]
