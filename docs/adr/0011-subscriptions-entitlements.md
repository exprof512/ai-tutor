# ADR 0011 — Тарифы, entitlements и платежи: конфигурируемые планы, effective plan и провайдеры

- **Статус:** принято; реализация в работе (2026-12-23); реальный Google Play — 1.2
- **Дата:** 2026-12-23
- **Контекст:** [`BILLING.md`](../BILLING.md), [`ECONOMICS.md`](../ECONOMICS.md), [`EXTENSION_SPEC.md`](../EXTENSION_SPEC.md) §2.4, [`MASTER_PROMPT_V2.md`](../MASTER_PROMPT_V2.md) §5
- **Связанные ADR:** 0006 (auth), 0010 (семья), 0014 (админка)

## Контекст

Нужна монетизация: FREE/PRO/FAMILY, лимиты на AI-сообщения/диагностики/попытки, семейный план с несколькими детьми, пробный период, отмена/возврат/восстановление, админ-управление ценами и лимитами. Аудитория — несовершеннолетние в России; Android-канал — Google Play Billing. Нельзя: хранить карточные данные, зашивать цены в код, показывать «безлимит», включать платный доступ по клиентскому флагу, заявлять production-готовность без реального Play-аккаунта. Цены ещё не утверждены; нужен безопасный placeholder-режим.

## Решение

1. **Планы — данные, не код:** `subscription_plans` (features/limits/цены/region_prices/trial_days/Google Play product IDs) + `backend/content/plans.json` как стартовый seed; изменение — через админку/БД без деплоя. Цены стартуют как `null`, `is_placeholder_pricing=true`; **выдуманные цены запрещены**.
2. **Effective plan = максимум по рангу** `free < pro < family` среди собственной активной подписки и активных подписок родителей, с которыми пользователь связан active-связью. Ребёнок получает преимущества семейного плана; `max_children` — только по плану родителя. `user_entitlements` — история/производная, источник истины — активная подписка + план; пересчёт при изменениях.
3. **Квоты на сервере:** `usage_counters` (метрики `ai_messages` день/месяц, `diagnostics` месяц, `catalog_attempts` день), атомарный инкремент; превышение → `402 quota_exceeded` с `details {metric, limit, period, used, resets_at, upgrade_required, message}`; стоимость AI → `402 cost_limit_reached`; история → `history_days`/`history_limited`. `402` ≠ `429`.
4. **Платёжная абстракция `PaymentProvider`:** `create_checkout`, `verify_purchase`, `cancel`, `resume`, `restore`, `refund`, `parse_webhook`, `reconcile`. Реализации: `MockPaymentProvider` (local/demo, полностью рабочий, без денег), `GooglePlayPaymentProvider` (серверная проверка purchase token через Google Play Developer API, service-account, RTDN webhook с secret constant-time и идемпотентностью по `billing_events(provider_event_id)`), `ManualProvider` (админ).
5. **Google Play:** product ID = `plan.google_play_product_{monthly|yearly}`; Android Play Billing → `POST /billing/google-play/verify`; активация только после серверной проверки; webhook — без JWT, но с секретом; без credentials — `503 billing_not_configured`; секреты только env/файл. В 1.1 — unit-тесты с моками; реальный Play — 1.2.
6. **Жизненный цикл:** `trialing → active → past_due → canceled/expired`; `cancel_at_period_end` (по умолчанию), immediate — по запросу; `resume`, `restore`, `refund` (админ), `reconcile` (старт/расписание/админ). Mock продлевает active/trialing без cancel, истёкшие → expired. Proration/upgrade нет: 409 + отмена/новая покупка.
7. **Деньги:** суммы в минимальных единицах, ISO-4217; `payments`/`receipt` без карточных данных; карты не проходят через backend; чеки/оферта/налог/54-ФЗ/автопродление — 1.2.
8. **Cost guard + fair use:** лимиты `ai_cost_per_day_usd` (FREE $0.05 / PRO $1 / FAMILY $2), rate limit; глобальный `AI_DAILY_COST_LIMIT_USD` — целевой предохранитель (в коде/`.env.example` на 2026-12-23 не подтверждён); fair use — запрет перепродажи/автоматизации/обхода; экономика — [`ECONOMICS.md`](../ECONOMICS.md).
9. **Админ-управление:** `GET/PATCH /admin/plans`, `GET /admin/subscriptions`, cancel/refund/reconcile, аудит; изменения не затираются повторным seed.

## Последствия

**Положительные**

- Цены/лимиты меняются без релиза; можно тестировать тарифы и регионы.
- Единая точка прав — сервер; клиент не может «включить» PRO; семейный доступ и квоты согласованы с FAMILY_PRIVACY.
- Mock-провайдер позволяет полностью пройти локальный E2E; Google Play-адаптер изолирован и тестируем моками.
- Явные `402` и usage делают лимиты понятными; cost guard защищает маржу.

**Отрицательные / риски**

- Effective plan зависит от связей и подписок — сложные случаи (несколько родителей, отзыв связи, истечение) требуют пересчёта и тестов; возможны «залипшие» права при ошибке.
- Онлайн-калибровка цен/лимитов без версионирования может менять условия действующих подписок; нужна политика (цены — для новых покупок; оферта — 1.2).
- Google Play: реальные verify/RTDN/acknowledge/grace/refund не проверены; product ID и base plans нужно синхронизировать с Play Console; возможны расхождения региональных цен.
- Квоты и стоимость AI чувствительны к гонкам; нужен атомарный инкремент и тесты обхода.
- Цены не утверждены: продукт не готов к реальным списаниям; `is_placeholder_pricing` должен быть виден.
- Proration отсутствует — апгрейд только через отмену/новую покупку; UX может быть неудобным.
- Безлимит не продаётся; тяжёлые пользователи могут быть убыточны — нужны лимиты и fair use.

**Меры:** effective-plan тесты (own/family/revoke/expire), идемпотентность verify/webhook, constant-time secret, атомарные счётчики, `billing_events`/audit, честные UI-тексты, placeholder-цены, 1.2 — Play sandbox, оферта, юрист, cost-алерты.

## Альтернативы

- **Хардкод тарифов в коде** — отклонено: изменение цен = деплой, невозможно A/B и регионы.
- **Клиентские entitlements/локальная активация** — отклонено: обходится, небезопасно.
- **Только Google Play без абстракции** — отклонено: локальная разработка/тесты/веб/будущие провайдеры; нужен mock/manual.
- **Безлимитные тарифы** — отклонено: риск отрицательной маржи и злоупотреблений; квоты + cost guard.
- **Хранить карты/подписки у себя** — отклонено: PCI/безопасность/сложность; Play Billing + серверная проверка.
- **Единый платный тариф** — отклонено: продукт требует FREE/PRO/FAMILY и семейного сценария.
- **`user_entitlements` как источник истины** — отклонено: рассинхронизация с подпиской; оставлен как история/производная.

## Что не входит

- Реальный Play-аккаунт, Play Console, RTDN Pub/Sub, sandbox-покупки, grace/past_due-коммуникации, чеки/54-ФЗ, оферта, налоги/регионы, веб-оплата, СБП/карты напрямую, proration, рефералы/промо.
- Автоматические алерты стоимости, воркер reconcile в multi-instance, 2FA/аудит входов (см. 1.2/1.3).
