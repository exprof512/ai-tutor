# Release 1.0 — план разработки «ЭкзамТьютор»

Ветка: `release/1.0.0` (от `main` = `96ba86e`, 2026-12-24). Документ живой: по мере выполнения
статусы обновляются. Юридические черновики и инфраструктурные заготовки — отдельные документы,
ссылки в конце.

> **Снимок выполнения на 2026-12-24 (после реализации):** P0-1–P0-5, P0-8, P0-10 (конфиги/скрипты/
> docs, без production-запуска), P0-11 и P0-9 (черновики + карта ПДн, без юридической проверки)
> выполнены; P0-6 — staging APK и unsigned release APK/AAB собраны, lint/tests пройдены, **release-
> подпись/HTTPS-URL остаются заблокированы**; P0-7 — документы созданы. P1: lint/тесты/free-mode/
> удаление диалога — сделаны; полный smoke release-сборки/часть UI/бэкап-проверка/`STORE_PUBLICATION`
> — см. чек-лист. P2 (домен, ключ, магазины, юрист, платежи) — **внешние блокеры**. Актуальные
> статусы и доказательства — `RELEASE_CHECKLIST.md`, `TESTING.md §12`, `KNOWN_LIMITATIONS.md`.

## 1. Текущее состояние (аудит на старте Release 1.0)

**Что уже работает и не переписывается**

- Backend: FastAPI + SQLAlchemy 2 async + Alembic (head `0003_attempt_reasoning`), PostgreSQL,
  Redis rate limiting, Qdrant RAG, DeepSeek. 53 таблицы (52 модели + alembic_version), 106 OpenAPI
  paths. Адаптивная диагностика (37 навыков, early stop), индивидуальный план, каталог 31 задания
  (15 ОГЭ + 16 ЕГЭ), Socratic-тьютор, история, ошибки, семья (родитель↔ученик), поддержка/отзывы/
  AI-жалобы, Verification Engine, админка/RBAC. Покрытие: 331 backend-тест (2026-12-24), E2E и аудит
  всех заданий — 0 issues (`docs/TASK_AUDIT.md`).
- Android: Kotlin + Compose + Hilt + Retrofit + Navigation; 29 unit-тестов; экраны ученика,
  родителя, диагностики, каталога, тьютора, истории, поддержки, биллинга. Тёмная/светлая тема,
  KaTeX, сохранение состояния. Debug APK и phone APK собраны 2026-12-24.
- ВМ: тестовый стенд на `185.37.228.128` (HTTP 80), Docker Compose, RAG hash (slim-образ),
  mock-биллинг, `APP_ENV=development`. **Это staging, не production**: без TLS/домена/бэкапов.

**Что не соответствует Release 1.0 (разрыв)**

1. **Бренд:** в UI остаётся `ExamTutor` (splash, onboarding, профиль, каталог, поддержка, подсказки
   тьютора, admin SPA, source labels, сообщения/уведомления, AI-промпты, RAG-подписи); в UI есть
   `MVP`, `AI`, `Original`; заголовок приложения — `ExamTutor`; позиционирование не сформулировано.
2. **Монетизация:** видны Pro/Семейный тарифы, `Подписка и тарифы`, mock-checkout, «Оформите Pro»,
   `upgrade_required`, `Оформить подписку` в 402-уведомлениях; у родителя вкладка «Подписка»;
   backend принимает mock-платежи. Продукт должен быть бесплатным; платежи не принимать.
3. **Release-сборка:** `versionCode=1`; release не подписан и не имеет отдельного signing-config;
   `API_BASE_URL` по умолчанию — `http://10.0.2.2:8000` даже для release; cleartext разрешён
   только в debug-манифесте, но release-сборка с HTTP-IP не запрещена; нет staging/prod вариантов,
   нет AAB, нет инструкции по release-ключу; `isMinifyEnabled=false`.
4. **Заглушки/демо:** mock-биллинг и `AI_PROVIDER=scripted` доступны как production-пути;
   в планах — Pro/Family с `null`-ценами и Google Play product ID; `reconcile` и админ-биллинг
   работают при старте; демо-подсказки «mock» в API/админке. Нужно отключить в release, сохранив
   dormant-архитектуру. Других TODO/FIXME в production-путях не найдено (см. §3).
5. **Данные/152-ФЗ:** нет политики, согласия, пользовательского соглашения, карты потоков ПДн,
   инструкции по удалению для пользователя; DeepSeek получает учебный контекст (email/имя туда не
   передаются — проверить и зафиксировать); нет явного указания трансграничной передачи и
   несовершеннолетних; нет порядка уведомления РКН/локализации. Нужны черновики и блокеры.
6. **Production-инфраструктура:** нет production compose (restart policy, limits, healthchecks,
   закрытые порты БД/Redis/Qdrant), nginx/TLS/ACME, backup/restore, мониторинга, `.env.production`
   и `.env.staging`, инструкций по домену; `APP_ENV=production` частично валидируется, но нет
   staging-профиля; домена нет; 443 на ВМ занят `amnezia-xray`.
7. **Функциональные пробелы Release 1.0:** нет удаления диалога тьютора (backend/UI); «новый
   диалог» создаётся только из задания; стриминга/отмены генерации нет (архитектура
   request/response — документировать, не имитировать); admin SPA не покрыт браузерным E2E;
   реальные RuStore/Google Play публикации и платежи не выполняются.
8. **Тесты:** 331 backend + 29 Android unit; нужны тесты: free-mode (биллинг отключён, лимиты
   действуют), release-конфигурации/сборки, удаление диалога/аккаунта, изоляция, миграции;
   Android lint/release-сборка; ручной smoke release-APK.

**Что уже качественно и сохраняется:** доменная логика заданий/проверки, диагностика, план,
история, семья, поддержка, Verification Engine, дизайн-система, тёмная/светлая тема, KaTeX,
навигация Compose. Переписывать с нуля не нужно.

## 2. Архитектурные решения Release 1.0

| Решение | Детали |
|---|---|
| Бренд | Пользовательское имя — **«ЭкзамТьютор»**, полное — «ЭкзамТьютор — подготовка к ОГЭ и ЕГЭ». Меняются только UI-строки, `app_name`, source labels, admin title, AI-промпты/подписи, RAG-подписи. Package `ru.examtutor.app`, applicationId, API-пути, имена таблиц/колонок, JWT issuer/audience, slug-и, repo-имя не меняются. |
| Бесплатный режим | Новый флаг `BILLING_ENABLED` (env; в production/staging по умолчанию **false**, в dev/test — true для будущих тестов). При `false`: EntitlementService всегда выдаёт free-план, активные подписки/родительские подписки игнорируются; лимиты free-release задаются backend-настройками (AI/диагностика/попытки/история/дети), features — все учебные включены; `/billing/checkout`, `/cancel`, `/resume`, `/restore`, `/payments`, Google Play webhook возвращают 404/403 `billing_disabled` (без платежей), `/billing/plans` отдаёт только бесплатный план; admin billing скрыт/отключён; reconcile не запускается. Модели/таблицы/платёжные провайдеры остаются для будущего, но не достижимы из UI. |
| AI-лимиты | Остаются реальными серверными лимитами и cost-budget: `AI_MESSAGES_PER_DAY`/`_MONTH`, `AI_COST_PER_DAY_USD`, rate limit. В free-release лимиты явно заданы в env с безопасными значениями и показываются в UI при 402 (без продажи). Сообщения 402 — без «Оформите Pro». |
| Android | Удаляются точки входа в биллинг (профиль, родительская вкладка, 402-CTA); `QuotaUpgradeNotice` → нейтральное «Лимит исчерпан, обновится …». Экраны/модели billing остаются dormant-кодом для будущей монетизации. Add `staging` build type (debug-подпись, HTTP только для внутреннего стенда), `release` — HTTPS-only, URL обязателен, signing из env/keystore. `versionCode=10000`, `versionName=1.0.0`. AAB/APK собираются без изменения ключа; без release-ключа — неподписанные release-артефакты + staging APK для внутреннего теста; создание ключа — отдельный скрипт/инструкция, не автоматически. |
| Домен/HTTPS | Приложение читает один `API_BASE_URL` (BuildConfig). Production — только `https://`; staging допускает HTTP IP. Nginx+ACME+`DOMAIN_SETUP.md`; домен не выдумывается, DNS/сертификат не создаются. |
| Production | `docker-compose.prod.yml` + nginx + сертификаты + бэкапы/восстановление + healthcheck/мониторинг + `.env.production.example`; БД/Redis/Qdrant без публикации наружу; `APP_ENV=production`; `AI_PROVIDER=scripted` запрещён в production; CORS без `*`; JWT ≥32; `docs` в prod отключаются (или ограничиваются). |
| Юридика | Черновики политики/оферты/согласия/удаления + `PRIVACY_DATA_MAP.md`; реквизиты оператора — placeholders; не заявлять соответствие 152-ФЗ; зафиксировать трансграничную передачу DeepSeek, несовершеннолетних, уведомление РКН, локализацию. |
| Документы | `RELEASE_1_0_PLAN`, `RELEASE_CHECKLIST`, `DEPLOYMENT`, `DOMAIN_SETUP`, `PRIVACY_DATA_MAP`, `STORE_PUBLICATION`, `KNOWN_LIMITATIONS`; юридические черновики; обновления README/TESTING. |

## 3. Бэклог и приоритеты

Обозначения: P0 — без этого Release 1.0 не выпускается; P1 — важно для качества/публикации;
P2 — после релиза/при наличии внешних данных.

### P0 — бренд и бесплатность
- [ ] P0-1. Ребрендинг Android UI/строк/лаунчера/сплэша/онбординга/профиля/поддержки/каталога;
  убрать `ExamTutor`, `MVP`, `Original`, `Demo/Test` из пользовательских текстов.
- [ ] P0-2. Ребрендинг backend: source labels (31 задание), `/docs` title, support author,
  verification/RAG-подписи, AI-промпты, admin SPA, уведомления; content-подписи.
- [ ] P0-3. Free-mode backend: `BILLING_ENABLED`, free-режим в entitlements, лимиты через env,
  отключение платёжных API/reconcile, нейтральные 402; тесты.
- [ ] P0-4. Android: убрать биллинг из UI (профиль, родительская вкладка, 402), нейтральные
  лимиты; сохранить dormant billing-код; обновить тексты на «ИИ»/«ЭкзамТьютор».

### P0 — release-сборка и публикация
- [ ] P0-5. Gradle: `versionCode=10000`, `versionName=1.0.0`; `debug`/`staging`/`release`;
  единый `API_BASE_URL`; release требует HTTPS URL и не допускает cleartext; signing-config из
  env/`keystore.properties` без секретов в git; release signing process + скрипт создания ключа.
- [ ] P0-6. Сборка: staging APK (debug-подпись, внутренний тест) и unsigned release APK/AAB
  (ожидают домен и release-ключ); проверить manifest/permissions/network config/secrets;
  `lintDebug`/`lintRelease`; unit-тесты.
- [ ] P0-7. `docs/STORE_PUBLICATION.md`, `docs/RELEASE_CHECKLIST.md`, `docs/KNOWN_LIMITATIONS.md`,
  `docs/RELEASE_1_0_PLAN.md`; честно указать, что публикация не выполнялась, а release-артефакты
  без ключа/домена не готовы к загрузке в магазин.
- [ ] P0-8. Удаление диалога тьютора (backend DELETE + ownership + UI подтверждение + тест).

### P0 — данные, закон, production
- [ ] P0-9. Юридические черновики + `PRIVACY_DATA_MAP.md`; placeholders реквизитов; проверить, что
  email/имя/контакты не уходят в DeepSeek; зафиксировать трансграничную передачу/несовершеннолетних/
  РКН/локализацию как блокеры юридической проверки.
- [ ] P0-10. Production infra: `docker-compose.prod.yml`, nginx/HTTPS-заготовка, `.env.production/
  .staging.example`, backup/restore, healthcheck/monitoring, `docs/DOMAIN_SETUP.md`,
  `docs/PRODUCTION_OPS.md`; валидация конфигов; НЕ деплоить production без домена/решения.
- [ ] P0-11. Обновить `docs/DEPLOYMENT.md` (актуальные dev/staging/prod), `README.md`, `TESTING.md`;
  зафиксировать, что ВМ остаётся HTTP staging и не является production.

### P1 — качество
- [ ] P1-1. Аудит и удаление видимых заглушек/tренировочных данных; admin SPA: скрыть биллинг/
  пометить dormant; удалить/скрыть «mock» из пользовательских путей; `AI_PROVIDER=scripted`
  запретить в production.
- [ ] P1-2. Ошибки/пустые состояния/повторы/таймауты ИИ, дубли отправки, длинные ответы —
  проверить на release-APK; исправить найденное.
- [ ] P1-3. Android: lint, тесты release-варианта, smoke-сценарий (регистрация→…→удаление
  аккаунта/диалога); проверить тёмную/светлую тему, поворот/фон/назад, клавиатуру.
- [ ] P1-4. Backend: тесты free-mode/изоляции/удаления/миграций; ruff/компиляция; проверить
  production-валидаторы настроек; бэкап/восстановление на локальной копии (не на живой ВМ).
- [ ] P1-5. `docs/STORE_PUBLICATION.md`: RuStore/Google Play чек-листы, Data safety, возрастная
  категория, ИИ-политики, удаление аккаунта, privacy URL (placeholder домена), submission steps;
  никакой отправки в магазины.

### P2 — после релиза/внешние зависимости
- [ ] P2-1. Домен, DNS, TLS, production-деплой на ВМ; release keystore; аккаунты RuStore/Google Play;
  юридические реквизиты и проверка 152-ФЗ; уведомление РКН; оферта/цены; платежи (RuStore/Google
  Play) — только после отдельного решения; 2FA админки; пентест; CI; стриминг/отмена генерации;
  новые диалоги из истории; офлайн-режим; другие предметы.

## 4. Внешние зависимости и блокеры

| Зависимость | Что нужно | Кто/когда | Что можно делать без неё |
|---|---|---|---|
| Домен | Купить домен, A/AAAA DNS, доступ к регистратору; 443 на ВМ занят xray | Владелец | staging по IP, конфиги/шаблоны, `DOMAIN_SETUP.md` |
| Release-ключ подписи | Создать/предоставить keystore, пароли в безопасном хранилище; ключ не менять без согласования | Владелец | staging APK (debug-подпись), unsigned release AAB/APK, скрипт создания ключа |
| Юр. реквизиты | Наименование/ИНН/ОГРН/адрес/email/домен оператора; решение по 152-ФЗ, РКН, несовершеннолетним, DeepSeek | Владелец + юрист | Черновики с placeholders, карта ПДн |
| RuStore/Google Play | Аккаунты разработчика, privacy URL, подписанный AAB/APK, Data safety | Владелец | `STORE_PUBLICATION.md`, чек-листы, черновики |
| DeepSeek | Действующий ключ и бюджет; тарифы | Владелец/ВМ | Реальный ключ уже используется на стенде; free-лимиты/бюджет в env |
| SSL/сертификат | Доступ к 80/443, DNS, ACME | После домена | Nginx-шаблон, инструкция |
| Публикация | Личное разрешение владельца | Владелец | Ничего не публиковать/не отправлять на модерацию |

## 5. Критерии готовности этапов

**Этап A (бренд + free mode + UI):** все пользовательские тексты Android/backend/admin без
`ExamTutor`, `MVP`, `Demo/Test/Original`; приложение называется «ЭкзамТьютор»; billing UI/маршруты
недостижимы, платежи не принимаются; free-лимиты работают и понятны; backend-тесты и Android
unit/сборка зелёные; ручной smoke на staging.

**Этап B (release build):** есть staging APK для внутреннего тестирования и release APK/AAB;
release не содержит debug-cleartext, не использует `10.0.2.2` по умолчанию, требует HTTPS URL;
`versionCode=10000`/`versionName=1.0.0`; package/ключ не изменены; секретов/тестовых ключей в
APK/AAB нет (проверка `apksigner`/`aapt`/`strings` по возможности); lint/release build зелёные;
подписанный store-артефакт явно помечен как заблокированный до получения ключа/домена.

**Этап C (production/legal docs):** конфиги валидируются `docker compose config`; БД/Redis/Qdrant
не опубликованы наружу; backup/restore скрипты проходят `bash -n` и (где безопасно) проверены на
локальной копии; nginx-шаблон и DNS/SSL-инструкция готовы; юридические черновики и карта ПДн
содержат фактические потоки и placeholders; нет заявлений о соответствии 152-ФЗ.

**Этап D (финальная приёмка):** тесты (backend + Android unit + lint + release build), аудит на
ВМ/staging, чек-лист, `KNOWN_LIMITATIONS.md`; коммиты в `release/1.0.0`; push ветки; main не
меняется; ничего не публикуется и не покупается.

## 6. Связанные документы

- [`docs/RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) — чек-лист приёмки.
- [`docs/RELEASE_1_0_AUDIT.md`](RELEASE_1_0_AUDIT.md) — журнал аудита и фактических проверок (если создан).
- [`docs/KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md) — честные ограничения.
- [`docs/STORE_PUBLICATION.md`](STORE_PUBLICATION.md) — RuStore/Google Play.
- [`docs/DEPLOYMENT.md`](DEPLOYMENT.md), [`docs/DOMAIN_SETUP.md`](DOMAIN_SETUP.md),
  [`docs/PRODUCTION_OPS.md`](PRODUCTION_OPS.md) — развёртывание.
- [`docs/PRIVACY_DATA_MAP.md`](PRIVACY_DATA_MAP.md), [`docs/PRIVACY_POLICY_DRAFT.md`](PRIVACY_POLICY_DRAFT.md),
  [`docs/TERMS_OF_USE_DRAFT.md`](TERMS_OF_USE_DRAFT.md), [`docs/PERSONAL_DATA_CONSENT_DRAFT.md`](PERSONAL_DATA_CONSENT_DRAFT.md),
  [`docs/ACCOUNT_DELETION.md`](ACCOUNT_DELETION.md), [`docs/SUPPORT_CONTACTS.md`](SUPPORT_CONTACTS.md).
- [`docs/TASK_AUDIT.md`](TASK_AUDIT.md) — аудит заданий (предыдущая итерация).
