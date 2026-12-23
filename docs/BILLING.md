# Тарифы, entitlements и платежи

- **Статус:** контракт Release 1.1; реализация — в текущей итерации; **реальные платежи не включены**.
- **Дата:** 2026-12-23. **Контракт:** [`EXTENSION_SPEC.md`](EXTENSION_SPEC.md) §2.4, §3; ADR [0011](adr/0011-subscriptions-entitlements.md); экономика — [`ECONOMICS.md`](ECONOMICS.md); API — [`API.md`](API.md) §11.
- **Коротко:** 3 тарифа (FREE/PRO/FAMILY), лимиты и цены — из конфигурации; эффективный план = максимум по рангу среди своей подписки и подписок связанных родителей; превышение — `402` с понятным контрактом; локально — рабочий mock; Google Play — адаптер с серверной проверкой и RTDN, покрытый моками; цены — `null`/placeholder; карточные данные не хранятся.

## 1. Тарифы и лимиты

Стартовые значения из `backend/content/plans.json` (seed); далее меняются через админку/БД **без изменения кода**. Числа — стартовые, не «навсегда»; цены — **не заданы**.

| Параметр | FREE | PRO | FAMILY |
|---|---|---|---|
| Название | Бесплатный | Pro | Семейный |
| `sort_order` | 0 | 1 | 2 |
| `price_monthly_cents` / `price_yearly_cents` | `null` | `null` | `null` |
| `trial_days` | 0 | 7 | 7 |
| `features.full_ai_tutor` | false | true | true |
| `features.advanced_analytics` | false | true | true |
| `features.priority_support` | false | true | true |
| `features.family_reports` | false | false | true |
| `features.all_subjects` | false | true | true |
| `ai_messages_per_day` | 15 | 300 | 600 |
| `ai_messages_per_month` | 150 | 6000 | 12000 |
| `diagnostics_per_month` | 1 | 20 | 20 |
| `catalog_attempts_per_day` | 10 | 200 | 500 |
| `max_children` | 1 | 1 | 5 |
| `history_days` | 7 | 180 | 365 |
| `max_subjects` | 1 | 10 | 10 |
| `ai_cost_per_day_usd` | 0.05 | 1.0 | 2.0 |
| Google Play product monthly / yearly | — | `examtutor_pro_monthly` / `examtutor_pro_yearly` | `examtutor_family_monthly` / `examtutor_family_yearly` |

- `is_placeholder_pricing=true` у всех планов, пока цены не утверждены. **Product IDs** — стартовые значения в `plans.json`; при создании Play-продуктов их нужно либо использовать как есть, либо синхронно изменить в БД/админке и Play Console (1.2).
- `region_prices` — заготовка: `{"RU":{"currency":"RUB","monthly_cents":null,"yearly_cents":null},"KZ":{"currency":"KZT","monthly_cents":null,"yearly_cents":null}}`; при `null` действует цена плана. Валюта — ISO-4217; суммы — целые в минимальных единицах (копейки/центы). Налоги/округление — 1.2.
- `max_subjects` — продуктовая граница (сейчас один предмет «математика»); `all_subjects` — признак тарифа, а не обещание всех предметов в 1.1.
- `full_ai_tutor` — признак полного тьютора (лимиты и режимы); конкретное ограничение FREE-тьютора должно следовать контракту и не вводить скрытых «безлимитов».

## 2. Effective plan и entitlements

**Правило:** эффективный план = максимум по рангу `free(0) < pro(1) < family(2)` среди:

1. собственной активной подписки пользователя (`trialing`, `active`, `past_due` — по контракту жизненного цикла; `canceled`/`expired` не активны);
2. активных подписок родителей, с которыми пользователь связан **active**-связью `parent_student_links` (ребёнок получает преимущества семейного плана).

- `source`: `free` — нет активных подписок; `own` — выбрана собственная; `family` — выбрана подписка родителя.
- `max_children` учитывается **только по плану самого родителя** (ребёнок не может «раздать» семейный план).
- `user_entitlements` — запись истории (plan_code, source, subscription_id, valid_from/until, overrides, is_active), создаётся/обновляется при активации/смене подписки; **источник истины — активная подписка + план**, записи можно пересчитать.
- **Восстановление доступа:** при отзыве связи/истечении подписки пересчёт немедленный (на следующем запросе); «залипших» прав быть не должно.
- `GET /billing/subscription` → `{effective_plan:{code,name}, source, subscription, entitlements:{features,limits}, usage:{metric:{used,limit,period,resets_at}}, history:[...]}`.
- `GET /billing/plans?region=RU` → `{region, currency, plans:[{code,name,description,is_current,sort_order,price_monthly_cents,price_yearly_cents,currency,trial_days,features,limits,pricing_configured,google_play_available,is_popular}]}`; `is_current` — эффективный план; цены — с учётом `region_prices`; публичный/авторизованный.
- `pricing_configured` = есть ли ненулевая цена; `google_play_available` = настроен ли провайдер/credentials и product IDs. UI при `false` показывает «цена не настроена», а не «0 ₽»/«бесплатно» для PRO/FAMILY.

## 3. Квоты и контракт `402`

**Метрики:** `ai_messages` (день/месяц), `diagnostics` (месяц), `catalog_attempts` (день). Учёт — `usage_counters(user_id, metric, period, period_start, used)`; unique-ключ; инкремент атомарный (иначе гонки/обход). Период дня/месяца — по UTC; `resets_at` — ISO 8601 UTC.

**Проверка:** перед выполнением платного/лимитируемого действия (сообщение тьютора, старт диагностики, попытка каталога) — на сервере. `402`:

```json
{
  "error": {
    "code": "quota_exceeded",
    "message": "Дневной лимит AI-сообщений исчерпан. Следующий лимит — через 4 ч 12 мин или на тарифе Pro.",
    "details": {
      "metric": "ai_messages",
      "period": "day",
      "limit": 15,
      "used": 15,
      "resets_at": "2026-12-24T00:00:00Z",
      "upgrade_required": true
    }
  }
}
```

| Код | Когда | details |
|---|---|---|
| `quota_exceeded` | превышен пользовательский лимит | `metric`, `limit`, `period`, `used`, `resets_at`, `upgrade_required:true`, `message` |
| `cost_limit_reached` | исчерпан `ai_cost_per_day_usd` / глобальный cost guard | аналогично + причина стоимости |
| `history_expired` / `upgrade_required` | запрошена история глубже `history_days` | по контракту; список может быть обрезан с `history_limited=true` |

- `402` — не 429 и не 403: это лимит тарифа, а не «слишком часто». 429 — rate limiting (запросы в минуту).
- Лимит дня/месяца и лимит стоимости — **разные** предохранители; срабатывает любой.
- **Обход:** несколько устройств/сессий, повторные запросы, семья, смена тарифа, restore — всё считается по `user_id`; семейный план даёт лимиты эффективного плана ребёнку; `max_children` — только родителю. После апгрейда лимиты применяются сразу (пересчёт effective plan).
- **UI:** показывает `used/limit`, `resets_at`, что даёт апгрейд; не блокирует офлайн-просмотр уже доступного; не предлагает «купить» при `billing_not_configured`/placeholder ценах без объяснения.
- **История:** после истечения/отзыва доступа старые данные за пределами `history_days` не отдаются (402/`history_limited`), но не удаляются немедленно без retention-политики.

## 4. Жизненный цикл подписки

```mermaid
stateDiagram-v2
    [*] --> trialing: checkout (trial_days>0, mock/Play)
    [*] --> active: checkout без trial / verify
    trialing --> active: период оплачен / продление
    active --> past_due: платёж не прошёл / grace (Play)
    past_due --> active: оплата восстановлена
    active --> canceled: cancel_at_period_end=true (до конца периода активна)
    trialing --> canceled: отмена
    active --> expired: период истёк / refund
    canceled --> expired: period_end
    active --> expired: refund / admin cancel(immediate)
    expired --> [*]
```

| Статус | Доступ к плану | Комментарий |
|---|---|---|
| `trialing` | да | `trial_end`; отмена → canceled; по окончании → expired (или active при оплате) |
| `active` | да | `current_period_start/end`; `auto_renew` |
| `past_due` | по контракту (grace) | платёж не прошёл; напоминание; иначе expired |
| `canceled` | до `current_period_end`, если не immediate | `cancel_at_period_end=true`; можно `resume` |
| `expired` | нет | `ended_at`; effective plan пересчитан |

**Поля:** `subscriptions(plan_id, status, billing_period, provider, provider_subscription_id, current_period_start/end, trial_end, cancel_at_period_end, canceled_at, ended_at, auto_renew, last_payment_status)`; `payments(amount_cents, currency, status pending|succeeded|failed|refunded, provider, provider_payment_id, period_start/end, receipt)`; `billing_events(provider, event_type, provider_event_id, payload)` — аудит и идемпотентность. Уникальность `(provider, provider_payment_id)` и `(provider, provider_event_id)` (where not null).

**Операции (все — только владелец подписки, кроме админских):**

| Endpoint | Назначение |
|---|---|
| `GET /billing/plans?region=` | планы, цены, лимиты, `is_current` |
| `GET /billing/subscription` | effective plan, entitlements, usage, history |
| `POST /billing/checkout {plan_code, period, region?}` | mock → создаёт подписку/платёж и возвращает `{provider:"mock", requires_client_confirmation:false, subscription, payment, message}`; google_play → `{provider:"google_play", requires_client_confirmation:true, product_id, plan_code, period, message}`; free → 422; уже есть активная → 409 `subscription_exists` (MVP: сначала cancel; proration нет) |
| `POST /billing/google-play/verify {product_id, purchase_token}` | серверная проверка → создание/обновление subscription+payment → статус |
| `POST /billing/subscriptions/{id}/cancel {immediate?}` | `cancel_at_period_end` или немедленная отмена; owner |
| `POST /billing/subscriptions/{id}/resume` | отмена отмены, если `cancel_at_period_end`; owner |
| `POST /billing/restore {provider?, purchases?}` | синхронизация покупок (Google Play) и возврат статуса |
| `GET /billing/payments` | история платежей (owner) |
| `POST /api/v1/billing/webhooks/google-play?token=<secret>` | RTDN; без JWT; secret constant-time; идемпотентность (фактический путь — под `/api/v1`) |
| `POST /billing/subscriptions/reconcile` | только админ (в `admin.py`) |
| `GET/PATCH /admin/plans`, `GET /admin/subscriptions`, `POST /admin/subscriptions/{id}/cancel|refund`, `POST /admin/billing/reconcile` | админ-управление |

**Продление:** `reconcile_due_subscriptions` вызывается при старте/по расписанию и из админ-эндпоинта. Mock продлевает `active`/`trialing` без `cancel_at_period_end` (создаёт платёж), истёкшие → `expired`; при `cancel_at_period_end` по окончании — `expired`/`canceled`. Для Google Play продление приходит RTDN/verify; reconcile — сверка. **Proration/upgrade/downgrade в MVP нет** — 409 и явная отмена/новая покупка.

**Возвраты:** `POST /admin/subscriptions/{id}/refund {reason?, amount_cents?}` → платежи `refunded`, подписка canceled/expired; событие в audit; для Google Play возврат инициируется в Play Console (или через API) и синхронизируется RTDN/reconcile — в 1.1 только mock/manual-логика. Возврат не удаляет учебные данные.

## 5. Провайдеры и Google Play

**Интерфейс `PaymentProvider`:** `create_checkout`, `verify_purchase`, `cancel`, `resume`, `restore`, `refund`, `parse_webhook`, `reconcile`. Выбор — env `BILLING_PROVIDER` (mock | google_play; manual — админ-операции). Секреты — только env/файл; не в БД, не в логах, не во frontend.

### 5.1. Mock (local/demo)

- Полностью рабочий локальный поток: checkout PRO/FAMILY → подписка активна, лимиты повышены; cancel/resume/restore/refund/reconcile; платежи и история.
- Генерирует `provider_payment_id`/`provider_subscription_id`, не обращается к внешним API; **денег не списывает**. Не является production-провайдером; не выдавать за реальную оплату (в UI — пометка demo/mock при необходимости).
- Продление и истечение — по `reconcile`; trial — по `trial_days`.

### 5.2. Google Play (server-side)

- **Android:** Play Billing → purchase token → `POST /billing/google-play/verify {product_id, purchase_token}`. `product_id` = `plan.google_play_product_monthly|yearly`. Активация — **только после серверной проверки**; клиент не может «включить» тариф.
- **Серверная проверка:** Google Play Developer API `androidpublisher.purchases.subscriptionsv2.get` (package name, purchase token) с service-account JWT (`google-auth`); проверяем product ID/plan, состояние (`ACTIVE`/`IN_GRACE_PERIOD`/`ON_HOLD`/`CANCELED`/`EXPIRED` и т.п.), сроки, `acknowledge`/`consume`-политика, `linkedPurchaseToken`/замену; идемпотентность по `provider_subscription_id`/`provider_payment_id`; не доверять клиентским полям.
- **RTDN:** Google Cloud Pub/Sub push → `POST /api/v1/billing/webhooks/google-play?token=<GOOGLE_PLAY_WEBHOOK_SECRET>` (публичный путь без JWT, фактический — см. `api/v1/billing.py`); secret сравнивается constant-time; без/неверный секрет → 401 (не раскрывать детали); тело — JSON от Pub/Sub (`message.data` base64); идемпотентность по `provider_event_id` (`billing_events`); дубликаты не создают платежи/подписки; неизвестные события логируются (без секретов) и не ломают обработку; событие может прийти раньше verify — обработка должна сходиться.
- **Restore:** `POST /billing/restore` с purchases или синхронизация активных покупок через Play API; `reconcile` — сверка всех due-подписок.
- **Без credentials:** `503 billing_not_configured` с понятным сообщением; не подменять mock в production-режиме; `/readyz` может показывать `billing_configured=false`.
- **Секреты (имена — сверить с `.env.example` после интеграции):** `GOOGLE_PLAY_PACKAGE_NAME`, `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`/путь к файлу (или `GOOGLE_PLAY_SERVICE_ACCOUNT_FILE`), `GOOGLE_PLAY_WEBHOOK_SECRET`, при необходимости `GOOGLE_PLAY_API_SCOPES`/`GOOGLE_PLAY_AUDIENCE`. **Не коммитить** service-account JSON и secret; `.env.example` — только пустые/placeholder значения.
- **Проверено ли:** в 1.1 — unit-тесты с моками (verify, webhook, idempotency, cancel/restore/reconcile); **реальный Play-аккаунт, sandbox/license testing, RTDN Pub/Sub и реальные списания не проверялись**. Production-готовность — 1.2.

### 5.3. Manual (админ)

- `POST /admin/subscriptions/{id}/cancel` (immediate), `refund`, `POST /admin/billing/reconcile`; выдача/коррекция — через админ-операции; всё в audit. Ручные операции не обходят entitlement-пересчёт и не скрывают возвраты.

## 6. Цены, регионы, экономика тарифов

- **Сейчас цен нет:** все `price_*_cents = null`, `is_placeholder_pricing=true`. **Запрещено выдумывать цены** в UI/документах/тестах как «реальные». В тестах допустимы фикстуры (например, 100000 ₽) с явной пометкой test-only.
- После утверждения: админ задаёт `price_monthly_cents`, `price_yearly_cents`, `currency`, `trial_days`, `region_prices`, `is_placeholder_pricing=false`; обновление — без деплоя; аудит; UI перечитывает `GET /billing/plans`.
- **Регионы:** `region` в `GET /billing/plans`/`checkout`; `region_prices[region]` переопределяет валюту/цены; fallback — цена плана. Для Google Play региональные цены задаются в Play Console по base plan; `region_prices` — для отображения/других провайдеров; рассинхрон — риск (1.2).
- **Экономика:** формулы и метрики — [`ECONOMICS.md`](ECONOMICS.md): стоимость AI, стоимость на сессию/пользователя/план, доля платящих, конверсия, retention, выручка, ARPU/ARPPU, приблизительный MRR; при малых данных — `insufficient_data`.
- **Ценовая политика:** цена должна покрывать среднюю стоимость AI + инфраструктуру + маржу; до накопления данных — не фиксировать. Trial 7 дней — продуктовый параметр, не гарантия конверсии.

## 7. Cost guard и fair use

- **Лимиты стоимости:** на пользователя — `limits.ai_cost_per_day_usd` (FREE $0.05 / PRO $1 / FAMILY $2); при исчерпании — `402 cost_limit_reached` (не 500), AI-вызов не выполняется/не списывается; счётчики — `ai_usage_logs` + `usage_counters`/агрегаты. Глобальный предохранитель `AI_DAILY_COST_LIMIT_USD` — в плане/контракте, **в коде и `.env.example` на 2026-12-23 не найден** (проверено grep): фактически действует только per-plan лимит; до production добавить/подтвердить.
- **Rate limiting** (запросы в минуту) — отдельный слой; 429 + `Retry-After`.
- **Fair use:** тарифы — для личного/семейного обучения; запрещены перепродажа доступа, автоматизированный скрейпинг, обход лимитов через мультиаккаунты, перегрузка AI, попытки инъекций/злоупотребления. Меры: лимиты, аномалии, ручной разбор, приостановка (1.2 — регламент); не отключать доступ без объяснения и возможности обращения.
- **Экономика:** контролировать стоимость на пользователя по планам; «тяжёлые» пользователи могут быть убыточны при низкой цене — цена/лимиты должны это учитывать. `ai_cost_per_day_usd` — не «цена», а предохранитель.

## 8. Безопасность и приватность

- **Карточные данные не проходят через backend:** checkout на Android идёт через Play Billing; mock — без денег; backend хранит только идентификаторы/суммы/статусы/`receipt` без карт. PCI DSS-скоуп минимален (Play/провайдер).
- **Сервер — источник истины:** клиент не может выставить `plan_code`/`status`/`limits`; все проверки/начисления — на сервере; entitlement вычисляется из БД.
- **IDOR:** операции с подпиской — только owner; админ — отдельный JWT; чужая подписка → 404; `restore` не даёт чужие покупки (проверка владения purchase token/Purchase).
- **Webhook:** secret constant-time; без секрета — отказ; идемпотентность; ограничение размера тела; не логировать payload с токенами/email; неизвестные типы — безопасно игнорировать; повторная доставка не дублирует платёж/период.
- **Секреты:** service-account JSON — только вне git, права доступа ограничены; ротация; не в логах/БД/APK/админке. `GOOGLE_PLAY_WEBHOOK_SECRET` — случайный, ≥32 байта.
- **Логи/аудит:** `billing_events`, `admin_audit_logs` (cancel/refund/reconcile/plan update); не логировать purchase token целиком (маскировать/хэшировать).
- **Квоты:** атомарный инкремент, защита от гонок; проверка effective plan на сервере; negative tests на обход.
- **Quota/consent:** ребёнок не может получить PRO/FAMILY в обход связи; родитель не может повысить лимиты чужому ребёнку; семейный план не «раздаётся» сверх `max_children`.

## 9. Ограничения и готовность к production

**Сделано/контракт 1.1:** 3 плана; конфигурируемые лимиты/цены (placeholder); effective plan own+family; entitlements; квоты + 402; mock checkout/cancel/resume/restore/refund/reconcile; Google Play adapter + webhook с моками; админ-управление; экономика.

**Не production-ready (честно):**

1. **Google Play не проверен на реальном аккаунте** — product IDs, base plans, service account, RTDN, acknowledge/grace/account hold, реальные refund/chargeback, restore после переустановки.
2. **Цены не установлены**; нет оферты, правил автопродления/возвратов, фискализации/54-ФЗ, налогов/регионов; нет тестовых покупок в Play.
3. **Нет пользовательского платёжного портала/веб-оплаты** — только Android Play Billing или mock/manual; нет СБП/карт напрямую.
4. **Proration/upgrade/downgrade/смена периода** — нет: 409 и отмена/новая покупка.
5. **Нет grace-периода/напоминаний/писем**; `past_due` — по контракту, но продуктовые коммуникации не реализованы; push/email — 1.3.
6. **Reconcile** — при старте/админ/расписание (зависит от деплоя); в multi-instance без блокировки возможны гонки — 1.2 (воркер/очередь).
7. **Аудит/возвраты** — базовые; нет бухгалтерской сверки, чеков, отчётности.
8. **Юридическая проверка** (152-ФЗ, права потребителей, автопродление, реклама) — 1.2.

## 10. Тесты и приёмка

Ожидаемые проверки (статус — [`TESTING.md`](TESTING.md) §9; не считать выполненными без лога):

- `GET /billing/plans` (3 плана, цены null/placeholder, `is_current`, регионы), `GET /billing/subscription` (free → pro → family; own vs family; usage).
- Mock: checkout PRO/FAMILY → active/trial, платёж, entitlement; FREE-квота `ai_messages`/`diagnostics`/`catalog_attempts` → 402 с details; после апгрейда лимит выше; `cost_limit_reached`.
- `cancel` (`cancel_at_period_end`; immediate), `resume`, `restore`, `refund`, `reconcile` (продление/истечение), 409 при активной подписке, 422 для free, 403/404 для чужих.
- Family: ребёнок связанного родителя получает FAMILY-преимущества; `max_children` только у родителя; отзыв связи → пересчёт; ребёнок не может повысить чужого.
- Google Play (mock): verify валидный/невалидный/просроченный/неизвестный product; повторный verify идемпотентен; webhook с валидным/неверным/отсутствующим secret; дубликат event_id; событие раньше verify; restore/reconcile; credentials отсутствуют → 503.
- Admin: список подписок/платежей, cancel/refund/reconcile, изменение плана (цена/лимит/фича) без кода; audit; студенческий JWT → 401/403.
- Экономика: формулы/нули при малых данных/`insufficient_data`; экспорт CSV; без выдуманных значений.
- Регрессия: 137 backend + 13 Android; E2E v1.
