# ЭкзамТьютор — подготовка к ОГЭ и ЕГЭ

> **Release 1.0 (ветка `release/1.0.0`, 2026-12-24).** Бесплатный релиз без платежей: бренд
> «ЭкзамТьютор», русский UI, free-режим (`BILLING_ENABLED=false`) с прозрачными backend-лимитами.
> Приложение **не опубликовано**; production не запущен (нет домена/HTTPS, release-ключа, юр.
> готовности). Актуальные документы: [RELEASE_1_0_PLAN](docs/RELEASE_1_0_PLAN.md),
> [RELEASE_CHECKLIST](docs/RELEASE_CHECKLIST.md), [KNOWN_LIMITATIONS](docs/KNOWN_LIMITATIONS.md),
> [PRODUCTION_OPS](docs/PRODUCTION_OPS.md), [DOMAIN_SETUP](docs/DOMAIN_SETUP.md),
> [STORE_PUBLICATION](docs/STORE_PUBLICATION.md), [PRIVACY_DATA_MAP](docs/PRIVACY_DATA_MAP.md).
> Разделы ниже — история MVP/v2 и предыдущих итераций; часть чисел/ссылок устарела, приоритет у
> документов Release 1.0 и кода.

**ИИ-репетитор для подготовки к ОГЭ и ЕГЭ, который учит решать, а не выдаёт ответы.**

ExamTutor — Android-приложение + FastAPI backend для школьников 14–18 лет. Стартовый набор — математика ОГЭ и ЕГЭ (профиль). Продукт сочетает адаптивную диагностику, персональный план, каталог проверенных заданий, Socratic AI-тьютора на DeepSeek и RAG по официальным материалам ФИПИ 2027 года.

**Расширение 1.1 (историческая итерация, 2026-12-23):** роли «ученик» и «родитель», семейный кабинет с явным согласием ученика, полная история занятий, поддержка и жалобы на AI, тарифы FREE/PRO/FAMILY с квотами, диагностика на графе навыков, Verification Engine и отдельная админ-панель. Контракт — [`docs/EXTENSION_SPEC.md`](docs/EXTENSION_SPEC.md), продуктовые принципы — [`docs/MASTER_PROMPT_V2.md`](docs/MASTER_PROMPT_V2.md), план и статусы — [`docs/RELEASE_PLAN.md`](docs/RELEASE_PLAN.md), [`TASKS.md`](TASKS.md), [`docs/TESTING.md`](docs/TESTING.md) §9.

> Главный принцип: тьютор задаёт наводящие вопросы и даёт **одну подсказку за раз**. Готовый ответ и подробный разбор появляются только после того, как ученик попробовал сам (порог — 3 содержательные попытки). Эталоны ответов хранятся в проверенном контенте и не отдаются модели как истина в последней инстанции. Прогноз экзаменационного балла не показывается, пока данных недостаточно.

## Рабочий стенд Release 1.0 на ВМ в РФ (194.226.121.192, 2026-12-24)

Проект полностью развёрнут и работает на ВМ в РФ: `root@194.226.121.192`, каталог `/opt/exam-tutor`.
Ubuntu 26.04, 2 vCPU, 1.9 GiB RAM + 2 GiB swap; установлены Docker 29.1.3, Compose 2.40.3, cron,
fail2ban, ufw (22/80/443); стек: PostgreSQL 16 + Redis 7 + Qdrant + FastAPI backend (порт 80),
**fastembed RAG** (6 документов / 52 чанка) и боевой DeepSeek; `APP_ENV=staging`,
`BILLING_ENABLED=false`. Проверены перезагрузка ВМ, автозапуск контейнеров, backup и restore.
Подробно — [`docs/RF_VM_DEPLOYMENT.md`](docs/RF_VM_DEPLOYMENT.md).

- **API:** `http://194.226.121.192/api/v1/` · `/healthz` · `/readyz` (DB/Redis/Qdrant/AI = true) · Swagger `/docs` (staging; в production отключается)
- **Админ-панель:** `http://194.226.121.192/admin/` — email `admin@examtutor.local`; пароль генерируется при развёртывании и лежит в `/opt/exam-tutor/.env` (root, 600): `ssh root@194.226.121.192 "grep '^ADMIN_PASSWORD=' /opt/exam-tutor/.env"`. Не публикуйте его.
- **APK для внутреннего теста (staging, Release 1.0):** `http://194.226.121.192/admin/assets/ekzamtutor-1.0.0-staging.apk` — 21 714 081 байт, SHA-256 `88bfadf4…62a406`; debug-подпись, applicationId `ru.examtutor.app.staging`, `API_BASE_URL=http://194.226.121.192/api/v1/`. **Не для магазинов.** Исходник — `dist/ekzamtutor-1.0.0-staging.apk` (тот же SHA-256).
- **Проверено:** `/healthz` `version=1.0.0`; RAG fastembed 52 чанка; `/billing/plans` и админ-plans → 403 `billing_disabled`; аудит 31 задания — 0 issues (live DeepSeek); регистрация/вход; staging APK на эмуляторе Android 15: онбординг → вход → Home → профиль без биллинга → история → удаление диалога тьютора с автообновлением; backup с проверкой SHA-256 и восстановление БД; reboot.
- **Новая логика обучения (2026-12-24):** вопрос/«не понимаю» — это помощь, а не попытка: `attempts` не растёт, «Ответ неверный» и эталон не показываются; лимиты **3 попытки ответа / 3 шага помощи** (максимум 1 «Объясни»); эталон открывается только после 3 неверных попыток или по кнопке **«Разобрать решение»** (с подтверждением). Проверено live на ВМ и в UI; см. [`TESTING.md`](docs/TESTING.md) §14, [`API.md`](docs/API.md).
- **Бэкапы:** `/var/backups/exam-tutor/` (daily cron 03:30 UTC; retention 14 дней; checksums; локально на ВМ, без offsite). Healthcheck — cron каждые 5 минут; логи `/var/log/exam-tutor/`.
- **Старая ВМ `185.37.228.128` очищена 2026-12-24:** удалены все контейнеры/volumes/network/образы и `/opt/exam-tutor`; оставлен только сторонний `amnezia-xray`. Документ [`docs/VM_DEPLOYMENT.md`](docs/VM_DEPLOYMENT.md) — исторический (до очистки).

> ⚠️ Стенд **тестовый**: HTTP без TLS, debug APK, staging-данные; это **не production** и не повод публиковать приложение. Нет домена/HTTPS, release-ключа, юридической готовности и согласий. Не вводите реальные пароли/ПДн. Release APK/AAB без подписи — см. [`STORE_PUBLICATION.md`](docs/STORE_PUBLICATION.md); ограничения — [`KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md).

## Скриншоты (реальный APK на Android Emulator 15)

| Онбординг | Задание и формулы | AI-тьютор (неверный ответ) |
|---|---|---|
| ![Онбординг](docs/assets/01-onboarding.png) | ![Задание](docs/assets/07-task.png) | ![AI-тьютор](docs/assets/09-tutor-wrong-answer.png) |

| Прогресс и честный readiness | Профиль (тёмная тема) | Главная (тёмная тема) |
|---|---|---|
| ![Прогресс](docs/assets/11-progress.png) | ![Профиль](docs/assets/13-profile-dark.png) | ![Главная](docs/assets/14-home-dark.png) |

Ещё: [сплэш](docs/assets/00-splash.png), [регистрация](docs/assets/02-registration.png), [вопрос диагностики](docs/assets/03-diagnostic-question.png), [результат](docs/assets/04-diagnostic-result.png), [план](docs/assets/05-study-plan.png), [каталог](docs/assets/06-catalog.png), [приветствие тьютора](docs/assets/08-tutor-welcome.png), [решённая задача](docs/assets/10-tutor-solved.png), [профиль (светлая)](docs/assets/12-profile-light.png). Полный пройденный сценарий и ограничения — в [docs/TESTING.md](docs/TESTING.md).

### Расширение v2 (реальный APK, Android 15, live DeepSeek)

| Verification ответа | AI-жалоба: предпросмотр контекста | История занятий |
|---|---|---|
| ![Verification](docs/assets/v2-05-attempt-verification.png) | ![AI report dialog](docs/assets/v2-08-ai-report-dialog.png) | ![History](docs/assets/v2-10-history-list.png) |

| Детали занятия с тьютором | Ошибки | Поддержка: тикет |
|---|---|---|
| ![History detail](docs/assets/v2-11-history-tutor-detail.png) | ![Mistakes](docs/assets/v2-12-mistakes.png) | ![Ticket](docs/assets/v2-16-ticket-detail.png) |

| Родительский кабинет | Ребёнок: обзор | История ребёнка (диалог с тьютором) |
|---|---|---|
| ![Parent home](docs/assets/v2-22-parent-home-child.png) | ![Child overview](docs/assets/v2-23-parent-child-overview.png) | ![Parent history detail](docs/assets/v2-25-parent-history-detail.png) |

| Отчёт для родителя | Привязка: запрос ученику | Семейный доступ |
|---|---|---|
| ![Parent report](docs/assets/v2-26-parent-report.png) | ![Student request](docs/assets/v2-20b-student-family-request.png) | ![Parent profile family](docs/assets/v2-27-parent-profile-family.png) |

Дополнительно: [тьютор — неверный ответ](docs/assets/v2-07-tutor-wrong.png), [каталог](docs/assets/v2-04-catalog.png), [интро диагностики](docs/assets/v2-02-diagnostic-intro.png), [support hub](docs/assets/v2-13-support-hub.png), [отзыв создан](docs/assets/v2-14-review-created.png), [идея отправлена](docs/assets/v2-15-feedback-created.png), [родитель — пусто](docs/assets/v2-17-parent-home-empty.png), [ожидание привязки](docs/assets/v2-18-parent-child-pending.png), [баннер ученика](docs/assets/v2-19-student-home-pending-banner.png), [привязка активна](docs/assets/v2-21-student-parent-linked.png), [история ребёнка](docs/assets/v2-24-parent-child-history.png), [подписка родителя](docs/assets/v2-29-parent-billing.png), [PRO активен](docs/assets/v2-31-billing-pro-active.png), [история платежей](docs/assets/v2-34-billing-payments.png), [привязка отозвана](docs/assets/v2-28-parent-revoked.png). Полный список — в [docs/TESTING.md](docs/TESTING.md) §9.4.

## Что уже есть

### MVP 1.0 (принят, baseline `5eaf9bd`)

| Блок | Реализация |
|---|---|
| Android | Kotlin 2.0, Jetpack Compose, Material 3, MVVM, Hilt, Coroutines, Retrofit + kotlinx.serialization, DataStore, Navigation Compose. Модули `app`, `core`, `data`, `domain`, `feature`. Светлая/тёмная тема, офлайн KaTeX для формул. 14+ экранов, включая AI-тьютор. |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 async, Alembic, PostgreSQL. JWT access/refresh с ротацией, Argon2id, rate limiting, лимит тела запроса, security headers, единый формат ошибок, OpenAPI/Swagger. |
| Диагностика | 10 адаптивных заданий за 15 минут; выбор следующего вопроса по темам и упрощённой IRT-модели; карта знаний, сильные/слабые темы, пробелы, индивидуальный план. |
| AI-тьютор | Единый AI Service с провайдерами (DeepSeek по умолчанию); роли Tutor, Evaluator, Diagnostic, Planner, Explainer; структурированный JSON → Pydantic; повторы, таймауты, rate limit, учёт токенов/стоимости. Режимы «Обучение», «Практика»; «Экзамен» — без ИИ-помощи. Кнопки «Подсказка», «Объясни», «Шаг назад», источники RAG. |
| RAG | Официальные демоверсии, спецификации и кодификаторы ФИПИ 2027 по математике; чанки с метаданными, embeddings (multilingual fastembed), Qdrant, фильтры по экзамену/теме, защита от prompt injection, ссылки только из проверенных метаданных. |
| Контент | Авторские задания ExamTutor в формате ОГЭ/ЕГЭ с проверенными эталонами, подсказками и решениями; явная маркировка происхождения. Официальные материалы ФИПИ — отдельно, с реальными URL и SHA-256. |
| Инфраструктура | Docker Compose: backend, PostgreSQL 16, Redis 7, Qdrant; healthchecks, volumes, миграции и seed при старте. Плюс локальный режим без Docker (pgserver + локальный Qdrant + in-memory rate limit) для этой машины. |
| Тесты | Backend unit/integration/API, AI через mock HTTP, RAG retrieval, Android unit/UI, API E2E, сквозная проверка на эмуляторе. |

### Расширение 1.1 (в этой итерации; финальная приёмка — [TESTING §9](docs/TESTING.md))

| Блок | Что добавляет | Статус |
|---|---|---|
| Роли и семья | Регистрация `student`/`parent`; привязка «запрос родителя → явное подтверждение ученика»; разрешения; отзыв доступа; семейный отчёт; уведомления | В этой итерации; см. [FAMILY_PRIVACY](docs/FAMILY_PRIVACY.md) |
| История | Полная история тьютора/попыток/диагностики с фильтрами и деталями; журнал ошибок; глубина по тарифу | В этой итерации; см. [FEEDBACK_SUPPORT](docs/FEEDBACK_SUPPORT.md) |
| Поддержка | Фидбек, отзывы, тикеты с вложениями, жалобы на AI с минимальным контекстом и предпросмотром; админ-очереди | В этой итерации |
| Тарифы | FREE/PRO/FAMILY, лимиты и цены из конфигурации (цены — placeholder), entitlements, квоты `402`, mock-биллинг, Google Play-адаптер с моками | В этой итерации; реальный Play — 1.2; см. [BILLING](docs/BILLING.md), [ECONOMICS](docs/ECONOMICS.md) |
| Диагностика | Граф навыков (15 OGE + 16 EGE), адаптивный выбор, Elo + Bayesian mastery, early stop, critical gaps; без прогноза балла | В этой итерации; см. [DIAGNOSTIC](docs/DIAGNOSTIC.md) |
| Верификация | 5 уровней (эталон → SymPy → правила → AI → эксперт), три оси результата, конфликты → ручная проверка, quality events | В этой итерации; см. [VERIFICATION](docs/VERIFICATION.md) |
| Админка | Отдельные `admin_users` и admin JWT, SPA `/admin`, тикеты/отзывы/фидбек/AI-жалобы/quality events, ручная верификация, тарифы, материалы, экономика, аудит | В этой итерации; см. [ADMIN_PANEL](docs/ADMIN_PANEL.md) |
| Android v2 | Экраны родителя, истории/деталей/ошибок, поддержки/отзывов, подписки, AI-жалобы с предпросмотром, verification-бейджи; APK 21+ МБ; UI-приёмка на эмуляторе | В этой итерации; фактические сценарии/скриншоты — TESTING §9.4 |

> **Проверено на 2026-12-24 (историческая сводка; актуальные числа Release 1.0 — ниже):** Docker Compose (postgres/redis/qdrant/backend healthy), миграции `0001→0003` (`0003_attempt_reasoning`), seed, независимый аудит всех 31 задания + API-аудит (0 замечаний) и полный путь ученика, live DeepSeek-тьютор (welcome → hint → correct), baseline E2E + v2 E2E (ALL PASS), **331 backend-тест**, Android **29 unit-тестов**, Verification Engine, RBAC админки. **Не считать готовым без отдельной проверки:** реальные платежи Google Play и RTDN, утверждённые цены/оферта, юридическая экспертиза 152-ФЗ и согласий несовершеннолетних, независимый security-аудит/pentest, браузерный E2E админ-SPA, полный охват Android-экранов/accessibility. Подробно — [TASK_AUDIT.md](docs/TASK_AUDIT.md), [«Честные ограничения»](#честные-ограничения), [TASKS.md](TASKS.md) и [TESTING §9–11](docs/TESTING.md).

Актуальный статус и известные ограничения — в [TASKS.md](TASKS.md) и в разделе [«Честные ограничения»](#честные-ограничения).

## Быстрый старт

### Вариант A. Docker Compose (рекомендуется для production-подобного запуска)

Нужны Docker Desktop (или Docker Engine + Compose v2), Git. Android SDK для backend не требуется. На этой машине Docker Desktop установлен (Docker 29.10.2, Compose 5.8.1); для расширения подготовлены `.env.example` и `.env.docker.example`.

```bash
cp .env.example .env
# отредактируйте .env: сгенерируйте JWT_SECRET и при необходимости впишите DEEPSEEK_API_KEY
docker compose up --build -d
docker compose ps
```

Backend: <http://localhost:8000>, Swagger: <http://localhost:8000/docs>, health: `GET /healthz`, готовность: `GET /readyz`, админ-панель: <http://localhost:8000/admin/>.

При старте контейнер применяет миграции Alembic и идемпотентно загружает контент (включая планы, граф навыков, правила верификации и администратора из `ADMIN_EMAIL`/`ADMIN_PASSWORD`/`ADMIN_NAME`, если они заданы). RAG-индексация и сверка подписок запускаются отдельными командами:

```bash
docker compose exec backend python scripts/ingest_fipi.py
docker compose exec backend python -m scripts.billing_reconcile
```

Переменные расширения (полный список — в [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md)): `BILLING_PROVIDER=mock|google_play` (локально — `mock`), `ADMIN_EMAIL`/`ADMIN_PASSWORD`/`ADMIN_NAME`, `GOOGLE_PLAY_PACKAGE_NAME`/`GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`/`GOOGLE_PLAY_WEBHOOK_SECRET` (пусто/placeholder до 1.2), `VERIFIER_PROVIDER`/`VERIFIER_MODEL`, `UPLOAD_DIR`. Глобальный `AI_DAILY_COST_LIMIT_USD` в `.env.example`/коде на 2026-12-23 не найден — действует per-plan `ai_cost_per_day_usd` (см. [BILLING](docs/BILLING.md)). Реальные секреты — только в `.env`/secret manager; `.env.example` содержит placeholders.

> **Проверка на этой машине (обновлено 2026-12-24, после аудита заданий):** `docker compose --env-file .env.docker up -d --build` развёрнут и проверен: postgres/redis/qdrant/backend healthy, `/readyz` → DB/Redis/Qdrant/AI = true, миграции `0001→0003`, seed (31 задание, 3 тарифа, 7 правил, skill graph), RAG fastembed ingest (6 документов, 52 чанка), live E2E v2 и baseline E2E — ALL PASS. Docker CLI в PATH не входит: `C:\Users\expro\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe`. Подробности — [TESTING §9](docs/TESTING.md). Рабочий локальный запуск без Docker — вариант B.

### Вариант B. Локальный запуск на Windows без Docker

Проверено на этой машине: JDK 17, Python 3.12 (venv), PostgreSQL через `pgserver`, локальный Qdrant, rate limiting in-memory. Нужны PowerShell и Python 3.12; Docker не нужен.

```powershell
# 1. Зависимости backend (venv создаётся один раз)
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

# 2. Конфигурация (локальный .env уже подготовлен; при необходимости скопируйте .env.example)
#    Для локальной демонстрации без ключа DeepSeek: AI_PROVIDER=scripted
#    Для реального тьютора: AI_PROVIDER=deepseek и DEEPSEEK_API_KEY=... в .env

# 3. Backend: PostgreSQL (pgserver), миграции, seed, RAG-индексация, uvicorn :8000
backend\.venv\Scripts\python.exe scripts\start_backend_local.py --port 8000 --pgdata data\pgdata_lead

# 4. Проверка
Invoke-RestMethod http://127.0.0.1:8000/readyz

# 5. Расширение (после seed; из backend): админ создаётся из ADMIN_EMAIL/ADMIN_PASSWORD/ADMIN_NAME
#    Админка: http://127.0.0.1:8000/admin/
#    Сверка подписок: backend\.venv\Scripts\python.exe -m scripts.billing_reconcile
```

Скрипт печатает фактический порт PostgreSQL и путь к логам; при повторном запуске данные сохраняются в `data/pgdata_lead` и `backend/.qdrant_local`. Если предыдущий запуск был аварийно прерван и PostgreSQL не стартует (WAL recovery в песочнице), укажите новый каталог `--pgdata data\pgdata_lead2` или удалите dev-каталог `data/pgdata*` — миграции и seed применятся заново (см. RUNBOOK).

Если нужен только backend без локального PostgreSQL (unit-тесты):

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

### Android-приложение

Требования: JDK 17, Android SDK (platform 35, build-tools 35), Android Emulator или физическое устройство.

```powershell
# Сборка debug APK (на этой машине; скрипт сам выставит GRADLE_USER_HOME и нужные флаги)
pwsh -File scripts\build_android.ps1
# APK: dist\Examtutor-debug.apk и android\app\build\outputs\apk\debug\app-debug.apk
```

На этой машине уже подготовлен AVD `examTutor` (Android 15, x86_64) и запускается эмулятор:

```powershell
pwsh -File scripts\run_emulator.ps1
# затем
& "D:\Android\sdk\platform-tools\adb.exe" -s emulator-5554 install -r dist\Examtutor-debug.apk
```

Приложение в debug-сборке обращается к backend по адресу `http://10.0.2.2:8000/api/v1/` (это хост-машина из Android Emulator). Для физического устройства/другого адреса:

```powershell
cd android
.\gradlew.bat --no-daemon assembleDebug -Pexamtutor.apiBaseUrl=http://<LAN-IP>:8000/api/v1/
# или adb reverse tcp:8000 tcp:8000 и base URL http://127.0.0.1:8000/api/v1/
```

Debug-сборка разрешает cleartext только для локальной разработки; release должен использовать HTTPS (см. [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).

## DeepSeek: подключение реального AI

Ключ **никогда** не хранится в Android-приложении, репозитории или промптах. Он указывается только в локальном `.env` на сервере:

```dotenv
AI_PROVIDER=deepseek
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
```

1. Создайте API-ключ в личном кабинете DeepSeek: <https://platform.deepseek.com/api_keys>.
2. Впишите его в `.env` (файл в `.gitignore`), не присылайте ключ в чат и не коммитьте.
3. Перезапустите backend.
4. Проверьте live-интеграцию: `backend\.venv\Scripts\python.exe scripts\smoke_ai.py` (делает один минимальный структурированный запрос и печатает usage/стоимость без секретов).

Интеграция написана по актуальной документации DeepSeek (проверено 2026-12-23): OpenAI-совместимый `POST https://api.deepseek.com/chat/completions`, модели `deepseek-flash` / `deepseek-v4-pro`, JSON Output, `thinking: {"type": "disabled"}` для низкой задержки тьютора, повторы на 408/409/429/5xx, учёт `prompt_cache_hit_tokens`/`prompt_cache_miss_tokens` и стоимости. См. [docs/AI.md](docs/AI.md).

> **Статус live DeepSeek (обновлено 2026-12-23).** Ключ предоставлен и проверен: smoke-вызов `deepseek-flash` (роль evaluator) прошёл — 2253 prompt + 82 completion = 2335 токенов, ≈$0.0007743, 1.239 с; лог — `data/logs/deepseek-live-smoke.log`. Это **один** проверочный вызов, а не полный live E2E диалога тьютора с верификацией; полный live-сценарий — в [TESTING §9](docs/TESTING.md). Ключ в репозиторий/APK не попадает. `AI_PROVIDER=scripted` остаётся только тестовым/демо-провайдером и не подменяет DeepSeek по умолчанию.

## Сквозной сценарий MVP

1. Установить APK на Android Emulator (или телефон).
2. Зарегистрироваться (email + пароль + имя).
3. Выбрать ОГЭ (или ЕГЭ) → предмет «Математика» → цель/дату/время занятий.
4. Пройти адаптивную диагностику (10 вопросов, 15 минут).
5. Получить оценку готовности, сильные/слабые темы, карту пробелов.
6. Увидеть индивидуальный план подготовки.
7. Открыть задание из каталога/плана.
8. Начать диалог с AI-тьютором: наводящие вопросы, подсказка, объяснение, шаг назад.
9. Решить задачу самостоятельно; получить оценку и разбор ошибки.
10. Увидеть обновлённые прогресс, карту знаний и план.
11. В профиле: сменить тему, выйти, удалить аккаунт.

API-сценарий без Android проверяется скриптом `scripts/smoke_e2e.py` (см. [docs/TESTING.md](docs/TESTING.md)).

## Сценарий расширения 1.1

1. **Родитель** регистрируется (`parent`), отправляет запрос по email ученика; **ученик** видит запрос и подтверждает (или отклоняет) — только после этого открывается семейный доступ. Ученик может скрыть историю или отозвать привязку в любой момент.
2. **Ученик** проходит адаптивную диагностику на графе навыков: до 10 вопросов, early stop по уверенности, результат с `critical_gaps`/рекомендациями; FREE-квота — 1 диагностика в месяц (`402` с понятным текстом при исчерпании).
3. **Тьютор**: реальный диалог (welcome → неверный ответ → подсказка → объяснение → верный ответ) с model/prompt-версиями и `verification`; при исчерпании AI-лимита — `402 quota_exceeded`; после апгрейда лимит выше.
4. **Родитель** видит прогресс, диагностику, план, ошибки и историю занятий (в пределах разрешений и `share_history`); отчёт — basic, расширенный — на FAMILY.
5. **Поддержка**: фидбек/отзыв; тикет с ответом поддержки; жалоба на сообщение тьютора с предпросмотром минимального контекста → обращение + событие качества; ответ виден в «Моих обращениях».
6. **Подписка**: планы FREE/PRO/FAMILY, mock checkout → активная подписка и повышенные лимиты; отмена/возобновление/восстановление/возврат/сверка; история платежей; админ меняет цену/лимит без кода. Реальный Google Play — 1.2.
7. **Верификация**: `x²−5x+6=0` → «Проверено программно» (SymPy), неверные/лишние корни/формат — предупреждения; конфликт → ручная проверка; статусы не «100% проверено».
8. **Админка** (`/admin/`): вход, очереди обращений/отзывов/фидбека/AI-жалоб/quality events, ручная верификация, тарифы, материалы, экономика, аудит.

Полный список критериев приёмки и фактический статус — [`docs/MASTER_PROMPT_V2.md`](docs/MASTER_PROMPT_V2.md) §11 и [`docs/TESTING.md`](docs/TESTING.md) §9. Неподтверждённые пункты не считать выполненными.

## Архитектура

```text
Android (Kotlin/Compose, MVVM, Hilt)
  app ──▶ core (design system, KaTeX WebView)
   │        domain (models, repository interfaces)
   │        data (Retrofit, DataStore, token store)
   └──▶ feature (auth, onboarding, home, diagnostics, plan, catalog, tutor, progress, profile)
        │  HTTPS/JSON, только собственный backend
        ▼
FastAPI backend (Python 3.12)
  api/v1 ──▶ services ──▶ repositories ──▶ SQLAlchemy ──▶ PostgreSQL
               │
               ├─ AI Service: DeepSeek (Tutor/Evaluator/Diagnostic/Planner/Explainer) + scripted (tests/E2E)
               ├─ RAG: chunks → embeddings (fastembed) → Qdrant → retrieval → guarded prompt context
               ├─ Learning engine: adaptive diagnostic, answer checker, knowledge map, planner, progress
               ├─ Skill graph: Elo-ability + Bayesian mastery, early stop, critical gaps
               ├─ Verification Engine: reference → SymPy → rules → AI review → manual review; quality events
               ├─ Family/History: связи parent↔student, разрешения, consent, история, уведомления
               ├─ Billing: планы/entitlements/квоты, PaymentProvider (mock / Google Play / manual)
               └─ Support/Admin: тикеты, отзывы, AI-жалобы, админ-SPA /admin, аудит
        │
        ├─ Redis: rate limiting
        └─ Qdrant: векторы RAG-фрагментов
```

- Подробно: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- API: [docs/API.md](docs/API.md), Swagger `/docs`, машиночитаемая схема [docs/openapi.json](docs/openapi.json).
- Данные: [docs/DATABASE.md](docs/DATABASE.md).
- AI и RAG: [docs/AI.md](docs/AI.md), [docs/RAG.md](docs/RAG.md).
- Безопасность: [docs/SECURITY.md](docs/SECURITY.md).
- Продукт и UX: [docs/PRODUCT.md](docs/PRODUCT.md), [docs/USER_FLOWS.md](docs/USER_FLOWS.md), [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md), [docs/SCREENS.md](docs/SCREENS.md), [docs/ROADMAP.md](docs/ROADMAP.md).
- Расширение: [docs/MASTER_PROMPT_V2.md](docs/MASTER_PROMPT_V2.md), [docs/RELEASE_PLAN.md](docs/RELEASE_PLAN.md), [docs/FAMILY_PRIVACY.md](docs/FAMILY_PRIVACY.md), [docs/BILLING.md](docs/BILLING.md), [docs/ECONOMICS.md](docs/ECONOMICS.md), [docs/DIAGNOSTIC.md](docs/DIAGNOSTIC.md), [docs/VERIFICATION.md](docs/VERIFICATION.md), [docs/FEEDBACK_SUPPORT.md](docs/FEEDBACK_SUPPORT.md), [docs/ADMIN_PANEL.md](docs/ADMIN_PANEL.md).
- Архитектурные решения: [docs/adr/](docs/adr/).
- Среда и запуск: [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md), [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), [docs/RUNBOOK.md](docs/RUNBOOK.md).

### Структура репозитория

```text
exam-tutor/
├── android/                     # Kotlin/Compose приложение (app, core, data, domain, feature)
├── backend/
│   ├── app/
│   │   ├── api/v1/              # REST-маршруты
│   │   ├── core/                # конфиг, безопасность, ошибки, rate limit, логи
│   │   ├── db/                  # engine/session, seed
│   │   ├── models/              # SQLAlchemy 2
│   │   ├── repositories/        # доступ к данным
│   │   ├── schemas/             # Pydantic v2
│   │   ├── services/
│   │   │   ├── ai/              # DeepSeek, провайдеры, промпты, роли
│   │   │   ├── rag/             # ingestion, embeddings, retrieval, Qdrant
│   │   │   ├── tutor/           # Socratic-оркестратор, состояние, rewind
│   │   │   ├── diagnostic/      # адаптивная диагностика
│   │   │   ├── verification/    # эталон, SymPy, правила, AI-review, quality events
│   │   │   ├── billing/         # планы, entitlements, квоты, mock/Google Play
│   │   │   ├── family.py, history.py, feedback.py, admin_*.py, notifications.py
│   │   │   └── planner/         # индивидуальный план
│   │   ├── workers/             # задел для фоновых задач
│   │   └── main.py
│   ├── admin_web/               # SPA админ-панели (/admin), без внешних CDN
│   ├── content/                 # проверенные темы, задания, RAG-чанки, провенанс
│   ├── migrations/              # Alembic (0001 MVP, 0002 Extension v2)
│   ├── scripts/                 # seed (content/admin/plans/skills/rules), ingest_fipi, smoke_ai, billing_reconcile
│   ├── tests/                   # pytest
│   ├── Dockerfile
│   └── pyproject.toml
├── docs/                        # продукт, архитектура, API, UX, AI/RAG, безопасность, ADR
├── infrastructure/docker/       # вспомогательные конфиги
├── scripts/                     # запуск, эмулятор, smoke, сборка APK
├── dist/                        # готовый APK (артефакт сборки)
├── docker-compose.yml
├── .env.example
├── TASKS.md
└── README.md
```

## Контент и происхождение

- **Официальные источники:** демонстрационные варианты, спецификации и кодификаторы ФИПИ **2027** по математике (ОГЭ; ЕГЭ профиль), скачаны с `doc.fipi.ru` 2026-12-23. Реальные URL, SHA-256 и перечень чанков — в [backend/content/rag_manifest.json](backend/content/rag_manifest.json), [docs/CONTENT_PROVENANCE.md](docs/CONTENT_PROVENANCE.md).
- **Авторские задания ExamTutor** явно помечены `exam_tutor_original` и не выдаются за материалы ФИПИ. У каждого есть эталон, подсказки, объяснение концепции и подробное решение.
- **RAG** использует только проверенные текстовые фрагменты официальных документов; сломанные при извлечении формул не включаются. Ссылки в ответах тьютора формируются только из метаданных найденных фрагментов и проходят allowlist доменов ФИПИ/Рособрнадзора; модель не придумывает URL.
- Полные PDF в репозиторий не коммитятся (только производные фрагменты с атрибуцией); скрипты и манифест позволяют воспроизвести загрузку.

## Тесты и проверка

| Что | Команда | Статус |
|---|---|---|
| Backend pytest (Release 1.0) | `cd backend; .\.venv\Scripts\python.exe -m pytest -q --basetemp=..\data\pytest_release_final` | **357 passed, 0 failed** (82.05 s; лог `data/logs/pytest-learning-full.log`) |
| Аудит 31 задания (API, локально и ВМ) | `backend\.venv\Scripts\python.exe qa\audit_tasks.py` | **31 задание, 0 issues**; 17 пограничных форматов + 4 open-response + 422-пробы; [TASK_AUDIT](docs/TASK_AUDIT.md), `data/logs/task-audit-local-fixed.log`, `task-audit-vm-fixed.log` |
| API E2E (MVP-регрессия) | `backend\.venv\Scripts\python.exe scripts\smoke_e2e.py` | **ALL PASS** на Docker Compose (`data/logs/smoke-e2e-baseline-docker.log`) |
| API E2E v2 | `backend\.venv\Scripts\python.exe scripts\smoke_e2e_v2.py` | **ALL PASS (v2)** на Docker Compose (`data/logs/smoke-e2e-v2-docker-final.log`), host (`smoke-e2e-v2-final.log`); 100+ проверок |
| Android unit (domain) | `cd android; .\gradlew.bat --no-daemon --no-watch-fs :domain:test` | **29 passed** (16 `ExtensionRulesTest` + 13 `RulesTest`) |
| Android Release 1.0 | `cd android; .\gradlew.bat --no-daemon --no-watch-fs testDebugUnitTest assembleStaging assembleRelease bundleRelease` | **29 unit passed; BUILD SUCCESSFUL**; staging APK 21 714 081 Б (debug), release APK/AAB без подписи и URL; `lintRelease` — BUILD SUCCESSFUL, 0 errors / 24 warnings; артефакты — `dist/` + `SHA256SUMS`; см. [TESTING §12](docs/TESTING.md) |
| Эмулятор | AVD `examTutor` (Android 15), скриншоты в [docs/assets/](docs/assets/) | Student + parent сценарии v2 на live backend; см. [docs/TESTING.md](docs/TESTING.md) §9.4 |
| DeepSeek live | `scripts/smoke_ai.py` + live E2E | **OK**: 27 вызовов, 83 785 prompt + 5 544 completion токенов, ≈$0.015644; `deepseek-flash`, prompt 1.0.0; полный диалог tutor + evaluator в E2E; ключ не логируется |
| Docker Compose | `docker compose --env-file .env.docker up -d --build` | **Проверено**: postgres/redis/qdrant/backend healthy; `/readyz` DB/Redis/Qdrant/AI=true; миграции+seed+RAG fastembed (52 points); `/admin/` |
| RBAC / Verification / Billing | pytest | RBAC enforced (20+ отказов); распределение по файлам — TESTING §9/§11; всего 331 passed; verification покрывает строгие правила корней (запятая/дубли) |

Подробные результаты, покрытие сценариев и известные дефекты — в [docs/TESTING.md](docs/TESTING.md).

## Честные ограничения

1. **Docker:** Docker Desktop установлен (29.10.2 / Compose 5.8.1); **compose-стек проверен**: postgres/redis/qdrant/backend healthy, миграции 0001→0003 (`0003_attempt_reasoning`), seed, RAG fastembed ingest (6 docs/52 points), live DeepSeek E2E и baseline E2E — ALL PASS; `/admin/` доступна. CLI не в PATH — используйте `C:\Users\expro\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe`. Ограничения: один хост/dev-окружение, production TLS/бэкапы/мониторинг/нагрузка не проверялись.
2. **DeepSeek:** live-проверка пройдена: smoke evaluator + полный диалог тьютора в v2 E2E на live DeepSeek (welcome → wrong → hint → explain → correct), model/prompt/usage/verification сохранены. Суммарно 27 вызовов, 83 785 prompt + 5 544 completion токенов, ≈$0.015644 (на момент сбора). AI-квота на живом HTTP не исчерпывалась (дорого) — unit-тесты consume/402/cost guard; диагностическая квота проверена в E2E. `AI_PROVIDER=scripted` — только тесты/демо.
3. **Не все задания — официальные.** В каталоге — авторские задания в формате ОГЭ/ЕГЭ; они маркированы как ExamTutor Original. Официальные материалы ФИПИ (2027) используются в RAG и как источник требований/структуры; выдуманных заданий ФИПИ нет. Полный открытый банк ФИПИ не импортирован (см. ROADMAP).
4. **Нет юридической экспертизы и независимого пентеста.** Для публичного запуска нужны проверка 152-ФЗ/несовершеннолетних, политика ПДн, согласия, оферта/автопродление, подтверждение email/сброс пароля, 2FA, пентест и red-team промптов; см. [docs/SECURITY.md](docs/SECURITY.md), [docs/FAMILY_PRIVACY.md](docs/FAMILY_PRIVACY.md).
5. **Расширение 1.1 — не production-платежи.** Google Play-адаптер покрыт только моками; реальный Play-аккаунт, RTDN, refund/restore и списания не проверялись. Цены — `null`/placeholder; лимиты — стартовые. Реальные платежи и оферта — Release 1.2 ([docs/BILLING.md](docs/BILLING.md)).
6. **Ограничения расширения:** RBAC админки **реализован** (superadmin/support/analyst/content_manager; 20+ тестов отказов; 2FA/отзыв admin-сессий отсутствуют); Verification Engine — 7 пилотных правил из 31 задания, same-model AI-проверка не независима, качество объяснений проверяется ограниченно; диагностика — 31 навык/31 задание (1–2 задания на навык), гибрид Elo+Bayesian без полной IRT и без прогноза балла; rewind не откатывает skill_mastery/калибровки; браузерный E2E SPA не проводился; поддержка без SLA/email/push/антивируса вложений; retention/DSAR — 1.2. Подробно — TASKS «Финальная сверка v2».
7. **MVP-упрощения, сохраняющиеся в 1.1:** один предмет (математика), два экзамена (ОГЭ, ЕГЭ профиль), без офлайн-режима и учительских кабинетов. Планы — [docs/RELEASE_PLAN.md](docs/RELEASE_PLAN.md), [docs/ROADMAP.md](docs/ROADMAP.md).

## Документация

- [TASKS.md](TASKS.md) — живой план, статусы, журнал ограничений.
- [docs/TASK_AUDIT.md](docs/TASK_AUDIT.md) — аудит всех 31 задания, найденные баги и исправления (2026-12-24).
- [docs/PRODUCT.md](docs/PRODUCT.md) — продукт, аудитория, MVP, метрики, монетизация.
- [docs/USER_FLOWS.md](docs/USER_FLOWS.md) — пользовательские сценарии.
- [docs/ROADMAP.md](docs/ROADMAP.md) — этапы и приоритеты.
- [docs/MASTER_PROMPT_V2.md](docs/MASTER_PROMPT_V2.md) — мастер-промпт расширения (заменяет первоначальный бриф MVP).
- [docs/RELEASE_PLAN.md](docs/RELEASE_PLAN.md) — релизы 1.0–1.3, зависимости, честный статус.
- [docs/EXTENSION_SPEC.md](docs/EXTENSION_SPEC.md) — контракт расширения (API/БД/лимиты).
- [docs/FAMILY_PRIVACY.md](docs/FAMILY_PRIVACY.md), [docs/BILLING.md](docs/BILLING.md), [docs/ECONOMICS.md](docs/ECONOMICS.md), [docs/DIAGNOSTIC.md](docs/DIAGNOSTIC.md), [docs/VERIFICATION.md](docs/VERIFICATION.md), [docs/FEEDBACK_SUPPORT.md](docs/FEEDBACK_SUPPORT.md), [docs/ADMIN_PANEL.md](docs/ADMIN_PANEL.md) — расширение: семья/приватность, тарифы/платежи/экономика, диагностика, верификация, поддержка, админка.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — архитектура, компоненты, потоки.
- [docs/API.md](docs/API.md) — REST-контракт.
- [docs/DATABASE.md](docs/DATABASE.md) — модель данных, ER, индексы.
- [docs/AI.md](docs/AI.md), [docs/RAG.md](docs/RAG.md) — AI-движок и база знаний.
- [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md), [docs/SCREENS.md](docs/SCREENS.md) — дизайн и экраны.
- [docs/SECURITY.md](docs/SECURITY.md) — безопасность и приватность несовершеннолетних.
- [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md), [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), [docs/RUNBOOK.md](docs/RUNBOOK.md) — среда, развёртывание, эксплуатация.
- [docs/TESTING.md](docs/TESTING.md) — тест-план, команды, результаты.
- [docs/CONTENT_PROVENANCE.md](docs/CONTENT_PROVENANCE.md) — происхождение контента и официальных материалов.
- [docs/adr/](docs/adr/) — архитектурные решения.

## Команда и процесс

Проект спроектирован и реализован автономной AI-командой под руководством Tech Lead: Product Manager, System Architect, Backend, AI/RAG Engineer, Android Developer, Data/Content Engineer, DevOps, QA, Security. Контракты (`docs/API.md`, `docs/CONTENT.md`, `docs/EXTENSION_SPEC.md`) фиксировались до параллельной реализации; интеграция, приёмка и финальный отчёт — за Tech Lead. Ход работ, роли и ограничения — в [TASKS.md](TASKS.md).

## Лицензии и материалы

- Код проекта — результат разработки ExamTutor MVP. Условия коммерческого использования и лицензирование определяются владельцем продукта.
- Официальные материалы ФИПИ используются с указанием источника и только в объёме, необходимом для образовательной функциональности; перед коммерческим запуском необходимо проверить условия использования и требования правообладателя.
- Сторонние библиотеки (FastAPI, SQLAlchemy, Kotlin, Compose, Hilt, Retrofit, KaTeX, fastembed, Qdrant и др.) распространяются под собственными открытыми лицензиями; их тексты доступны в соответствующих пакетах.
