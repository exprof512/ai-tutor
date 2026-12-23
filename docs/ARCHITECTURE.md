# Архитектура ExamTutor

Статус: **MVP, 2026-12-23**. Документ соответствует фактическому коду в репозитории; там, где окружение не позволило выполнить проверку, это указано явно.

## 1. Цели и ограничения

ExamTutor — Android-клиент и FastAPI-backend для подготовки к ОГЭ/ЕГЭ по математике. Ключевые архитектурные требования:

1. **Педагогическая честность.** Эталон ответа и критерии хранятся в проверенном контенте; LLM не является источником истины. До попытки ученика эталон не раскрывается ни API, ни тьютором.
2. **Единый AI-шлюз.** Бизнес-логика не знает о DeepSeek: провайдер заменяется через `AI_PROVIDER` (`deepseek` | `scripted`). Реальные вызовы DeepSeek идут только с backend; ключ не попадает в Android.
3. **RAG как контекст, а не банк ответов.** Официальные материалы ФИПИ 2027 индексируются с метаданными; ссылки формируются сервером и проходят allowlist; текст источников — недоверенные данные.
4. **Минимум ПДн.** Email, отображаемое имя и учебные данные; нет ФИО, школы, телефона, геолокации, платёжных данных. Аккаунт удаляется каскадно.
5. **Работоспособность без внешних сервисов на этапе разработки.** Помимо Docker Compose, есть локальный режим: PostgreSQL `pgserver`, embedded Qdrant, in-memory rate limiter, `AI_PROVIDER=scripted` для E2E.

Внешние ограничения этой машины: Docker Desktop отсутствует, WSL2 недоступен без административных прав; ключ DeepSeek не предоставлен. Подробно — [ENVIRONMENT.md](ENVIRONMENT.md).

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
- Ownership: все пользовательские сущности выбираются с `user_id` из JWT; чужой ресурс → 404/403. `TaskDetail` не возвращает эталон/решение/подсказки. Rate limiting (Redis/in-memory), лимит тела 1 МиБ, security headers, единый error envelope, redaction логов.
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
