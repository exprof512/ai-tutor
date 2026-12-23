# Админ-панель и контур администрирования

- **Статус:** контракт и реализация Release 1.1; SPA и часть проверок — на момент написания в работе; финальная проверка — [`TESTING.md`](TESTING.md) §9.
- **Дата:** 2026-12-23. **Контракт:** [`EXTENSION_SPEC.md`](EXTENSION_SPEC.md) §2.7, §3; ADR [0014](adr/0014-admin-support.md); [`SECURITY.md`](SECURITY.md) §12.
- **Коротко:** отдельная плоскость администрирования: `admin_users` + отдельный JWT, SPA на `/admin`, очереди поддержки/качества, ручная верификация, тарифы, материалы, экономика, аудит. Студенческий/родительский токен сюда не пускают.

## 1. Аутентификация и сессии

| Аспект | Решение |
|---|---|
| Пользователи | `admin_users` (отдельная таблица; не `users`): email unique, password_hash, display_name, role, is_active, last_login_at |
| Пароль | Хеш (Argon2id, как у пользователей); не логируется; не возвращается |
| JWT | Отдельный тип `admin_access`: claims `scope="admin"`, `admin_id`, `type`, `jti`, `role`, `sub`; **TTL 8 часов**; HS256 |
| Проверка | Admin-зависимость принимает только `admin_access` с `scope=admin` и активным `admin_users`; обычный access ученика/родителя → 401/403; admin-токен не принимается пользовательскими зависимостями |
| Login | `POST /admin/auth/login {email,password}` → `{access_token, token_type:"bearer", expires_in, admin:{id,email,display_name,role}}`; `GET /admin/me` |
| Хранение на клиенте | `sessionStorage` (не localStorage, не cookie); закрытие вкладки завершает сессию; никаких секретов во frontend |
| Выход | Очистка токена на клиенте; отзыва admin-сессий/denylist нет — токен живёт до 8 ч (ограничение; 1.2) |
| Защита входа | Rate limiting неудачных попыток входа (in-memory в 1.1); блокировка/капча — 1.2 |
| Seed | `backend/scripts/seed_admin.py` (или общий seed) читает `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `ADMIN_NAME`; идемпотентно; если не заданы — не создавать и предупредить; `.env.example` — placeholders, локальный `.env` — dev-креды (gitignored) |

**Нет в 1.1:** 2FA, SSO, сброс пароля админа, приглашения, IP-allowlist, аудит входов/неудачных попыток как отдельный журнал, отзыв admin-токенов. До production — 1.2.

## 2. Роли и RBAC

RBAC **реализован на сервере** (`Depends(require_roles(...))` в `api/v1/admin.py`, 2026-12-23; покрыт `test_feedback_admin.py`, включая 20+ отказов и проверку, что мутации при отказе не применяются). Отказы → `403 admin_forbidden`, пишутся в аудит как `admin.access_denied`; роль берётся из `admin_users` (не из клиентского запроса). `/admin/me` доступен любой активной роли; `/admin/auth/login` публичный.

| Роль | Обзор/экономика | Обращения/отзывы/фидбек/AI-жалобы/quality events | Ручная верификация | Тарифы/подписки/возвраты/reconcile | Материалы/правила | Аудит |
|---|---|---|---|---|---|---|
| `superadmin` | ✅ чтение/экспорт | ✅ | ✅ | ✅ | ✅ | ✅ |
| `support` | — | ✅ чтение/ответ/статусы/экспорт | — | — | — | — |
| `analyst` | ✅ чтение/экспорт | — | — | чтение подписок | — | чтение |
| `content_manager` | — | — | ✅ список + ручная проверка | — | ✅ чтение/правка/экспорт | — |

- `GET/PATCH /admin/plans`, `POST /admin/subscriptions/{id}/cancel|refund`, `POST /admin/billing/reconcile` — только `superadmin`.
- SPA скрывает недоступные разделы по роли, но безопасность обеспечивается серверными зависимостями, а не UI.
- Публичные admin-эндпоинты: только `POST /admin/auth/login`; остальные требуют admin JWT (отдельный тип/scope, TTL 8 ч).
- 2FA и разграничение доступа к отдельным полям (например, маскирование email поддержкой) не реализованы — см. SECURITY §12.

## 3. SPA `/admin`

- **Файлы:** `backend/admin_web/index.html`, `app.js`, `styles.css` (+ `favicon.svg`); отдаётся на `GET /admin` (redirect `/admin/`) и `/admin/assets/*`; статические файлы без сборки Node; никаких внешних CDN/шрифтов/скриптов (офлайн).
- **Экраны:**
  1. **Вход** — email/пароль; после логина — JWT в `sessionStorage`; ошибка без раскрытия «пользователь существует».
  2. **Обзор / Экономика** — `GET /admin/analytics/overview`, `.../economics?days=30`; карточки и простые графики (CSS/SVG/Canvas); при малых данных — `insufficient_data`, не выдуманные числа; экспорт.
  3. **Обращения** — список (фильтры status/category/q, пагинация), карточка: диалог, внутренние заметки, вложения, AI-контекст; ответ (публичный/заметка), смена статуса/приоритета, экспорт CSV.
  4. **Отзывы** — фильтры rating/status; публикация/скрытие, note; экспорт.
  5. **Идеи/Фидбек** — фильтр status; reviewed/archived, note; экспорт.
  6. **AI-жалобы** — список/деталь с контекстом; reviewed/resolved/dismissed; связь с тикетом; экспорт.
  7. **Quality Events** — event_type/severity/status; просмотр деталей; reviewed/resolved; экспорт.
  8. **Проверка ответов** — очередь `needs_review`/status/task_id; просмотр ответа, эталона, правила, конфликтов; `POST /admin/verification/results/{id}/review {is_correct,note}`; аудит.
  9. **Тарифы** — plan cards: name, description, prices, trial, features, limits, region_prices, is_active, `is_placeholder_pricing`, Google Play product IDs; `PATCH /admin/plans/{code}`; предупреждение «цены не заданы/placeholder»; без деплоя.
  10. **Материалы** — поиск заданий (q/exam_type/is_verified), карточка: полный контент + эталон + правила + навыки + usage counts; `PATCH` условия/решения/концепции/подсказок/эталона/`is_verified`/критериев (валидация, аудит); правила верификации (просмотр/`is_active`/expression/config); граф навыков — read-only; экспорт заданий.
  11. **Аудит** — `GET /admin/audit-logs?limit=&offset=`; таблица: кто/когда/действие/сущность/детали/IP; только чтение. Экспорт — при наличии.
- **Безопасность frontend:** весь пользовательский/админский текст экранируется (никакого `innerHTML` без sanitize); в `admin_web_router.py` на 2026-12-23 заданы CSP `default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; object-src 'none'` (без inline), `nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `frame-ancestors 'none'`; JWT не в URL/логах; ссылки на вложения — только через API; нет `eval`; нет секретов/ключей в JS. Проверить, что `app.js` не использует inline-обработчики (CSP их заблокирует).
- **Адаптивность:** работает на ноутбуке и планшете; таблицы — горизонтальный скролл; формы — с валидацией; пустые/ошибочные состояния.
- **Доступность:** подписи кнопок, контраст, клавиатурная навигация — базово; полный аудит доступности — 1.2.

## 4. Материалы и тарифы

**Материалы:**

- `GET /admin/materials/tasks?q=&exam_type=&is_verified=&limit=&offset=`; `GET .../{id}` — полный контент, эталон, правила, навыки, usage counts; `PATCH .../{id}` — `statement`, `solution`, `concept_explanation`, `hint_ladder`, `correct_answer`, `is_verified`, `criteria`; валидация (длины, формат, не ломать контракт); аудит; версионирование/откат — не в 1.1 (сделать резервную копию перед правкой).
- `GET /admin/materials/verification-rules`; `PATCH /admin/materials/verification-rules/{id}` (is_active/expression/config); создание правил — API/сидер (в админке — по наличию); аудит.
- `GET /admin/materials/skills` — граф навыков read-only; редактирование графа — через контент/сидер, не в админке.
- **Риск:** изменение эталона/правила влияет на проверку и может рассинхронизировать существующие `verification_results`; после правки — перепроверить пилотные задания/тесты; конфликты не скрывать.

**Тарифы:**

- `GET /admin/plans` — все планы, включая неактивные; `PATCH /admin/plans/{code}` — name, description, price_monthly_cents, price_yearly_cents, currency, trial_days, features, limits, region_prices, is_active, is_placeholder_pricing, google_play_product_monthly/yearly.
- Валидация: неотрицательные цены/лимиты, допустимые коды фич/метрик, валюта ISO-4217, product ID ≤100; нельзя удалить/переименовать код плана; `free` не должен получить цену/стать платным без явного решения (по контракту free → checkout 422).
- **Цены — placeholder** до утверждения: UI/админка явно показывают `is_placeholder_pricing`, не подставляют 0 ₽; после изменения цен — пересчёт отображения, существующие подписки не меняются молча (правило: изменение цены влияет на новые покупки; для действующих — по оферте/1.2).
- Seed vs админка: `plans.json` — стартовые значения; `scripts/seed_billing.py` **добавляет только отсутствующие планы и не перезаписывает существующие** (зафиксировано в docstring/коде на 2026-12-23) — правки админа сохраняются. Для навыков/правил/материалов правило перезаписи сверить отдельно; перед массовым seed — бэкап.

**Аудит материалов/тарифов:** каждое изменение — `admin_audit_logs` (before/after в details — без секретов); список правок — по entity.

## 5. Ручная верификация

- `GET /admin/verification/results?needs_review=&status=&task_id=&limit=&offset=`; `POST /admin/verification/results/{id}/review {is_correct, note}`.
- Что видно: задание, ответ ученика, эталон, правило/метод, уровень, confidence, warnings, dimensions (answer/explanation/criteria), AI-review, конфликт; кто/когда уже смотрел.
- Результат review: `method='manual_review'`, `level=5`, `confidence=1.0`, `status='overridden'|'confirmed'`, `reviewed_by_admin_id`, `reviewed_at`, `review_note`; audit; quality event при необходимости.
- **Нельзя** использовать review, чтобы «скрыть» конфликт/удалить историю; исходные данные и конфликт сохраняются; повторный review — с аудитом (кто изменил).
- Очередь не бесконечна по SLA: приоритет — `needs_review` + high severity; ручная проверка не масштабируется на все ответы (см. VERIFICATION §9).

## 6. Аналитика и экономика

- `GET /admin/analytics/overview`: `users`, `students`, `parents`, `active_7d`, `paid_subscribers`, `paying_share`, `open_tickets`, `avg_rating`, `ai_reports_open`, `quality_events_open`, `subscriptions_by_plan`.
- `GET /admin/analytics/economics?days=30`: AI-запросы/токены/стоимость, стоимость на сессию/пользователя/план, платящие/доля, конверсия, retention, выручка, ARPU/ARPPU, приблизительный MRR; при малых данных — `insufficient_data`.
- `GET /admin/analytics/export?dataset=economics|users|tickets|payments&format=csv`: CSV с `Content-Disposition`; защита от формул; аудит; PII-минимизация; не публичные ссылки.
- Формулы/оговорки — [`ECONOMICS.md`](ECONOMICS.md). **Никаких выдуманных цен/выручки/конверсии**; `avg_rating` — только при наличии отзывов; `paying_share` — с фиксированным знаменателем.

## 7. Аудит

`admin_audit_logs`: `admin_id` FK SET NULL, `admin_email`, `action`, `entity_type`, `entity_id`, `details` JSONB, `ip_address`, `created_at`; индексы `(admin_id, created_at)`, `(entity_type, entity_id)`.

- **Обязательно** для mutate: ответ/статус тикета/внутренняя заметка, модерация отзыва, фидбек, AI-жалоба, quality event, ручная верификация, изменение тарифа/материала/правила, cancel/refund/reconcile, seed-админ-операции, если применимо.
- Просмотр: `GET /admin/audit-logs` (admin JWT; при RBAC — superadmin/analyst read).
- Append-only по смыслу: нет API-редактирования/удаления; защита от изменения на уровне БД (роли/права), hash-chain/внешний лог — 1.2.
- `details` — без секретов/паролей/токенов/полных карт; PII — минимум; retention — FAMILY_PRIVACY §8.
- **Ограничения:** нет отдельного журнала просмотров/чтения (только изменения), нет алертов на подозрительные действия, нет экспорта аудита в 1.1 (проверить), вход/выход не аудируются детально.

## 8. Настройка и запуск

```powershell
# 1) В .env (локально, gitignored) или окружении:
#    ADMIN_EMAIL, ADMIN_PASSWORD, ADMIN_NAME — dev-креды; .env.example — только placeholders
# 2) Применить миграции и seed (создаст admin_users, планы, навыки, правила)
cd backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m scripts.seed_content
#    либо общий seed/seed_admin: .\.venv\Scripts\python.exe -m scripts.seed_admin
# 3) Запустить backend
# 4) Открыть http://127.0.0.1:8000/admin/ (локально) и войти
```

- **Compose:** `http://localhost:8000/admin/`; наружу — только через TLS reverse proxy; admin-путь не индексировать (`robots.txt`/noindex), не публиковать без TLS.
- Пароль админа — случайный ≥16 символов, не равен примеру из `.env.example`; локальные dev-креды не использовать в production; после первого входа — сменить; ротация секретов — RUNBOOK.
- Production-рекомендации: отдельный домен/путь для админки, IP-allowlist/VPN, WAF, 2FA, мониторинг входов и ошибок, отзыв токенов, резервное копирование audit/БД.

## 9. Безопасность: чек-лист

- [ ] Студенческий/родительский JWT → 401/403 на всех `/admin/*`; admin JWT не работает как пользовательский.
- [ ] `role`/`is_active` проверяются при каждом запросе (деактивация админа действует немедленно).
- [ ] RBAC по ролям: либо реализован и покрыт тестами, либо явно задокументирован как «все админы = полный доступ» (текущий долг). **Не заявлять ограничения, не подтверждённые тестом.**
- [ ] XSS: пользовательский текст (тикеты, отзывы, жалобы, материалы, ошибки) экранируется; CSP; нет внешних CDN.
- [ ] CSRF: JWT в `sessionStorage` + `Authorization` (не cookie) — CSRF-риск снижен; XSS — основной вектор, токен живёт 8 ч.
- [ ] SQL-инъекции: только параметризованные запросы/SQLAlchemy; поиск `q` экранируется/параметризуется.
- [ ] IDOR: любые действия с тикетами/подписками/результатами/планами — проверка существования/прав; ошибки не раскрывают чужие данные.
- [ ] CSV-инъекции: значения, начинающиеся с `= + - @`, экранируются; экспорт — аудит.
- [ ] Вложения: только через API, проверка прав, `nosniff`, `Content-Disposition`, вне webroot.
- [ ] Prompt injection: текст жалоб/тикетов не исполняется и не подмешивается в AI-промпты; материалы/правила — только через валидацию.
- [ ] Webhook/биллинг: secret constant-time, идемпотентность, без секретов в логах (см. BILLING §8).
- [ ] Секреты: `ADMIN_PASSWORD`, `GOOGLE_PLAY_*`, `VERIFIER_*`, JWT — только env; не в git/логах/JS/APK.
- [ ] Аудит: все mutate-действия; журнал не редактируется через API; `details` без секретов.
- [ ] Rate limiting login; 429; ошибки входа не раскрывают, существует ли email.
- [ ] 2FA/сброс пароля/отзыв сессий/мониторинг — открытые пункты 1.2.

## 10. Ограничения (честно)

1. **RBAC-детализация ролей** может отсутствовать (см. §2) — проверить и зафиксировать; 2FA нет.
2. **SPA** — минималистичная, без сборки и внешних библиотек; сложные графики/фильтры/массовые операции — ограничены; доступность — базовая.
3. **Материалы:** нет версионирования/отката, нет создания новых заданий из UI (по контракту — правка существующих; создание — контент/сидер), нет полноценного редактора формул.
4. **Аудит:** нет журнала чтения/входа, hash-chain, алертов, экспорта (если не реализован); retention не автоматизирован.
5. **Аналитика:** приблизительная (текущий план вместо исторического, малые данные); нет BI/когортных графиков; `insufficient_data` — норма.
6. **Тарифы:** нет истории изменений цен/оферты, нет применения к действующим подпискам по правилам; цены — placeholder.
7. **Вложения/экспорт:** без антивируса; CSV без фоновых выгрузок.
8. **Публичный доступ:** админка не защищена отдельным сетевым периметром по умолчанию; до 1.2 — только за TLS/VPN/allowlist.

## 11. Тесты и приёмка

- Вход/`me`; неверный пароль → 401; неактивный админ → отказ; студенческий/родительский JWT → 401/403; истёкший/поддельный admin JWT → отказ; admin JWT на `/users/me`/`/tutor` → отказ.
- Все экраны SPA: загрузка, пустые/ошибочные состояния, экранирование XSS-строк; JWT в sessionStorage; выход; нет внешних запросов/CDN.
- Обращения: фильтры/поиск/пагинация/ответ/статус/внутренняя заметка/экспорт; аудит каждого mutate; internal note не видна пользователю.
- Отзывы/фидбек/AI-жалобы/quality events: списки/фильтры/статусы/экспорт; аудит.
- Верификация: очередь/фильтры/review → manual/level 5/confidence 1.0/audit; повторный review; чужой/несуществующий id.
- Тарифы: просмотр/изменение цены/лимита/фичи/`is_placeholder_pricing`; изменения отражаются в `GET /billing/plans`/entitlements; аудит; «free нельзя купить».
- Материалы: поиск/просмотр/правка/`is_verified`/правила/навыки; валидация; аудит; после правки — проверка влияния на verification (тест).
- Экономика: overview/economics/export; `insufficient_data` при малых данных; CSV-экранирование; аудит.
- Аудит: виден superadmin; пагинация; записи по всем ключевым действиям; нет API-мутаций.
- Регрессия: 137 backend + 13 Android; E2E v1; существующие пользовательские эндпоинты не затронуты.
