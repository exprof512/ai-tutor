# Архитектура ExamTutor

Статус: **MVP + расширение 1.1, 2026-12-23**. Разделы 1–6 описывают MVP (`5eaf9bd`); раздел 7 — расширение v2 (семья, история, поддержка, биллинг, диагностика на графе навыков, верификация, админка). Документ соответствует коду в репозитории; там, где проверка ещё не завершена, это указано явно (факты — [`TESTING.md`](TESTING.md) §9, [`TASKS.md`](../TASKS.md)).

## 1. Цели и ограничения

ExamTutor — Android-клиент и FastAPI-backend для подготовки к ОГЭ/ЕГЭ по математике. Ключевые архитектурные требования:

1. **Педагогическая честность.** Эталон ответа и критерии хранятся в проверенном контенте; LLM не является источником истины. До попытки ученика эталон не раскрывается ни API, ни тьютором.
2. **Единый AI-шлюз.** Бизнес-логика не знает о DeepSeek: провайдер заменяется через `AI_PROVIDER` (`deepseek` | `scripted`). Реальные вызовы DeepSeek идут только с backend; ключ не попадает в Android.
3. **RAG как контекст, а не банк ответов.** Официальные материалы ФИПИ 2027 индексируются с метаданными; ссылки формируются сервером и проходят allowlist; текст источников — недоверенные данные.
4. **Минимум ПДн.** Email, отображаемое имя и учебные данные; нет ФИО, школы, телефона, геолокации, платёжных данных. Аккаунт удаляется каскадно.
5. **Работоспособность без внешних сервисов на этапе разработки.** Помимо Docker Compose, есть локальный режим: PostgreSQL `pgserver`, embedded Qdrant, in-memory rate limiter, `AI_PROVIDER=scripted` для E2E.

Внешние ограничения на момент MVP: Docker Desktop отсутствовал, ключ DeepSeek не был предоставлен. Обновление 2026-12-23: Docker Desktop установлен (29.10.2 / Compose 5.8.1), live DeepSeek smoke выполнен (evaluator, 2335 токенов); полный live E2E и compose-прогон v2 — финальная проверка lead. Подробно — [ENVIRONMENT.md](ENVIRONMENT.md), [TESTING.md](TESTING.md) §9.

## 2. Компоненты

```mermaid
flowchart LR
    subgraph Android["Android (Kotlin 2.0, Compose M3, Hilt)"]
        UI[Compose screens<br/>19 маршрутов] --> VM[ViewModel / StateFlow]
        VM --> REPO[Repository interfaces<br/>:domain]
        REPO --> IMPL[Repository impl + Retrofit + DataStore<br/>:data]
        UI --> CORE[:core — тема, компоненты, KaTeX WebView]
    end

    subgraph API["FastAPI backend :8000"]
        ROUTES[api/v1<br/>auth, users, catalog, diagnostics,<br/>attempts, tutor, study-plan, progress, rag]
        ROUTES --> SERVICES[services:<br/>auth, catalog, diagnostics, learning,<br/>planner, progress, tutor, ai, rag]
        SERVICES --> REPOS[repositories / SQLAlchemy 2 async]
    end

    IMPL -->|HTTPS/JSON · JWT Bearer| ROUTES
    REPOS --> PG[(PostgreSQL 16)]
    SERVICES --> REDIS[(Redis 7<br/>rate limit)]
    SERVICES --> QDRANT[(Qdrant<br/>RAG vectors)]
    SERVICES -->|HTTPS · JSON mode| DS[DeepSeek API<br/>deepseek-flash]
    SERVICES --> EMB[fastembed<br/>multilingual MiniLM ONNX]
    EMB --> QDRANT
```

### 2.1 Android

- Gradle-модули: `:app` (точка входа, DI, навигация, тема), `:core` (design system, компоненты, KaTeX WebView), `:domain` (модели, enum, интерфейсы репозиториев, правила/форматтеры), `:data` (Retrofit API, DTO, мапперы, реализации, DataStore, Keystore, токен-аутентификатор), `:feature` (экраны и ViewModel).
- MVVM: каждый экран использует `@HiltViewModel` + `StateFlow<UiState>`; UI не содержит сетевой логики. `SavedStateHandle` хранит `taskId`/`sessionId`/`sessionId` диагностики.
- Навигация — Navigation Compose, маршруты в `AppRoutes`; `MainActivity` задаёт `NavHost`, стартовый Splash и маршрутизацию по токену/профилю. Главные вкладки — Home, Plan, Catalog, Progress, Profile.
- Сеть: Retrofit + kotlinx.serialization (`ignoreUnknownKeys`, `coerceInputValues`), OkHttp; `AuthInterceptor` добавляет Bearer, `TokenAuthenticator` делает один refresh и повтор; при неудаче очищает токены и эмитит `expiredEvents`, app-shell уводит на Auth. Логирование — только `BASIC`, без заголовков/тел; Authorization редактируется.
- Токены: DataStore Preferences + AES-256-GCM через Android Keystore (`TokenCrypto`), не в логах и не в backup (`allowBackup=false`). Настройки (тема, онбординг, активная диагностика) — отдельный DataStore.
- Формулы: офлайн KaTeX-ассеты в `core/src/main/assets/katex`, `MathText` (WebView + локальный HTML/JS, экранирование, динамическая высота, тема). Внешние CDN не используются; release network security config запрещает cleartext, debug разрешает только `10.0.2.2`/localhost.
- Тема: Material 3, собственные токены (light/dark), системный/ручной выбор; хранится в DataStore; app-shell применяет `ExamTutorTheme`.

Подробнее: [ANDROID.md](ANDROID.md), [SCREENS.md](SCREENS.md), [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md).

### 2.2 Backend

Слои:

- `app/api/v1/` — HTTP-слой, зависимости (`get_db`, `get_current_user`, rate limiting), единый error envelope (`app/core/errors.py`).
- `app/services/` — бизнес-логика: auth, users, catalog, diagnostics (адаптивный выбор), learning (попытки, mastery, mistakes, daily progress, rewind), planner (план и его обновление), progress (агрегаты, readiness gating), tutor (Socratic-оркестрация), ai (провайдеры/роли/промпты/guard'ы/usage), rag (ingest/embed/store/retrieve/validate).
- `app/models/` — 22 SQLAlchemy-таблицы; `app/schemas/` — Pydantic v2 контракты; `app/repositories/` — выборки/персистентность; `app/db/` — engine/session/seed.
- `app/services/domain/` — чистые алгоритмы без ORM: проверка ответов, адаптивный подбор, mastery/readiness, планировщик. Используются сервисами и покрыты отдельными unit-тестами.

Транзакции: запись попытки/тьютора и обновление агрегатов — в одной сессии; при ошибке AI изменения не фиксируются (rollback). Идемпотентен seed контента (UUID5 по slug); RAG ingest идемпотентен по `(document_slug, chunk_index)` + content hash/пересоздание коллекции.

### 2.3 AI Service

- `providers/`: `DeepSeekProvider` (httpx, JSON mode, thinking disabled, retry/backoff/jitter, Retry-After, usage/cost), `ScriptedProvider` (только `AI_PROVIDER=scripted`, детерминированные роли для тестов/E2E), `LLMProvider` Protocol.
- `service.py` — `AIService.complete_structured`: собирает промпт → вызывает провайдера → извлекает JSON → Pydantic-валидация → 1 корректирующий повтор → usage log (prompt/completion/cache tokens, latency, cost, error code; без contents). Ключ/промпты/ответы не логируются.
- `prompts/` — версионированные системы для 5 ролей: Tutor, Evaluator, Diagnostic, Planner, Explainer; общие правила (Socratic, одна подсказка, не выдавать эталон, RAG как недоверенные данные, возраст 14–18, запрет выдуманных ссылок/фактов).
- `agents.py` — роль-обёртки; `guards.py` — answer-leak guard, sanitization, проверка URL; `integration.py` — диагностический/плановый нарратив с fallback; `tutor/` — state machine, fallback, сервис, rewind.

Подробнее: [AI.md](AI.md).

### 2.4 RAG

`app/services/rag/`: `validate.py` (схема/URL/hash/длины), `chunking.py`, `embeddings.py` (`FastEmbedEmbedder` → `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 384 dim; `HashEmbedder` только для тестов/офлайн-демо), `store.py` (Qdrant remote или local embedded; фильтры exam_type/subject_code/topic; URL allowlist в выдаче), `service.py` (topic-first + fallback к общим чанкам при необходимости; sources только из метаданных), `sanitize.py` (нормализация, экранирование, обёртка `<untrusted_source>`), `ingest.py` + `scripts/ingest_fipi.py` (CLI: валидация → эмбеддинги → Qdrant + PostgreSQL `rag_documents/rag_chunks`).

Коллекция: `exam_tutor_knowledge`, cosine, payload с обязательными metadata. В RAG-индексе только официальные документы ФИПИ 2027 (демо/спец/кодификатор ОГЭ и ЕГЭ профиль); условия заданий/ответы не индексируются. Подробнее: [RAG.md](RAG.md).

### 2.5 Адаптивная диагностика

- 10 заданий, 900 сек. Сессия стартует с первой темы/вопроса; после каждого ответа `update_ability` (Rasch-lite: `b=(difficulty-3)*0.8`, `p=sigmoid(theta-b)`, шаг 0.9·(score−p)) и `select_next_task`: сначала тема с наименьшим числом заданных вопросов (tie — topic_id), затем ближайшая к целевой сложности `clamp(round(3+theta/0.8),1,5)` (tie difficulty, exam_number, task_id).
- Вопросы не раскрывают правильность до завершения. По истечении времени сессия завершается по уже данным ответам. После завершения формируются `knowledge_map`, пробелы, нарратив (AI Diagnostic Agent с fallback), план (`planner.py`), профиль помечается `diagnostic_completed=true`.
- Результат: `readiness_percent` — ориентир по диагностике (0.75·ability + 0.25·correct ratio); не прогноз балла.

### 2.6 Попытки, mastery и план

- `record_task_attempt` (или tutor-путь) проверяет ответ детерминированно, пишет `task_attempts` (score, error type, mode, source, response_time_ms), обновляет `knowledge_map`, `user_mistakes`, дневную `learning_progress`, затем `update_plan_after_attempt`.
- Mastery: взвешенное среднее с затуханием 0.85 и приором Лапласа: `(w+1)/(total+2)`, confidence `1−exp(−n/2)`, статусы strong ≥0.75 / developing ≥0.45 / weak.
- План: слабейшие темы (min mastery) → review при наличии ошибок, gap или practice; до `max_items`; детерминированный signature; при обновлении сохраняется идентичность/прогресс; AI Planner даёт rationale (fallback — детерминированный текст).
- Rewind: при удалении хода тьютора попытка помечается `reverted_at`; mastery/mistakes/daily/plan пересчитываются; статистика исключает её. Rewind не удаляет приветствие.

### 2.7 Прогресс и честный readiness

`GET /progress` агрегирует активные попытки, mastery, темы, динамику, последние попытки и прогресс плана. `exam_readiness` доступна только если: `attempts_count >= 10`, `topics_covered >= 3`, диагностика завершена. Иначе `status=insufficient_data`, `percent=null`, `basis` сообщает, чего не хватает. При доступности: `0.45·avg_mastery + 0.35·accuracy + 0.20·diag_percent`; confidence high при attempts≥24 и topics≥5, medium при attempts≥12. **Экзаменационный балл не прогнозируется**; в ответе нет поля predicted score; UI показывает basis и disclaimer.

## 3. Безопасность (архитектурно)

- JWT HS256 access 60 мин / refresh 30 дней; refresh хранится в БД (jti, revoked_at) и ротируется; logout отзывает. Пароли — Argon2id. Секреты только в `.env`.
- Ownership: все пользовательские сущности выбираются с `user_id` из JWT; чужой ресурс → 404/403. `TaskDetail` не возвращает эталон/решение/подсказки. Rate limiting (Redis/in-memory), лимит тела 1 МиБ (v2 — 8 МиБ под вложения ≤5 МБ, `MAX_BODY_BYTES`), security headers, единый error envelope, redaction логов.
- AI: модель без инструментов и веб-доступа; RAG/пользовательский текст не могут переопределить system prompt; URL allowlist; answer-leak guard; Evaluator не может признать неверное верным; оркестратор сам управляет источниками и записью попыток.
- Подробно — [SECURITY.md](SECURITY.md); ADR — [docs/adr/](adr/).

## 4. Потоки данных (основные)

1. **Первый запуск:** Splash → проверка токена/`/users/me` → (Onboarding →) Auth → регистрация → ExamSelect → Subject → Goal → `PUT /users/me/profile` → DiagnosticIntro → `POST /diagnostics/start` → 10×`POST /diagnostics/{id}/answer` → result → plan.
2. **Занятие:** Catalog/Plan/Home → `GET /tasks/{id}` → TaskScreen → `POST /tutor/sessions` → `POST .../messages` (message/hint/explain) → при необходимости `POST .../rewind` → solved/solution_shown → `GET /progress`, `GET /study-plan`.
3. **Экзамен:** TaskScreen mode=exam → `POST /tasks/{id}/attempts` → разбор/эталон; AI-тьютор не создаётся.
4. **Аналитика:** `GET /progress?days=` → readiness gating/темы/динамика/последние попытки/план; отражение на Home/Progress/Profile.
5. **RAG ingest:** CLI/контейнер: контент → валидация → embeddings → Qdrant + PostgreSQL; онлайн-поиск — только чтение Qdrant; обновление без пересборки приложения.
6. **Удаление:** `DELETE /users/me` → каскадное удаление пользовательских таблиц, refresh, AI usage; Android очищает токены/настройки → Auth.

## 5. Масштабирование и эксплуатация

- Backend stateless (кроме БД/Redis/Qdrant): горизонтальное масштабирование за reverse proxy; JWT не требует sticky sessions. Rate limiting должен быть на Redis (in-memory только один процесс/локально).
- PostgreSQL — источник истины; Qdrant можно переиндексировать из `backend/content` + `rag_documents`; AI-вызовы ограничены семафором/лимитами и таймаутами.
- Health: `/healthz` (liveness), `/readyz` (БД/Redis/Qdrant/AI конфигурация). В Docker Compose healthchecks и volumes для Postgres/Redis/Qdrant/модели.
- Наблюдаемость: структурные JSON-логи, request id, `ai_usage_logs`. В production рекомендуется OpenTelemetry/метрики — после MVP (ROADMAP).
- Backup: pg_dump/volume snapshot; Qdrant можно переиндексировать (данные производные); Redis — эфемерный лимитер. См. DEPLOYMENT/RUNBOOK.

## 6. Осознанные компромиссы MVP

| Решение | Причина | Последствие |
|---|---|---|
| Access JWT stateless, отзыв только refresh | Простота; TTL 60 мин | Украденный access валиден до TTL; после MVP — denylist/короткий TTL |
| RAG-индекс: официальные документы, не открытый банк заданий | Дословная проверка формул/ответов из PDF ненадёжна | 30 авторских заданий + 52 проверенных RAG-чанка; открытый банк — в ROADMAP |
| Локальный E2E: hash embeddings + scripted AI | Нет ключа DeepSeek; быстрый офлайн-прогон | Hash не семантический; fastembed и DeepSeek проверены отдельно (retrieval/ mock HTTP) |
| Docker Compose не запускался | Нет Docker/WSL на машине | Конфиг проверен статически; локальный запуск через pgserver |
| Один экзамен/предмет (математика; ОГЭ и ЕГЭ профиль) | Фокус MVP | Расширение через нормализованные subjects/exams/topics без изменения схемы |
| `GET /diagnostics/active` отсутствует | Клиент хранит id в DataStore | При потере id диагностика начинается заново |

## 7. Расширение 1.1 (v2)

Контракт: [`EXTENSION_SPEC.md`](EXTENSION_SPEC.md); ADR [0010](adr/0010-family-privacy.md)–[0014](adr/0014-admin-support.md); детали — [`FAMILY_PRIVACY.md`](FAMILY_PRIVACY.md), [`BILLING.md`](BILLING.md), [`DIAGNOSTIC.md`](DIAGNOSTIC.md), [`VERIFICATION.md`](VERIFICATION.md), [`FEEDBACK_SUPPORT.md`](FEEDBACK_SUPPORT.md), [`ADMIN_PANEL.md`](ADMIN_PANEL.md). Новые таблицы — [`DATABASE.md`](DATABASE.md) §6, новые API — [`API.md`](API.md) §11.

### 7.1. Роли, доступ и границы доверия

- `users.role` — `student` или `parent`; администраторы — отдельная таблица `admin_users` с отдельным JWT `admin_access` (`scope="admin"`, `admin_id`, TTL 8 ч). Пользовательский access не принимается admin-зависимостью; admin-токен не принимается пользовательскими зависимостями.
- Семейный доступ: `parent_student_links` (`pending_student → active|rejected|revoked`) + `parental_permissions` + `family_link_events`; доступ только при `active` и разрешении; чужие/непривязанные → 404, нет разрешения → 403 `permission_denied`; `share_history` ученика имеет приоритет; отзыв действует немедленно (права считаются на каждом запросе).
- **Слой сервисов:** `services/family.py` (связи, права, отчёты), `services/history.py` (история/ошибки), `services/notifications.py`; API — `api/v1/family.py`, `history.py`, `notifications.py`. Все выборки фильтруются по владельцу/связи; admin-доступ — только через admin-плоскость.
- **Согласия** — версии и timestamps в `parent_student_links`; журнал событий; тексты/юридическая проверка — 1.2.

### 7.2. Семья, история и уведомления

Поток привязки: `POST /family/link-requests` (parent) → `pending_student` + событие `requested` → ученик `POST .../respond` → `active`/`rejected` + событие + уведомление → `GET /family/children` → `.../overview|progress|diagnostics|plan|history|mistakes|report`. `PATCH .../permissions`, `DELETE /family/links/{id}`.

- **История:** `GET /history` и `GET /history/{activity_type}/{id}` (`tutor_session|task_attempt|diagnostic`), `GET /mistakes`, `POST /mistakes/{id}/resolve`. Детали тьютора — сообщения/подсказки/попытки/время/источники/`model`/`prompt_version`/`verification`. Глубина — `history_days` эффективного плана; старые записи не отдаются (`history_limited=true`/`history_expired`).
- **Родительский отчёт:** `GET /family/children/{id}/report?days=30` — summary + readiness + weak_topics/critical_gaps + активность + план + диагностика + рекомендации; `view_progress`; `extended=true` только на FAMILY (`family_reports`). Без прогноза балла.
- **Уведомления:** `notifications` (типы `diagnostic_completed`, `tutor_solved`, `ticket_reply`, `subscription_activated`, `subscription_canceled`, `report_ready`, `family_link`), `GET /notifications`, `POST /{id}/read`, `POST /read-all`; создаются сервисами при событиях; родителю — при `receive_notifications=true`. In-app; email/push — 1.3.

### 7.3. Обратная связь, поддержка, качество

- **Каналы:** `feedback` (+`feedback/mine`, админ-статусы), `app_reviews` (модерация), `support_tickets`/`support_messages`/`support_attachments` (диалог, статусы, внутренние заметки), `ai_error_reports` (+`ai-reports/mine`), `ai_quality_events`.
- **Вложения:** `POST /support/attachments` → файл в `UPLOAD_DIR` (вне webroot), `support_attachments` (storage_key, filename, content_type, size); `GET /support/attachments/{id}` — владелец/админ; проверка magic bytes/типа/размера; лимиты в коде (PNG/JPEG/WebP/PDF, ≤5 МБ, ≤3/сообщение).
- **AI-жалоба:** `POST /ai-reports {tutor_session_id, tutor_message_id, description?}` → сервер проверяет владение и собирает минимальный контекст (сообщение, задание, источники, model/provider/prompt_version, время) → `ai_error_reports` + `support_tickets` + `ai_quality_events` + уведомление; дубликаты → 409. Текст жалобы — данные, не инструкции; в AI не передаётся.
- **Админ-обработка:** `services/admin_support.py`, `admin_csv.py`; очереди и фильтры в `api/v1/admin.py`; экспорт CSV с защитой от формул; каждое действие → audit.
- **Rate limits:** дневные лимиты в коде (feedback 10, reviews 5, tickets 10, AI-reports 5; вложения 3/сообщение) → `429` + `Retry-After`; дубликаты тикетов/жалоб → 409.

### 7.4. Биллинг, entitlements и квоты

- **Данные:** `subscription_plans` (features/limits/цены/`region_prices`/product IDs), `subscriptions`, `payments`, `user_entitlements`, `usage_counters`, `billing_events`; стартовые планы — `backend/content/plans.json` (цены `null`, `is_placeholder_pricing=true`).
- **Effective plan:** `services/billing/` — максимум по рангу среди собственной активной подписки и активных подписок родителей с active-связью; `source=free|own|family`; `max_children` — только по плану родителя; `user_entitlements` — история/производная, истина — подписка+план.
- **Квоты:** `usage_counters` по метрикам `ai_messages` (день/месяц), `diagnostics` (месяц), `catalog_attempts` (день); атомарный инкремент; `402 quota_exceeded`/`cost_limit_reached` с `details`; `history_days`; cost guard — `limits.ai_cost_per_day_usd` (per-plan); глобальный `AI_DAILY_COST_LIMIT_USD` — в плане, в коде на 2026-12-23 не подтверждён.
- **Провайдеры:** `PaymentProvider` (`services/billing/providers/`): `MockPaymentProvider` (local/demo, продление в reconcile), `GooglePlayPaymentProvider` (server-side `purchases.subscriptionsv2.get`, RTDN `POST /api/v1/billing/webhooks/google-play?token=…`, constant-time secret, идемпотентность через `billing_events`), `ManualProvider` (админ). `BILLING_PROVIDER=mock` по умолчанию локально; без credentials — `503 billing_not_configured`.
- **Жизненный цикл:** `trialing|active|past_due|canceled|expired`; `cancel_at_period_end`, `resume`, `restore`, `refund`, `reconcile` (`scripts/billing_reconcile.py`, админ, старт); mock продлевает active/trialing; без proration (409 + отмена/новая покупка).
- **Админ:** `services/admin_billing.py`; планы меняются без кода; правки в БД не затираются повторным seed (сид добавляет отсутствующие планы); цены — placeholder; аудит.

### 7.5. Граф навыков и диагностика

- **Контент/seed:** `backend/content/skill_graph.json` (на 2026-12-23: 15 OGE + 16 EGE навыков, 6 доменов, 28 зависимостей, 31 slug заданий) → `seed_skills` → `skill_nodes`, `skill_dependencies`, `task_skill_links`; `question_calibrations` — онлайн-калибровка.
- **Движок:** `services/diagnostic/`, интеграция в `services/diagnostics.py`/`api/v1/diagnostics.py`. Elo-подобная ability `θ` + Bayesian mastery (slip/guess) по навыку; выбор кандидатов: фундаментальные→зависимые, gap/uncertainty/info_gain/alignment, без повторов; после ошибки — prerequisite/другой навык; `diagnostic_question_history` хранит выбор/причину/вероятности/ability.
- **Early stop:** ≥8 ответов + средняя confidence ≥0.78 + ≥6 навыков → `confidence`; иначе 10 → `max_questions`; таймаут 900 с → `time_limit`; квота на старте (`402`).
- **Результат:** `overall_level`, `critical_gaps`, `skills[]`, `recommended_topic_order`, `recommended_sessions_per_week`, `stop_reason`, `confidence_label`, `basis`; тематические strong/weak сохраняются; **без прогноза балла**. `GET /progress` → `skills[]`.
- **Связь с обучением:** `services/learning.py`/`services/tutor/`/`api/v1/attempts.py` обновляют `skill_mastery`/`question_calibrations` (по `task_skill_links`); `knowledge_map` по темам остаётся для плана/прогресса; планировщик учитывает critical gaps.
- **Ограничения:** 31 задание/31 навык, 1–2 задания на навык, `a=1/c=0`, онлайн Elo без валидации; не полная IRT, не психометрический инструмент.

### 7.6. Verification Engine

- **Контент/правила:** `verification_rules` (`equation_roots`, `sympy_expression`, `symbolic_equivalence`, `numeric_tolerance`, `criteria_check`, `domain_check`; `expression`, `variable`, `expected`, `config`; фактически 7 пилотных правил на 2026-12-23, включая `oge-quadratic-roots`; минимум по контракту — 4–6).
- **Движок:** `services/verification/` — нормализация ответа, безопасный SymPy-парсер (без `eval`, лимиты), подстановка корней/полнота/формат/ОДЗ, проверка эталона и правил; комбинирование по уровням 1–5; конфликты → `needs_review`/manual review; `independent=false` для same-model AI; `status_label`/`dimensions`; `verification_results`.
- **Интеграция:** `AttemptResult.verification`, `TutorMessageOut.verification`, `tutor_messages.verification` JSONB, `task_attempts.verification_method/confidence`; `verification_status` в сессии; ручная проверка — `POST /admin/verification/results/{id}/review`; `services/admin_materials.py` — правила/материалы.
- **Качество:** `record_quality_event` (`answer_leak_guard`, `evaluator_conflict`, `verification_conflict`, `invalid_ai_response`, `hallucinated_source`, `manual_review`, `other`), запись не роняет основной запрос; жалобы → тикет+событие. **«100% проверено» без основания запрещено; объяснение и ответ — разные оси.**

### 7.7. Админ-плоскость

- `admin_users` + admin JWT (Argon2id, TTL 8 ч, login rate limit); `api/v1/admin.py`, `admin_web_router.py`; SPA `backend/admin_web/` на `/admin` (redirect `/admin/`, `/admin/assets/*`, без CDN, JWT в `sessionStorage`).
- Экраны/API: обзор/экономика, обращения, отзывы, фидбек, AI-жалобы, quality events, ручная верификация, тарифы, материалы/правила/навыки (read-only), аудит. `admin_audit_logs` — каждое mutate-действие; `admin_csv.py` — экспорт с CSV-экранированием.
- **Долг:** детальное разграничение по `admin_users.role` на эндпоинтах не подтверждено — до проверки считать доступ активных админов полным (см. [`ADMIN_PANEL.md`](ADMIN_PANEL.md) §2, [`SECURITY.md`](SECURITY.md) §12); 2FA/отзыв сессий — 1.2.

### 7.8. Потоки данных v2 (сводно)

1. **Привязка:** parent → link-request → student confirm → permissions → parent overview/history/report → revoke (немедленно).
2. **Диагностика:** `POST /diagnostics/start` (квота) → adaptive answer ×N (`skill_mastery`, `question_calibrations`, `diagnostic_question_history`) → early stop → result (`critical_gaps`, recommendations) → план/прогресс.
3. **Тьютор + верификация:** сообщение → tutor/evaluator → verification (reference/SymPy/rules/AI) → `verification_results` + `tutor_messages.verification` → quality event при конфликте → ответ с `status_label`/осями. Жалоба → `ai_error_reports` + тикет + событие.
4. **Подписка:** `GET /billing/plans` → checkout (mock/Play) → verify/активация → subscription+payment+entitlements → effective plan/usage → квоты/402; cancel/resume/restore/refund/reconcile → пересчёт.
5. **Поддержка:** тикет/сообщение → уведомление → ответ админа → статус `waiting_user` + уведомление → пользователь видит в «Моих обращениях».
6. **Админ-аудит:** любое mutate → `admin_audit_logs`; ручная верификация → `manual_review`/level 5/audit; экспорт → audit + CSV.

### 7.9. Эксплуатация v2

- Схема: `0002_extension_v2` — 30 новых таблиц (22 + 30 = 52 по миграциям; подтвердить на живой БД), поля в существующих таблицах; seed'ы (планы/навыки/правила/админ) идемпотентны, вызываются из `seed_all`; `seed_billing` не перезаписывает существующие планы.
- Compose: новые env (`BILLING_PROVIDER`, `ADMIN_*`, `GOOGLE_PLAY_*`, `VERIFIER_*`, `UPLOAD_DIR`; глобальный `AI_DAILY_COST_LIMIT_USD` не найден в коде), volume для uploads; `/admin`; healthchecks; `scripts/billing_reconcile.py`; live smoke DeepSeek. Docker-прогон v2 — финальная проверка lead (TESTING §9).
- Наблюдаемость: структурные логи, `ai_usage_logs`, `ai_quality_events`, `billing_events`, `admin_audit_logs`; мониторинг/алерты/CI — 1.2.

### 7.10. Осознанные компромиссы v2

| Решение | Причина | Последствие |
|---|---|---|
| Отдельные `admin_users` + admin JWT вместо `users.role='admin'` | Изоляция плоскостей | Доп. код/таблица; RBAC-детализация отложена |
| Согласие ученика обязательно, доступ родителя по разрешениям | Доверие/152-ФЗ | Доп. шаг в UX; риск принуждения остаётся |
| Effective plan = own + family | Семейная ценность | Сложные пересчёты; нужны тесты revoke/expire |
| Цены как данные, `null`/placeholder | Цены не утверждены | Нельзя продавать до 1.2; UI «цена не настроена» |
| Mock + Google Play adapter, без реального Play в 1.1 | Нет Play-аккаунта/подписи | Play-flow проверен только моками; 1.2 |
| Elo ability + Bayesian mastery вместо полной IRT | Мало данных/заданий | Ограниченная валидность; 1.3 |
| Правила верификации — подмножество; AI-ревью с ограничением уверенности | Честность/стоимость | Большинство ответов — reference/AI/manual; 1.3 |
| Админ-SPA без фреймворка/CDN | Автономность/аудит | Ручное экранирование/состояния; ограниченная доступность |
| Поддержка in-app, без SLA/email | Объём 1.1 | Пользователь может не увидеть ответ; 1.2/1.3 |
