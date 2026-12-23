# ExamTutor

**ИИ-репетитор для подготовки к ОГЭ и ЕГЭ, который учит решать, а не выдаёт ответы.**

ExamTutor — Android-приложение + FastAPI backend для школьников 14–18 лет. Стартовый набор — математика ОГЭ и ЕГЭ (профиль). Продукт сочетает адаптивную диагностику, персональный план, каталог проверенных заданий, Socratic AI-тьютора на DeepSeek и RAG по официальным материалам ФИПИ 2027 года.

> Главный принцип: тьютор задаёт наводящие вопросы и даёт **одну подсказку за раз**. Готовый ответ и подробный разбор появляются только после того, как ученик попробовал сам (порог — 3 содержательные попытки). Эталоны ответов хранятся в проверенном контенте и не отдаются модели как истина в последней инстанции. Прогноз экзаменационного балла не показывается, пока данных недостаточно.

## Скриншоты (реальный APK на Android Emulator 15)

| Онбординг | Задание и формулы | AI-тьютор (неверный ответ) |
|---|---|---|
| ![Онбординг](docs/assets/01-onboarding.png) | ![Задание](docs/assets/07-task.png) | ![AI-тьютор](docs/assets/09-tutor-wrong-answer.png) |

| Прогресс и честный readiness | Профиль (тёмная тема) | Главная (тёмная тема) |
|---|---|---|
| ![Прогресс](docs/assets/11-progress.png) | ![Профиль](docs/assets/13-profile-dark.png) | ![Главная](docs/assets/14-home-dark.png) |

Ещё: [сплэш](docs/assets/00-splash.png), [регистрация](docs/assets/02-registration.png), [вопрос диагностики](docs/assets/03-diagnostic-question.png), [результат](docs/assets/04-diagnostic-result.png), [план](docs/assets/05-study-plan.png), [каталог](docs/assets/06-catalog.png), [приветствие тьютора](docs/assets/08-tutor-welcome.png), [решённая задача](docs/assets/10-tutor-solved.png), [профиль (светлая)](docs/assets/12-profile-light.png). Полный пройденный сценарий и ограничения — в [docs/TESTING.md](docs/TESTING.md).

## Что уже есть (MVP)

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

Актуальный статус и известные ограничения — в [TASKS.md](TASKS.md) и в разделе [«Честные ограничения»](#честные-ограничения).

## Быстрый старт

### Вариант A. Docker Compose (рекомендуется для production-подобного запуска)

Нужны Docker Desktop (или Docker Engine + Compose v2), Git. Android SDK для backend не требуется.

```bash
cp .env.example .env
# отредактируйте .env: сгенерируйте JWT_SECRET и при необходимости впишите DEEPSEEK_API_KEY
docker compose up --build
```

Backend: <http://localhost:8000>, Swagger: <http://localhost:8000/docs>, health: `GET /healthz`, готовность: `GET /readyz`.

При старте контейнер применяет миграции Alembic и идемпотентно загружает контент. RAG-индексация запускается отдельной командой:

```bash
docker compose exec backend python scripts/ingest_fipi.py
```

> **Проверка на этой машине:** Docker Desktop не установлен, WSL2 недоступен без прав администратора, поэтому `docker compose up` здесь **не выполнялся**; конфигурация проверена статически. Рабочий локальный запуск — вариант B.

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

> **В этой сессии ключ DeepSeek не предоставлен.** Реальный клиент покрыт тестами через mock HTTP, но live-вызовы не выполнялись (не тратим средства без согласования). Для сквозной демонстрации использован явно включаемый `AI_PROVIDER=scripted` — детерминированный не-продакшн провайдер; он не подменяет DeepSeek по умолчанию и не выдаёт себя за модель.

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
               └─ Learning engine: adaptive diagnostic, answer checker, knowledge map, planner, progress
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
│   │   │   └── planner/         # индивидуальный план
│   │   ├── workers/             # задел для фоновых задач
│   │   └── main.py
│   ├── content/                 # проверенные темы, задания, RAG-чанки, провенанс
│   ├── migrations/              # Alembic
│   ├── scripts/                 # seed, ingest_fipi, smoke_ai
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
| Backend unit/integration | `cd backend; .\.venv\Scripts\python.exe -m pytest -q` | **137 passed** |
| API E2E | `backend\.venv\Scripts\python.exe scripts\smoke_e2e.py` | **ALL PASS** (лог `data/logs/lead-smoke-final.log`) |
| Android unit (domain) | `cd android; .\gradlew.bat --no-daemon --no-watch-fs :domain:test` | **13 passed** |
| Android debug APK | `pwsh -File scripts\build_android.ps1` | **BUILD SUCCESSFUL**, `dist/Examtutor-debug.apk` (20 028 009 байт) |
| Эмулятор | AVD `examTutor` (Android 15), скриншоты в [docs/assets/](docs/assets/) | Основной сценарий пройден; см. [docs/TESTING.md](docs/TESTING.md) |
| Docker Compose | `docker compose config` / `docker compose up --build` | **не запускалось** (Docker отсутствует) |

Подробные результаты, покрытие сценариев и известные дефекты — в [docs/TESTING.md](docs/TESTING.md).

## Честные ограничения

1. **Docker Desktop не установлен** на ноутбуке; WSL2 недоступен без административных прав. `docker-compose.yml` и `Dockerfile` подготовлены, но их реальный запуск не подтверждён. Локальный E2E выполнен на PostgreSQL `pgserver`, локальном Qdrant и in-memory rate limiter — это не замена production-инфраструктуре.
2. **Ключ DeepSeek не предоставлен.** Production-клиент DeepSeek реализован по актуальной документации и проверен mock-тестами; живой ответ модели не проверялся. `AI_PROVIDER=scripted` используется только для тестов/демо и явно не является продакшн-режимом.
3. **Не все задания — официальные.** В каталоге — авторские задания в формате ОГЭ/ЕГЭ; они маркированы как ExamTutor Original. Официальные материалы ФИПИ (2027) используются в RAG и как источник требований/структуры; выдуманных заданий ФИПИ нет. Полный открытый банк ФИПИ не импортирован (см. ROADMAP).
4. **Нет live-модерации/юридической экспертизы.** Для публичного запуска нужны проверка 152-ФЗ, политика конфиденциальности, подтверждение email/восстановление пароля, пентест и red-team промптов; см. [docs/SECURITY.md](docs/SECURITY.md).
5. **MVP-упрощения:** один предмет (математика), два экзамена (ОГЭ, ЕГЭ профиль), без платежей, без родительского кабинета, без офлайн-режима и без учительских кабинетов. Они запланированы в [docs/ROADMAP.md](docs/ROADMAP.md).

## Документация

- [TASKS.md](TASKS.md) — живой план, статусы, журнал ограничений.
- [docs/PRODUCT.md](docs/PRODUCT.md) — продукт, аудитория, MVP, метрики, монетизация.
- [docs/USER_FLOWS.md](docs/USER_FLOWS.md) — пользовательские сценарии.
- [docs/ROADMAP.md](docs/ROADMAP.md) — этапы и приоритеты.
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

Проект спроектирован и реализован автономной AI-командой под руководством Tech Lead: Product Manager + UI/UX, System Architect/Backend, AI/RAG Engineer, Android Developer, Content Engineer (методист математики), DevOps/QA. Контракты (`docs/API.md`, `docs/CONTENT.md`) фиксировались до параллельной реализации; интеграция, приёмка и финальный отчёт — за Tech Lead. Ход работ и ограничения — в [TASKS.md](TASKS.md).

## Лицензии и материалы

- Код проекта — результат разработки ExamTutor MVP. Условия коммерческого использования и лицензирование определяются владельцем продукта.
- Официальные материалы ФИПИ используются с указанием источника и только в объёме, необходимом для образовательной функциональности; перед коммерческим запуском необходимо проверить условия использования и требования правообладателя.
- Сторонние библиотеки (FastAPI, SQLAlchemy, Kotlin, Compose, Hilt, Retrofit, KaTeX, fastembed, Qdrant и др.) распространяются под собственными открытыми лицензиями; их тексты доступны в соответствующих пакетах.
