# ExamTutor — план и статус

Последнее обновление: **2026-12-23**: MVP принят (`5eaf9bd`), расширение v2 (Release 1.1) — **реализовано и принято** (`75ed156`; см. «Финальная сверка v2» в конце). Статусы: `[x]` готово и проверено (есть артефакт/тест/лог), `[~]` в работе/частично/финальная проверка не завершена, `[ ]` не начато, `[!]` заблокировано внешним условием.

> **Где доказательства:** фактические тесты, логи, скриншоты и ограничения — в [`docs/TESTING.md`](docs/TESTING.md) (MVP — §1–8, расширение — §9). План релизов — [`docs/RELEASE_PLAN.md`](docs/RELEASE_PLAN.md). Контракт — [`docs/EXTENSION_SPEC.md`](docs/EXTENSION_SPEC.md), продуктовые принципы — [`docs/MASTER_PROMPT_V2.md`](docs/MASTER_PROMPT_V2.md). Раздел «Расширение (v2)» ниже — единственный список задач/владельцев для 1.1–1.3.

## Аудит окружения (факты)

| Компонент | Статус | Примечание |
|---|---|---|
| ОС | Windows 10.0.26300, x64, 16 логических ядер | `D:` ~150 ГБ, `C:` ~69 ГБ свободно |
| Git | 2.55.0 | проект `D:\Github\exam-tutor`; существующий `D:\Github\android-app` (FoodAI) не изменялся |
| Python | 3.12.14 (bundled DSH runtime) | venv `backend/.venv`, все зависимости установлены (fastapi, sqlalchemy, pgserver, qdrant-client, fastembed, pytest…) |
| JDK | Temurin 17.0.20.1 | AGP 8.7.3/Kotlin 2.0.21 |
| Android SDK | `C:\Android`: platform 35, build-tools 34/35; `D:\Android\sdk`: emulator 37.2.12, system image android-35 google_apis x86_64 | AVD `examTutor` (+ копия `examTutorLead`), данные в `data/android`, эмулятор работает (WHPX) |
| Gradle | 8.11.1 + кэш | восстановлен в `data/gradle-home`; сборка с `--no-watch-fs` |
| Docker / Docker Desktop | **установлен** (обновлено 2026-12-23) | Docker Desktop 29.10.2, Compose 5.8.1; на момент baseline отсутствовал. `docker compose --env-file .env.docker up -d --build` проверен: 4 контейнера healthy, `/readyz` DB/Redis/Qdrant/AI=true, миграции/seed/RAG 52 points, E2E ALL PASS; см. TESTING §9 |
| Системный curl | не работает (`SEC_E_NO_CREDENTIALS`) | скачивания через Python urllib/pip/httpx |
| DeepSeek API key | **предоставлен, live smoke выполнен** (обновлено 2026-12-23) | smoke: `deepseek-flash`, evaluator, 2335 токенов, ≈$0.0007743, 1.239 с (`data/logs/deepseek-live-smoke.log`); на момент baseline ключа не было. Полный live E2E v2 — TESTING §9 |
| Права | не администратор | ACL `D:\Github` исправлена с одобрения (backup/rollback: `D:\acl-recovery-examtutor`); системные установки не выполнялись |

## Этап 0. Окружение и каркас

- [x] Аудит ОС/ресурсов/ПО; фиксация ограничений (Docker, DeepSeek key)
- [x] Исправлена ACL-проблема доступа к `D:\Github` (одобренный запуск, backup в `D:\acl-recovery-examtutor`)
- [x] Создан проект, git init, `.gitignore`; структура backend/android/docs/scripts
- [x] AVD `examTutor` и `examTutorLead`; headless-эмулятор с `-gpu swiftshader`; рабочий adb
- [x] Python venv backend + зависимости; PostgreSQL через pgserver-бинарник; Qdrant embedded; in-memory rate limiting
- [x] `.env.example` (безопасные placeholder’ы), локальный `.env` (gitignored; scripted AI, hash embeddings, пустой DeepSeek key), `.env.test`
- [x] Восстановлен кэш Gradle в workspace; локальный debug-keystore; debug-only network security config
- [x] fastembed разблокирован на Windows (`HF_HUB_DISABLE_SYMLINKS=1`); модель multilingual MiniLM скачана и проверена

## Этап 1. Документация и контракты

- [x] `docs/API.md` — контракт v1 (+ уточнения по ошибкам/practice/rewind)
- [x] `docs/CONTENT.md`, `docs/CONTENT_PROVENANCE.md`
- [x] `docs/PRODUCT.md`, `docs/USER_FLOWS.md`, `docs/DESIGN_SYSTEM.md`, `docs/SCREENS.md`, `docs/ROADMAP.md`
- [x] `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/AI.md`, `docs/RAG.md`, `docs/ANDROID.md`
- [x] `docs/SECURITY.md`, `docs/ENVIRONMENT.md`, `docs/DEPLOYMENT.md`, `docs/RUNBOOK.md`, `docs/TESTING.md`
- [x] `docs/adr/0001…0009`, `docs/openapi.json` (экспорт из FastAPI; 72 КБ)
- [x] `README.md` (обзор, скриншоты, запуск, ограничения)

## Этап 2. Backend MVP

- [x] FastAPI app, settings, logging/redaction, error envelope, request-size limit, security headers, rate limiting
- [x] SQLAlchemy 2: 22 таблицы (users, profiles, refresh_tokens, subjects, exams, topics, tasks, task_answers, task_sources, task_attempts, diagnostics, knowledge_map, plans, tutor, progress, mistakes, rag_documents/chunks, ai_usage_logs)
- [x] Alembic `0001_initial`; применена на PostgreSQL 16 (pgserver) — 22 таблицы
- [x] Argon2id, JWT access/refresh с ротацией/отзывом, logout; ownership; удаление аккаунта каскадом (поведение проверено E2E)
- [x] Каталог/фильтры; детерминированный answer checker; попытки; mastery/mistakes/progress; план и его обновление; rewind-пересчёт
- [x] Адаптивная диагностика (10 вопросов/900 c, Rasch-lite, покрытие тем); результат; strengths fallback при короткой диагностике
- [x] Progress/readiness gating (≥10 attempts, ≥3 topics, диагностика), basis, confidence; **без прогноза балла**
- [x] Seed контента (idempotent): 15 тем, 30 заданий, 30 эталонов/источников, 6 RAG-доков, 52 чанка
- [x] **pytest: 137 passed** (domain 53, AI/guards/service, RAG 37, tutor state); **HTTP E2E: ALL PASS**
- [~] Отдельные pytest-тесты для всех HTTP-роутов/auth/ownership не написаны; покрыты доменные/AI/RAG-тесты + HTTP E2E (см. TESTING §7)

## Этап 3. AI и RAG

- [x] `DeepSeekProvider` по актуальной документации (deepseek-flash, JSON mode, thinking disabled, retries/Retry-After, usage/cost); mock-тесты
- [x] 5 ролей: Tutor, Evaluator, Diagnostic, Planner, Explainer; версионированные промпты; Pydantic-схемы; guard’ы
- [x] Оркестратор тьютора: modes, hint ladder, explain, limits, thresholds (3 ошибки), source allowlist, rewind, ownership, persistence
- [x] Answer-leak guard, детерминированный чекер авторитетен, prompt-injection защита, логи без содержимого/ключей
- [x] RAG: 6 официальных документов ФИПИ 2027, 52 очищенных чанка, provenance/SHA-256/URLs
- [x] fastembed multilingual MiniLM (384) реально проверен; Qdrant local/remote; фильтры topic/exam; fallback; URL allowlist на store+service
- [x] `scripts/ingest_fipi.py`, `/rag/search`, RAG в тьюторе; **реальный ingest/поиск на hash-коллекции** и **отдельный fastembed retrieval** проверены
- [x] Live DeepSeek smoke выполнен 2026-12-23 (после baseline `5eaf9bd`): `AI_PROVIDER=deepseek`, модель `deepseek-flash`, роль evaluator, 2253 prompt + 82 completion = 2335 токенов, ≈$0.0007743, 1.239 с; лог `data/logs/deepseek-live-smoke.log`. Полный live E2E диалога тьютора с верификацией — в TESTING §9
- [~] RAG-индекс в локальном E2E — hash (не семантический); production default fastembed; полный fastembed-ingest в локальном E2E не выполнялся

## Этап 4. Android

- [x] Модули `:app`, `:core`, `:domain`, `:data`, `:feature`; Kotlin/Compose/M3/Hilt/Retrofit/DataStore/Navigation
- [x] Splash, Onboarding, Auth (вход/регистрация), выбор ОГЭ/ЕГЭ, предмет, цель/дата/время
- [x] Home, диагностика (intro/session/result), план, каталог, задание, AI-тьютор (условие/формулы/история/ввод/hint/explain/прогресс/rewind/источники/статусы), прогресс, профиль (тема, имя, цель, выход, удаление)
- [x] KaTeX офлайн в WebView; формулы корректно отрендерены на скриншотах; светлая/тёмная темы
- [x] Безопасность: токены DataStore+AES-GCM Keystore, refresh single-flight, backup off, debug cleartext только localhost/10.0.2.2, release HTTPS-only, логи без секретов, нет ключа DeepSeek
- [x] **Debug APK собран** (`BUILD SUCCESSFUL`), установлен на `emulator-5556`, приложение запускается, сессия сохраняется после перезапуска
- [x] **UI-сценарий пройден**: onboarding → регистрация → ОГЭ → математика → цель → диагностика 10/10 → результат → план → каталог → задание №6 → тьютор (wrong → hint → explain → rewind → solved) → прогресс → профиль → тёмная тема → home
- [x] 14+ скриншотов в `docs/assets/`; APK в `dist/Examtutor-debug.apk` (20 028 009 байт)
- [x] **Android domain unit-тесты: 13 passed** (`:domain:test`); скриншоты/лог
- [~] Не проверено на эмуляторе: режим «Экзамен» в TaskScreen (API-путь проверен), logout/удаление аккаунта через UI (API-путь проверен), редактирование имени/цели, process death, TalkBack/большие шрифты, release-сборка
- [~] Независимый android-qa субагент не завершился (квота провайдера); UI-приёмку выполнял Tech Lead вручную через adb

## Этап 5. Инфраструктура и стабилизация

- [x] `docker-compose.yml` (backend, postgres 16, redis 7, qdrant, healthchecks, volumes, localhost-only datastores), `backend/Dockerfile` (non-root, entrypoint: migrate+seed+uvicorn), `.dockerignore`, `.env.example`
- [x] `scripts/start_backend_local.py`, `run_emulator.ps1`, `create_avd.ps1`, `wait_emulator.py`, `build_android.ps1`, `validate_infra.py`, `smoke_e2e.py`, `smoke_ai.py`, `ingest_fipi.py`
- [x] `validate_infra.py`: **109 checks, 0 errors, 3 warnings** (placeholder passwords, Docker not tested)
- [x] На момент baseline Docker отсутствовал. 2026-12-23 Docker Desktop установлен (29.10.2 / Compose 5.8.1), compose v2 поднят и проверен (4 healthy, миграции/seed/RAG, E2E); см. TESTING §9.3
- [x] Локальный E2E: PostgreSQL 16 (pgserver) + миграция + seed + FastAPI + Qdrant embedded + in-memory rate limit; **ALL PASS**
- [x] RAG/HTTP/ownership/refresh/delete/readiness проверены; секреты не в git; `.env` ignored; debug keystore — не секрет
- [~] Независимый security-аудит не завершён (квота провайдера); ручные проверки + тесты guard’ов/allowlist/ownership; rate-limit 429, 413, SQLi, fuzz — не прогонялись отдельно (см. TESTING §7)
- [x] Git-коммит(ы) финального состояния; TASKS/README/TESTING обновлены

## Расширение (v2) — Release 1.1–1.3

**Статус на 2026-12-23 (момент написания):** контракт, план, ADR и docs-набор готовы (`[x]`); код, тесты, Android-экраны, Docker-прогон и live E2E расширения реализуются/проверяются параллельно (`[~]`); реальные платежи Google Play, юридическая экспертиза, production-эксплуатация — 1.2 (`[ ]`). **`[~]` не означает «готово»** — финальные счётчики и доказательства появятся в TESTING §9; до этого не заявлять «протестировано».

**Рамки:** [`docs/EXTENSION_SPEC.md`](docs/EXTENSION_SPEC.md) (контракт API/БД/лимитов), [`docs/MASTER_PROMPT_V2.md`](docs/MASTER_PROMPT_V2.md) (продукт/приёмка), [`docs/RELEASE_PLAN.md`](docs/RELEASE_PLAN.md) (нарезка 1.0–1.3).

**Владельцы (роли):** PM, Architect, Android, Backend, AI, Data, DevOps, QA, Security; интеграция, git и финальная приёмка — Tech Lead (`lead`); документация — docs-ext (под Architect/PM).

**Критерий `[x]`:** код + проверка (тест/лог/скриншот) + запись в TESTING/доказательство; иначе — `[~]`/`[ ]`. Секреты, ПДн и выдуманные счётчики в отчётность не попадают.

### Product Manager (`PM`)

- [x] **PM-01.** Продуктовая рамка расширения: доверие, три роли, семейная приватность, честные лимиты/цены, запрет прогноза балла и «100% проверено» — `docs/MASTER_PROMPT_V2.md`. — owner: PM
- [x] **PM-02.** Объём и критерии приёмки 1.1–1.3, нарезка релизов, зависимости — `docs/RELEASE_PLAN.md`, `EXTENSION_SPEC.md` §5. — owner: PM
- [~] **PM-03.** Приоритизация и финальная приёмка пользовательских сценариев (семья/история/поддержка/подписка/верификация) после E2E и Android; статусы — по факту TESTING §9. — owner: PM
- [~] **PM-04.** Продуктовые тексты: лимиты и `402`, статусы верификации, родительский кабинет, «цена не настроена», дисклеймеры; вычитка после Android. — owner: PM
- [ ] **PM-05.** Утвердить цены и упаковку FREE/PRO/FAMILY (сейчас `null`/placeholder); без этого реальные списания не включать. — owner: PM
- [ ] **PM-06.** Юридическая/возрастная экспертиза: 152-ФЗ, согласия родителя/ученика, политика ПДн, оферта, автопродление, возвраты, Data safety; с внешним юристом. — owner: PM + Security (1.2)
- [ ] **PM-07.** Метрики продукта/эксперименты, политика SLA поддержки и коммуникаций (после данных/персонала). — owner: PM (1.3)
- [x] **PM-08.** Честность отчётности: ограничения и непроверенные пункты не замаскированы в README/TESTING/TASKS; «не подтверждено» перечислено явно. — owner: PM

### System Architect (`Architect`)

- [x] **ARCH-01.** Контракт расширения: сущности, API, права, квоты, порядок владения — `EXTENSION_SPEC.md`; изменения существующих API обратно совместимы. — owner: Architect
- [x] **ARCH-02.** ADR 0010–0014 (family/privacy, billing/entitlements, diagnostics, verification, admin/support). — owner: Architect
- [~] **ARCH-03.** Интеграция модулей: `router`, `deps`, verification hooks в attempts/tutor, миграция/seed, mount `/admin`, `/readyz`. — owner: Architect + lead
- [~] **ARCH-04.** Актуализировать `ARCHITECTURE/DATABASE/API` под фактический код v2 (таблицы, потоки, ошибки, роуты). — owner: Architect + docs-ext
- [x] **ARCH-05.** Описать потоки: family access, history, billing/entitlements, diagnostics, verification, admin/quality; границы доверия. — owner: Architect
- [~] **ARCH-06.** Пересмотр модели угроз и границ доверия по итогам проверок/пентеста и юридической оценки. — owner: Architect + Security (1.2)
- [ ] **ARCH-07.** План масштабирования: очередь reconcile, admin perimeter, multi-instance, наблюдаемость, SLO. — owner: Architect + DevOps (1.2)
- [x] **ARCH-08.** Docs-набор v2: MASTER_PROMPT_V2, RELEASE_PLAN, FAMILY_PRIVACY, BILLING, ECONOMICS, DIAGNOSTIC, VERIFICATION, FEEDBACK_SUPPORT, ADMIN_PANEL, ADR 0010–0014. — owner: Architect + docs-ext
- [~] **ARCH-09.** Обновление README, ARCHITECTURE, DATABASE, API, SECURITY, DEPLOYMENT, ENVIRONMENT, RUNBOOK, TESTING, TASKS; проверка ссылок; сверка env/маршрутов/таблиц. — owner: Architect + docs-ext
- [~] **ARCH-10.** Финальная сверка документации с кодом после завершения агентов (env-имена, таблицы, маршруты, счётчики тестов, скриншоты, ограничения). — owner: Architect + lead

### Android Developer (`Android`)

- [~] **AND-01.** Регистрация `student`/`parent`; role в моделях/DTO/регистрации; выбор роли; родитель не проходит профиль ученика. — owner: Android
- [~] **AND-02.** Родительский кабинет: запрос привязки, входящие запросы/подтверждение/отклонение, отзыв, разрешения; дети; обзор/прогресс/диагностика/план/история/ошибки/отчёт; `share_history`. — owner: Android
- [~] **AND-03.** История ученика: список/фильтры (предмет/дата/тема/результат/тип/поиск), детали tutor-сессии (сообщения/подсказки/попытки/источники/model/prompt/verification), попытки/диагностика; журнал ошибок. — owner: Android
- [~] **AND-04.** Обратная связь, отзывы, поддержка: тикеты/диалог/вложения; AI-жалоба из сообщения с предпросмотром контекста; «Мои обращения»; уведомления. — owner: Android
- [~] **AND-05.** Подписка: планы/лимиты/usage, mock checkout, Google Play Billing adapter (verify/restore), cancel/resume, история платежей; обработка `402`/`billing_not_configured`. — owner: Android
- [~] **AND-06.** Verification-бейдж и статусы/оси; предупреждения, ручная проверка, «не 100%». — owner: Android
- [~] **AND-07.** Уведомления (`GET /notifications`, read/read-all); навигация/профиль; тёмная тема новых экранов; ошибки/пустые состояния. — owner: Android
- [~] **AND-08.** Сборка debug APK, установка на эмулятор, сценарии расширения; новые скриншоты в `docs/assets/` (если сняты — добавить в README). — owner: Android + QA
- [~] **AND-09.** Unit-тесты новых правил/моделей; регрессия 13 domain-тестов; фактические счётчики — TESTING §9. — owner: Android
- [ ] **AND-10.** Release-подпись, Play-сборка, Data safety, публикация — 1.2. — owner: Android + DevOps

### Backend Developer (`Backend`)

- [~] **BE-01.** Schema/migration: 30 новых таблиц (миграция `0002_extension_v2`; 22 + 30 = 52 по миграциям), поля `tutor_sessions/messages`, `task_attempts`, `diagnostic_sessions`; индексы, каскады, partial unique. — owner: Backend (schema)
- [~] **BE-02.** Family: `link-requests`, `respond`, `links`, permissions, revoke, children/overview/progress/diagnostics/plan/history/mistakes/report, family events; 404/403; немедленный отзыв. — owner: Backend
- [~] **BE-03.** History/mistakes: список с фильтрами, детали tutor/attempt/diagnostic, `history_days`/`history_limited`; журнал ошибок и resolve. — owner: Backend
- [~] **BE-04.** Feedback/reviews/tickets/messages/attachments/AI-reports; статусы/внутренние заметки; лимиты 10/5/10/5, дубликаты, вложения PNG/JPEG/WebP/PDF ≤5 МБ ×3. — owner: Backend
- [~] **BE-05.** Billing: plans/subscription/entitlements/usage, quotas и `402`, mock checkout/cancel/resume/restore/refund/reconcile, payments, webhook; effective plan own+family. — owner: Backend
- [~] **BE-06.** Admin API: auth/me, tickets/reviews/feedback/AI-reports/quality-events, verification results/review, analytics overview/economics/export, plans, subscriptions cancel/refund/reconcile, materials/rules/skills, audit. — owner: Backend
- [~] **BE-07.** Admin SPA `backend/admin_web/` + `/admin` (redirect, assets, login → sessionStorage, экраны, экранирование, без CDN). — owner: Backend
- [~] **BE-08.** Verification в attempts/tutor: `AttemptResult.verification`, `TutorMessageOut.verification`, `verification_results`, `task_attempts.verification_method/confidence`; quality events; 3 оси. — owner: Backend + lead
- [~] **BE-09.** Diagnostics: граф-движок, early stop, `result` поля (`overall_level`, `critical_gaps`, `skills`, `recommended_topic_order`, …), `DiagnosticQuestionOut.skill`, progress `skills`, квота. — owner: Backend + lead
- [~] **BE-10.** Seeds: `seed_billing`/`seed_skills`/`seed_admin`/verification rules/`seed_content`/`seed_all`; идемпотентность; админ из env. — owner: Backend + Data
- [~] **BE-11.** Pytest новых модулей + регрессия 137; фактические счётчики и покрытие — TESTING §9. — owner: Backend + QA
- [~] **BE-12.** Lead-интеграция: `core/config.py`, `main.py`, `router.py`, `deps.py`, миграция/seed, `docs/openapi.json`, E2E v2. — owner: Backend (lead)
- [~] **BE-13.** Совместимость v1: существующие поля/эндпоинты не сломаны; изменения аддитивны; ошибки в едином конверте. — owner: Backend

### AI Engineer (`AI`)

- [~] **AI-01.** Верификатор: `VERIFIER_PROVIDER`/`VERIFIER_MODEL`; same-model → `independent=false`, `confidence≤0.55`, `ai_review`, quality event; нет верификатора → не вызывать. — owner: AI
- [~] **AI-02.** Guard'ы/события: `answer_leak_guard`, `invalid_ai_response`, `hallucinated_source`, `evaluator_conflict`; helper не роняет основной запрос. — owner: AI
- [~] **AI-03.** Промпты/версии: tutor/evaluator/verifier/explanation; запрет утечки эталона; запрет «100% проверено»; валидация JSON. — owner: AI
- [~] **AI-04.** Интеграция verification в ответы тьютора/оценку: `explanation_quality` честный; fallback при недоступности AI/верификатора; `model/prompt_version`. — owner: AI
- [~] **AI-05.** Диагностический нарратив/рекомендации с учётом critical gaps и навыков; детерминированный fallback без AI. — owner: AI
- [~] **AI-06.** AI-report: минимальный контекст (без лишних ПДн); текст жалобы — данные, не инструкция; не подмешивать в промпты. — owner: AI + Backend
- [~] **AI-07.** Usage/cost: токены/стоимость/лимиты, cost guard, согласование с billing (`ai_usage_logs`, `cost_limit_reached`). — owner: AI
- [x] **AI-08.** Live DeepSeek smoke: `deepseek-flash`, evaluator, 2335 токенов, ≈$0.0007743, 1.239 с (`data/logs/deepseek-live-smoke.log`); **не** полный live-диалог. — owner: AI + lead
- [x] **AI-09.** Live-диалог тьютора (welcome→wrong→hint→explain→correct) на live DeepSeek, model/prompt/usage/verification сохранены; E2E v2. AI-квота 402 на HTTP не исчерпывалась (unit + диагностическая 402 в E2E); см. TESTING §9. — owner: AI + QA
- [ ] **AI-10.** Eval-набор, red-team, независимая оценка качества/согласия проверок, метрики, независимый верификатор — 1.3. — owner: AI + QA

### Data Engineer (`Data`)

- [~] **DATA-01.** Skill graph: 15 OGE + 16 EGE навыков, 6 доменов, 28 зависимостей (22 required/6 recommended), 31 slug заданий; валидация ссылок/циклов. — owner: Data
- [~] **DATA-02.** Новое задание `oge-quadratic-roots` (`x²−5x+6=0`): эталон, подсказки, решение, провенанс; привязка `oge_quadratic_roots_tasks`; правило. — owner: Data + Verification
- [~] **DATA-03.** `verification_rules` (фактически 7 правил: numbers/probability/practice/geometry-02/algebra-01/algebra-02/quadratic), `plans.json` (3 плана, цены `null`), product IDs. — owner: Data + Verification
- [~] **DATA-04.** Миграция/индексы/каскады/backfill; фактическое число таблиц 52 (22 + 30); миграция на PostgreSQL. — owner: Data + Backend
- [~] **DATA-05.** Аналитика/экономика: overview/economics/export; `insufficient_data`, нули, без выдуманных цен; CSV-экранирование. — owner: Data + Backend
- [~] **DATA-06.** Идемпотентные seed'ы (admin/skills/plans/rules/content) и общий `seed_all`; документация команд. — owner: Data + Backend
- [ ] **DATA-07.** Retention/очистка (логи, тикеты, вложения, usage), DSAR-экспорт, удаление файлов/бэкапов — 1.2. — owner: Data
- [ ] **DATA-08.** Валидационная выборка, калибровка/IRT, расширение банка заданий, независимая предметная проверка — 1.3. — owner: Data
- [~] **DATA-09.** Сверка фактов (число навыков/зависимостей/правил/таблиц) с DATABASE/TESTING; после seed — подтвердить. — owner: Data + QA

### DevOps Engineer (`DevOps`)

- [x] **OPS-01.** Docker Desktop установлен; `docker compose --env-file .env.docker up -d --build`: postgres/redis/qdrant/backend healthy, `/readyz` все проверки true, миграции 0001→0002, seed, RAG fastembed 52 points, `/admin`, live E2E; см. TESTING §9.3. — owner: DevOps (lead)
- [~] **OPS-02.** Compose/env: `BILLING_PROVIDER`, `ADMIN_EMAIL/ADMIN_PASSWORD/ADMIN_NAME`, `GOOGLE_PLAY_PACKAGE_NAME/GOOGLE_PLAY_SERVICE_ACCOUNT_JSON/GOOGLE_PLAY_WEBHOOK_SECRET`, `VERIFIER_PROVIDER/VERIFIER_MODEL`, `UPLOAD_DIR`, volumes; `.env.example`/`.env.docker.example` без секретов. `AI_DAILY_COST_LIMIT_USD` в коде/`.env.example` на 2026-12-23 не найден — добавить глобальный предохранитель или зафиксировать, что действует только per-plan `ai_cost_per_day_usd`. — owner: DevOps
- [~] **OPS-03.** Entrypoint: миграции + seed (content/admin/skills/rules/plans); uploads volume; healthchecks; `/admin`; запуск после зависимостей. — owner: DevOps
- [~] **OPS-04.** Скрипты: `seed_admin`, `seed_billing`/`seed_skills`, reconcile, smoke; команды в DEPLOYMENT/RUNBOOK/ENVIRONMENT. — owner: DevOps + Backend
- [~] **OPS-05.** Live DeepSeek smoke воспроизводим (`AI_PROVIDER=deepseek`, ключ только в env, не в логах); `scripts/smoke_ai.py`. — owner: DevOps + lead
- [~] **OPS-06.** Backup/uploads: описать пути/volumes, команды бэкапа/восстановления; проверка — после compose. — owner: DevOps
- [ ] **OPS-07.** CI (pytest + Android unit + smoke), staging, HTTPS reverse proxy, admin perimeter/VPN/allowlist. — owner: DevOps (1.2)
- [ ] **OPS-08.** Мониторинг/алерты (5xx, readiness, AI errors, cost guard, webhook failures), бэкапы Postgres/uploads + restore-учение. — owner: DevOps (1.2)
- [ ] **OPS-09.** Ротация секретов/secret manager, retention логов, воркер reconcile/очереди, multi-instance. — owner: DevOps + Security (1.2)

### QA Engineer (`QA`)

- [~] **QA-01.** Регрессия MVP: 137 backend + 13 Android + E2E v1 — перепрогнать после интеграции; фактические счётчики — из логов, не из ожиданий. — owner: QA
- [~] **QA-02.** Backend-тесты расширения: family/history/feedback/billing/skills/verification/admin; счётчики — в TESTING §9. — owner: QA + Backend
- [~] **QA-03.** E2E v2 по 10 критериям (`EXTENSION_SPEC` §5 / MASTER_PROMPT_V2 §11): семья, история, 402, поддержка, тарифы, верификация, админка. — owner: QA + lead
- [~] **QA-04.** Android v2: сборка APK, сценарии student/parent/история/поддержка/подписка/AI-report/verification; скриншоты (если сняты) — в `docs/assets/`. — owner: QA + Android
- [~] **QA-05.** Verification: `x²−5x+6=0`, wrong/extra/format, эквивалентные формы, conflict → needs_review, manual review, «не 100%». `tests/test_verification.py` — **103 passed** по отчёту backend-verification; лог/повторный прогон — QA/lead. — owner: QA
- [~] **QA-06.** Billing: mock flow, 402 с details, cancel/resume/restore/refund/reconcile, effective plan own+family/отзыв, Google Play verify/webhook с моками, идемпотентность. — owner: QA
- [~] **QA-07.** Negative/security: IDOR (чужой parent/student/admin), consent bypass, admin JWT type confusion, upload, webhook secret/idempotency, quota bypass, CSV injection. — owner: QA + Security
- [~] **QA-08.** Docker/live: compose up, `/readyz`, seed, live DeepSeek, E2E; зафиксировать в TESTING §9 с доказательствами. — owner: QA + lead
- [~] **QA-09.** `docs/TESTING.md` §9: фактические результаты/счётчики/ограничения; не выдумывать; незавершённое — явно. — owner: QA + docs-ext
- [ ] **QA-10.** Нагрузка, 429/413/fuzz, доступность, process death, TalkBack, release-сборка — 1.2. — owner: QA
- [ ] **QA-11.** Независимый Android QA/security-аудит (в MVP были остановлены квотой) — 1.2. — owner: QA + Security

### Security Engineer (`Security`)

- [~] **SEC-01.** Модель угроз/чек-лист v2: parent access/IDOR, consent bypass, admin auth, uploads, webhook, quota, prompt injection, PII в поддержке, Google Play, audit — `SECURITY.md` §12. — owner: Security
- [~] **SEC-02.** IDOR-матрица family: чужой parent 404, нет разрешения 403, `share_history`, revoke немедленно, повторная заявка; тесты/проверка. — owner: Security + QA
- [~] **SEC-03.** Admin: отдельный JWT и type confusion, активность админа, rate limit login, **RBAC не реализован** (на 2026-12-23 проверок ролей по эндпоинтам нет → любой активный админ = полный доступ; долг 1.2), XSS/CSP (CSP задан в `admin_web_router.py`), CSV injection, sessionStorage. — owner: Security
- [~] **SEC-04.** Вложения: magic bytes/типы/размер, чужой доступ 404, вне webroot, `nosniff`; антивирус/EXIF — gap. — owner: Security
- [~] **SEC-05.** Billing: webhook secret constant-time/idempotency, purchase token не в логах, серверная проверка, без карт; реальный Play — gap (1.2). — owner: Security
- [~] **SEC-06.** Quota/entitlements: обход, гонки, family boundary, cost guard; 402 не 500. — owner: Security
- [~] **SEC-07.** Privacy: согласия/версии, минимизация, AI-жалоба без лишних ПДн, логи, удаление/вложения/бэкапы, 152-ФЗ/несовершеннолетние — legal gap. — owner: Security
- [~] **SEC-08.** Prompt injection через жалобы/отзывы/тикеты/материалы: экранирование в админке, не исполнять, не подмешивать в промпты. — owner: Security + AI
- [~] **SEC-09.** Секреты/логи/аудит/экспорты; перечислить непроверенное в SECURITY/TESTING; не завышать. — owner: Security
- [ ] **SEC-10.** Пентест/red-team, 2FA, RBAC-детализация, retention/DSAR, Play Data safety, юридическое заключение — 1.2. — owner: Security + PM
- [ ] **SEC-11.** Защита audit-log (append-only/целостность), шифрование бэкапов/вложений, антивирус, алерты — 1.2. — owner: Security

### Сквозные артефакты и финальная сверка

| Артефакт | Владелец | Статус на 2026-12-23 |
|---|---|---|
| `docs/MASTER_PROMPT_V2.md`, `docs/RELEASE_PLAN.md`, 7 новых docs, ADR 0010–0014 | docs-ext / Architect | [x] написаны; ссылки и факты сверяются |
| `README`, `ARCHITECTURE`, `DATABASE`, `API`, `SECURITY`, `DEPLOYMENT`, `ENVIRONMENT`, `RUNBOOK`, `TESTING` | docs-ext / lead | [~] обновлены под v2; финальная сверка после кода |
| Фактические счётчики backend/Android тестов v2 | QA / lead | [x] backend **330 passed**; Android **29 passed**; E2E v2 **ALL PASS**; live 27 вызовов ≈$0.015644 — TESTING §9 |
| Docker Compose runtime, live DeepSeek E2E, Android v2 APK/скриншоты | lead / DevOps / Android / QA | [~] см. TESTING §9; live smoke DeepSeek уже подтверждён отдельно |
| Google Play real, цены, юридическая экспертиза | PM / Security / lead | [ ] 1.2 |

## Известные ограничения (честно)

> Ниже — ограничения на момент приёмки MVP (`5eaf9bd`). Статус среды обновлён 2026-12-23: Docker Desktop установлен, live DeepSeek smoke выполнен; ограничения расширения — в отдельном списке после MVP-списка и в TESTING §9.

1. **Docker Desktop отсутствовал на момент baseline** (обновлено: установлен 2026-12-23, см. ниже). Compose/Dockerfile статически проверены; runtime на момент `5eaf9bd` не подтверждён. Локальный E2E MVP — pgserver + embedded Qdrant + hash embeddings + scripted AI, не production.
2. **Ключ DeepSeek не был предоставлен на момент baseline** (обновлено: live smoke выполнен 2026-12-23, см. ниже). Mock-тесты пройдены; полный live E2E тьютора ещё требует подтверждения.
3. **RAG**: 52 чанка из официальных документов ФИПИ 2027; 0 официальных заданий в каталоге (только 30 авторских, явно маркированных); не весь открытый банк; условия/формулы заданий не индексируются; 20 чанков — редакционные заголовки. Реальный fastembed проверен на отдельном retrieval-тесте; локальная коллекция — hash.
4. **Независимые аудиторы** (security, Android QA) остановлены лимитом квоты провайдера; их отчёты отсутствуют. Ручная приёмка и 137+13 тестов выполнены; пробелы перечислены в TESTING §7.
5. **Не проверено на эмуляторе**: экзаменационный режим в TaskScreen, logout/delete через UI, редактирование имени/цели, поворот/process death, TalkBack, release APK. API-пути и код реализованы.
6. **После последних правок** (strengths fallback, scripted success text, source dedupe, Progress wording): pytest 137 passed; APK пересобран и переустановлен; backend-процесс, запущенный для UI-демо, был старше правок strengths/scripted и не перезапускался; скриншоты результата/решённой задачи отражают состояние до этих косметических правок. Для применения backend-правок — перезапуск `start_backend_local.py`.
7. **Правовая/возрастная экспертиза**, политика ПДн, подтверждение email, сброс пароля, 2FA, мониторинг/бэкапы/CI — не входили в объём MVP; см. ROADMAP/SECURITY.
8. **Артефакты вне git**: `data/` (логи, pgdata, кэш модели, скриншоты-черновики), `.venv`, `data/gradle-home`; это локальная среда. В git — код, контент, документация, `dist/Examtutor-debug.apk`, `docs/assets`.

### Ограничения расширения v2 (честно; на момент написания docs)

1. **Google Play не проверен на реальном аккаунте**: product IDs/base plans/service account/RTDN/refund/restore — только mock-тесты; реальные списания не включены. Цены — `null`/placeholder; оферта/автопродление/54-ФЗ/налоги — 1.2.
2. **RBAC админки может быть coarse**: роль есть в `admin_users`/JWT, но детальные проверки по эндпоинтам не подтверждены; 2FA, отзыв admin-сессий, IP-allowlist, аудит входов — 1.2.
3. **Юридическая база не проверена**: 152-ФЗ, несовершеннолетние, согласия, трансграничная передача AI, Google Play Data safety, retention/DSAR, удаление вложений/бэкапов — открытые пункты 1.2; email/возраст не подтверждаются.
4. **Verification Engine покрывает подмножество**: 7 пилотных правил из 31 задания; AI-проверка при той же модели не независима (`confidence≤0.55`); качество объяснений в основном не проверяется; ручная очередь без SLA; валидность/согласие проверок не измерены.
5. **Диагностика**: 31 задание/31 навык, 1–2 задания на навык; нет полной IRT/валидности/надёжности; early stop — эвристика; экзаменационный балл не прогнозируется. **Требует проверки:** направление онлайн-калибровки `b` в `estimator.update_calibration` (при верном ответе `b` растёт) — сверить с методистом/тестом; см. DIAGNOSTIC §9.
6. **Docker/live E2E/Android v2**: Docker Desktop установлен и live smoke DeepSeek выполнен, но `docker compose up --build -d`, полный live E2E и приёмка новых Android-экранов/скриншотов на момент написания не подтверждены — см. TESTING §9.
7. **Поддержка**: без SLA, email/push, назначения тикетов, антивируса вложений; уведомления только in-app; экспорт CSV — базовый.
8. **Независимый security-аудит/пентест и Android QA** для v2 не завершены; rate-limit/413/fuzz/нагрузка — 1.2.
9. **Счётчики тестов v2** не выдумываются: заполняются QA/lead из логов в TESTING §9; до этого — только baseline 137 + 13 и отдельный live smoke.
10. **Контракт/БД `users.role`:** миграция и тест `test_user_role_check_allows_parent_and_admin` допускают `admin` в `users`, хотя EXTENSION_SPEC §1 и API — только `student|parent`; API-путь закрыт, admin — в `admin_users`. Нужно решение lead/архитектора (ужесточить CHECK + тест или явно разрешить `admin` как legacy); см. DATABASE §5.1, SECURITY §12.1 #14.

## Следующие шаги (обновлено 2026-12-23, расширение v2)

1. **Завершить интеграцию v2:** миграция `0002`, seed (admin/skills/rules/plans), router/deps/config, verification hooks, `/admin`; перегенерировать `docs/openapi.json`.
2. **Docker + live:** `docker compose up --build -d`; `/readyz`; миграции/seed; live DeepSeek smoke и E2E v2; зафиксировать логи в TESTING §9.
3. **Android v2:** собрать APK, пройти сценарии student/parent/история/поддержка/подписка/AI-report/verification; новые скриншоты — в `docs/assets/`.
4. **Тесты и доказательства:** pytest v2, Android unit v2, E2E v2 (10 критериев), verification/billing mocks, admin/IDOR; фактические счётчики — в TESTING §9.
5. **Сверка docs:** env-имена, маршруты, таблицы, счётчики, скриншоты, ограничения; обновить README/DATABASE/API/SECURITY/TESTING; проверить ссылки.
6. **Закрыть долги 1.1:** RBAC-детализация (или явная фиксация), удаление файлов вложений, `AI_DAILY_COST_LIMIT_USD` в env, seed-vs-админка, OpenAPI.
7. **1.2:** реальный Google Play, цены/оферта, юрист 152-ФЗ, email-верификация/сброс пароля/2FA, экспорт/удаление/retention, CI/мониторинг/бэкапы/пентест.
8. **1.3:** банк заданий/предметы, валидация/IRT, независимый верификатор, расширенная семейная аналитика, push/email, эксперименты.


---

## Финальная сверка v2 после приёмки (2026-12-23, lead)

Этот блок уточняет статусы выше (некоторые ограничения в разделах «на момент написания docs» уже закрыты):

### Подтверждено фактическими прогонами

- **Backend pytest:** 330 passed, 0 failed, 0 errors, 80.05 s (`data/logs/pytest-final-v2b.log`; `test_extension_schema` 9, `test_family_history` 17, `test_billing` 28, `test_diagnostic_engine` 23, `test_verification` 104, `test_feedback_admin` 12 + baseline 137). Два старых `test_rag_core` с `tmp_path` в песочнице требовали полного доступа к temp; в финальном чистом прогоне прошли.
- **Docker Compose:** postgres/redis/qdrant/backend healthy; `/readyz` → DB/Redis/Qdrant/AI = true; миграции 0001→0002; seed (31 tasks, 37 skill_nodes, 51 task_skill_links [31 primary+20 secondary], 7 rules, 3 plans, admin); RAG fastembed ingest в контейнере (6 docs, 52 points); `/admin/` доступна; volume uploads/modelcache; entrypoint и startup reconcile работают. Лог: `docker compose --env-file .env.docker logs backend`.
- **E2E:** `scripts/smoke_e2e.py` → ALL PASS и `scripts/smoke_e2e_v2.py` → **ALL PASS (v2)** на Docker Compose backend :8000 (логи `data/logs/smoke-e2e-baseline-docker.log`, `smoke-e2e-v2-docker-final.log`) и ранее на host :8000 (`smoke-e2e-v2-final.log`). Покрыты: семья/согласие/404/403/скрытие/revoke; адаптивные разные последовательности и early stop; FREE diagnostic 402 и снятие после PRO; live DeepSeek-диалог (deepseek-flash, prompt 1.0.0, model/prompt/verification); история родителя/ученика, detail с 9 сообщениями/2 попытками/подсказкой/моделью; AI-report с авто-контекстом; support тикет→ответ→статус→уведомление; review/feedback/модерация; manual review; quality events; billing mock checkout/trial/cancel/resume/restore, платёж+refund, план-редактирование, reconcile, economics; RBAC/админ-JWT; audit.
- **Live DeepSeek:** 27 вызовов, 83 785 prompt + 5 544 completion токенов, ≈$0.015644 (на момент сбора; далее Android-прогон мог добавить) — `ai_usage_logs`; ключ не логируется. `deepseek-live-smoke.log` — отдельный smoke.
- **RBAC админки РЕАЛИЗОВАН** (вопреки раннему ограничению): `require_roles(...)` в `admin.py`; superadmin/support/analyst/content_manager; 20+ отказов в тестах; отказы аудируются; docs/ADMIN_PANEL §2 приведён к факту.
- **Калибровка диагностики исправлена:** стандартное Elo `b += 0.25·(p−s)` (верно → ниже, неверно → выше); `info_gain=H(P)`; 23 теста; early stop после ≥8 ответов при средней confidence ≥0.78 по ≥6 навыкам; seed 6 доменов + 31 навык, 28 зависимостей, 31 primary-привязка (51 всего).
- **OpenAPI:** `docs/openapi.json` перегенерирован из Docker backend: 106 paths, 151 schema, 283 629 байт.
- **Verification:** 104 passed; E2E `x=2; x=3` для x²−5x+6=0 → programmatic 0.97 override, `2` → false; `verification_conflict` в quality events; manual review → manual_review; hint/explain verification в `tutor_messages.verification`; строка `GET /progress skills[]` из API.md убрана (skills — в DiagnosticResult и family child progress).
- **Android v2:** UI-прогон на эмуляторе (сборка 21 078 718): student register/onboarding/диагностика-интро/неверная попытка+verification/тьютор live (welcome→wrong→hint)/AI-report preview→ET-2026-000007/история+деталь/ошибки/поддержка/отзыв/идея; parent register→add child→pending→student accept→linked→child overview/history/detail/report→revoke; billing plans/mock checkout PRO/cancel/resume/restore/payments. Финальная пересборка 21 310 725 (16:36:37) установлена/запущена; unit **29 passed**; 35 скриншотов (`qa/android/screens/v2-*`), 25 — в `docs/assets/v2-*`. Не проверено в UI: полный hint→explain→correct, завершение диагностики/новые поля, review delete, ticket reply send/close, 403-состояние, визуальный ретейк verification-карточки после полировки, light theme/большой шрифт новых экранов — см. TESTING §9.4.

### Что остаётся ограничениями (актуально)

1. **Google Play реальный** не проверялся (нет Play Console/service account/release-подписи); mock-провайдер и моки verify/webhook/refund; при отсутствии google-auth/credentials — 503 `billing_not_configured`. Реальные цены не заданы (null/placeholder) — решает владелец; регионы/лимиты конфигурируемы.
2. **Независимый security-аудит/pentest** и отдельный Android QA не проводились; ручные/авто проверки: RBAC, IDOR, consent, history hide, upload, quota, CSV/XSS, секреты. 2FA, anti-fraud, нагрузочное, fuzz, rate-limit 429/413 live — не гонялись.
3. **Браузерный E2E админ-SPA** не выполнялся (HTTP/CSP/JS-синтаксис/API — да); SPA без React/Next (осознанный выбор: zero-build SPA на FastAPI + vanilla JS; см. ADMIN_PANEL).
4. **Android:** объём проверки — по отчёту android-ext в TESTING §9.4; не все экраны/accessibility/landscape/process-death/release.
5. **Rewind не откатывает skill_mastery/калибровки** (накопительные; knowledge_map/попытки откатываются); skill graph мал (31 навык/31 задание, 1–2 задания на навык), early-stop эвристика; не полная IRT.
6. **AI-квота:** исчерпание `ai_messages` на живом HTTP не гонялось (дорого), unit-тесты consume/402/cost guard + E2E diagnostics quota; `check_cost_budget` и consume подключены в create_session и post_tutor_message.
7. **RAG:** 52 официальных чанка, 31 авторское задание, 0 официальных заданий; 20 чанков — заголовки; не полный банк. Redis rate limiting в Docker включён (REDIS_URL compose), in-memory в host-режиме.
8. **Юридика/152-ФЗ/возраст/оферта/политика ПДн** — не проверялись; согласия — техническая фиксация. `users.role` CHECK допускает legacy `admin`; регистрация admin запрещена, панель — `admin_users`. `AI_DAILY_COST_LIMIT_USD` отсутствует как отдельная env: действует per-plan `ai_cost_per_day_usd` (FREE 0.05 / PRO 1.0 / FAMILY 2.0 USD/день).
9. **Тестовые пользователи** остаются в Docker DB (E2E не удаляет student/parent, чтобы проверить revoke/re-link); это dev-БД, не production.

### Следующие шаги (актуально)

1. Android v2 — завершить UI-приёмку/скриншоты (см. TESTING §9.4); затем финальный коммит и пересборка APK при необходимости.
2. Google Play: Play Console, подписи, service account, product IDs, RTDN, реальные цены/регионы/оферта; проверить verify/webhook/refund на sandbox.
3. Независимый security-аудит + пентест family/admin/billing/upload; 2FA админки; rate-limit 429/413 load; CI.
4. Юридическая экспертиза ПДн/несовершеннолетних, email-верификация, сброс пароля, retention/DSAR, бэкапы/мониторинг.
5. Расширить банк заданий/RAG, валидация IRT, откат skill-слоя при rewind, верификация объяснений, SLA поддержки.


## Тестовый стенд на ВМ (2026-12-23, после приёмки)

- [x] ВМ `185.37.228.128` (Ubuntu 22.04, 1 vCPU/970 MiB/2.7 ГБ свободно): установлен `docker-compose-v2` 2.40.3, поднят стек `/opt/exam-tutor` (postgres, redis, qdrant, backend) на порту 80; `/readyz` через публичный IP — DB/Redis/Qdrant/AI=true; миграции 0001→0002; seed (31 задание, 3 тарифа, 37 навыков, 51 связь, 7 правил, admin); RAG hash 52 чанка; live DeepSeek.
- [x] E2E через публичный URL: baseline ALL PASS (`data/logs/vm-smoke-e2e-baseline.log`), v2 ALL PASS (`data/logs/vm-smoke-e2e-v2.log`).
- [x] Phone APK `dist/Examtutor-phone.apk` (обновлён 2026-12-24: 21 571 231 Б, SHA-256 `DAD1EC96…FA163`; предыдущая сборка 21 310 725 Б, `B44ECC84…68CAFC`) с `API_BASE_URL=http://185.37.228.128/api/v1/`; debug cleartext для IP; скачивание `http://185.37.228.128/admin/assets/Examtutor-phone.apk` (GET 200, SHA совпал); вход на эмуляторе → данные с ВМ. Старый APK использовал `10.0.2.2` (только эмулятор) — причина «телефон в никуда».
- [x] Исправлен CRLF `entrypoint.sh` на ВМ (git archive Windows); host key ВМ изменился — новый принят только в `data/ssh_known_hosts_vm`, глобальный `known_hosts` не менялся.
- [ ] Ограничения стенда: HTTP без TLS (80), публичная админка без 2FA, mock-биллинг, hash-RAG, debug APK, 1 CPU/1 ГБ RAM; бэкапы/мониторинг/ротация после теста; 443 xray не трогали. См. [docs/VM_DEPLOYMENT.md](docs/VM_DEPLOYMENT.md).

## Аудит заданий и путь ученика (2026-12-24)

- [x] Независимо пересчитаны все 31 задание: ответы совпали; ошибок в эталонах/решениях нет. Отчёт — [docs/TASK_AUDIT.md](docs/TASK_AUDIT.md).
- [x] Исправлены ложный допуск `3.91` в `oge-practice-02`, приём запятой/дублей корней в verification, open-response reasoning (миграция `0003_attempt_reasoning`, API, Android, история), конфликт диагностики с open-response, ошибка понятия и утечка подсказок в `oge-numbers-02`, формулировки условий, подсказки и подсказки ввода.
- [x] `qa/audit_tasks.py`: **31 задание, 0 issues** локально и на ВМ; backend **331 passed**; Android **29 passed**; оба APK пересобраны; ВМ обновлена (`0003_attempt_reasoning`, rules force-seed, новый phone APK, SHA совпал).
- [x] UI-прогулка phone APK против ВМ: регистрация → onboarding → диагностика (8 вопросов, early stop, open-response с пояснением) → результат → план → задания (open-response с рассуждением, text-корни, отрицательный integer, choice) → ошибка 3.91 и тьютор live → история с рассуждением → ошибки. Детали — TESTING §11, скриншоты `qa/android/ext/qa-*.png`.
