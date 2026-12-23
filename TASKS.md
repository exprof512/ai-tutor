# ExamTutor — план и статус

Последнее обновление: **2026-12-23**, финальная приёмка MVP. Статусы: `[x]` готово и проверено, `[~]` в работе/частично, `[ ]` не начато, `[!]` заблокировано внешним условием.

## Аудит окружения (факты)

| Компонент | Статус | Примечание |
|---|---|---|
| ОС | Windows 10.0.26300, x64, 16 логических ядер | `D:` ~150 ГБ, `C:` ~69 ГБ свободно |
| Git | 2.55.0 | проект `D:\Github\exam-tutor`; существующий `D:\Github\android-app` (FoodAI) не изменялся |
| Python | 3.12.14 (bundled DSH runtime) | venv `backend/.venv`, все зависимости установлены (fastapi, sqlalchemy, pgserver, qdrant-client, fastembed, pytest…) |
| JDK | Temurin 17.0.20.1 | AGP 8.7.3/Kotlin 2.0.21 |
| Android SDK | `C:\Android`: platform 35, build-tools 34/35; `D:\Android\sdk`: emulator 37.2.12, system image android-35 google_apis x86_64 | AVD `examTutor` (+ копия `examTutorLead`), данные в `data/android`, эмулятор работает (WHPX) |
| Gradle | 8.11.1 + кэш | восстановлен в `data/gradle-home`; сборка с `--no-watch-fs` |
| Docker / Docker Desktop | **отсутствует** `[!]` | нет прав администратора, WSL2 недоступен (`E_ACCESSDENIED`); Compose/Dockerfile созданы, статически проверены (109 checks, 0 errors), **не запускались** |
| Системный curl | не работает (`SEC_E_NO_CREDENTIALS`) | скачивания через Python urllib/pip/httpx |
| DeepSeek API key | **не предоставлен** `[!]` | production-клиент готов и покрыт mock-тестами; live-вызовы не выполнялись; E2E — `AI_PROVIDER=scripted` |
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
- [!] Live DeepSeek не проверен — нет ключа. `scripts/smoke_ai.py` готов; после ключа: `AI_PROVIDER=deepseek`, smoke, E2E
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
- [!] `docker compose up --build` не запускался — Docker отсутствует; runtime-проверка на Linux/Docker Desktop остаётся
- [x] Локальный E2E: PostgreSQL 16 (pgserver) + миграция + seed + FastAPI + Qdrant embedded + in-memory rate limit; **ALL PASS**
- [x] RAG/HTTP/ownership/refresh/delete/readiness проверены; секреты не в git; `.env` ignored; debug keystore — не секрет
- [~] Независимый security-аудит не завершён (квота провайдера); ручные проверки + тесты guard’ов/allowlist/ownership; rate-limit 429, 413, SQLi, fuzz — не прогонялись отдельно (см. TESTING §7)
- [x] Git-коммит(ы) финального состояния; TASKS/README/TESTING обновлены

## Известные ограничения (честно)

1. **Docker Desktop отсутствует**, WSL2 недоступен без прав администратора. Compose/Dockerfile статически проверены; runtime не подтверждён. Локальный E2E — pgserver + embedded Qdrant + hash embeddings + scripted AI, не production.
2. **Нет DEEPSEEK_API_KEY**: live-вызовы DeepSeek не выполнялись; mock-тесты пройдены. Нужно вписать ключ в локальный `.env`, перезапустить backend, прогнать `scripts/smoke_ai.py` и `scripts/smoke_e2e.py` с `AI_PROVIDER=deepseek`.
3. **RAG**: 52 чанка из официальных документов ФИПИ 2027; 0 официальных заданий в каталоге (только 30 авторских, явно маркированных); не весь открытый банк; условия/формулы заданий не индексируются; 20 чанков — редакционные заголовки. Реальный fastembed проверен на отдельном retrieval-тесте; локальная коллекция — hash.
4. **Независимые аудиторы** (security, Android QA) остановлены лимитом квоты провайдера; их отчёты отсутствуют. Ручная приёмка и 137+13 тестов выполнены; пробелы перечислены в TESTING §7.
5. **Не проверено на эмуляторе**: экзаменационный режим в TaskScreen, logout/delete через UI, редактирование имени/цели, поворот/process death, TalkBack, release APK. API-пути и код реализованы.
6. **После последних правок** (strengths fallback, scripted success text, source dedupe, Progress wording): pytest 137 passed; APK пересобран и переустановлен; backend-процесс, запущенный для UI-демо, был старше правок strengths/scripted и не перезапускался; скриншоты результата/решённой задачи отражают состояние до этих косметических правок. Для применения backend-правок — перезапуск `start_backend_local.py`.
7. **Правовая/возрастная экспертиза**, политика ПДн, подтверждение email, сброс пароля, 2FA, мониторинг/бэкапы/CI — не входили в объём MVP; см. ROADMAP/SECURITY.
8. **Артефакты вне git**: `data/` (логи, pgdata, кэш модели, скриншоты-черновики), `.venv`, `data/gradle-home`; это локальная среда. В git — код, контент, документация, `dist/Examtutor-debug.apk`, `docs/assets`.

## Следующие шаги (для следующей сессии)

1. Вписать `DEEPSEEK_API_KEY` в локальный `.env` → `AI_PROVIDER=deepseek` → перезапустить backend → `scripts/smoke_ai.py` → E2E с реальной моделью; выборочная педагогическая приёмка и red-team.
2. Установить Docker Desktop/WSL2 (с подтверждением пользователя) или перенести на Linux-хост; `docker compose up --build`; проверить healthchecks/ingest fastembed/volume persistence.
3. Довести UI-приёмку: экзаменационный режим, logout/delete, редактирование, тёмная тема тьютора, process death, TalkBack; release-подпись.
4. Добавить pytest для HTTP/auth/ownership/rate-limit/413/каскада удаления; CI (backend + Android unit + smoke).
5. Расширить банк заданий и RAG (недостающие позиции ЕГЭ 2/9/11/13; больше тем), независимая предметная проверка.
6. Юридическая проверка 152-ФЗ/несовершеннолетних, политика ПДн, email-верификация/сброс пароля, мониторинг/бэкапы.
