# Рабочее окружение и аудит

Дата аудита: 2026-12-23. Проект: `D:\Github\exam-tutor` (Windows). Существующий `D:\Github\android-app` (FoodAI) не изменялся. **Обновление 2026-12-23 (расширение 1.1):** Docker Desktop установлен, ключ DeepSeek предоставлен и проверен live smoke; строки таблицы ниже отмечены «обновлено».

## 1. Факты аудита

| Компонент | Состояние | Комментарий |
|---|---|---|
| ОС | Windows 10.0.26300, x64, 16 логических ядер | Ресурсы: `D:` ~150 ГБ свободно, `C:` ~69 ГБ; RAM достаточно для Gradle+эмулятора |
| Git | 2.55.0 | `git init` в проекте; локальный identity `ExamTutor Team <team@examtutor.local>` |
| Python | 3.12.14 (bundled DSH runtime) | `backend/.venv` создан; зависимости из `requirements.txt` установлены, включая fastembed, qdrant-client, pgserver, pytest |
| JDK | Temurin 17.0.20.1 | `JAVA_HOME` задан; подходит для AGP 8.7.3/Kotlin 2.0.21 |
| Android SDK | `C:\Android`: platform 35, build-tools 34/35, platform-tools; `D:\Android\sdk`: emulator 37.2.12, system image android-35 google_apis x86_64 | `local.properties` → `sdk.dir=C:\Android`; AVD data — в `data/android/avd` |
| Android Emulator | WHPX acceleration доступна; AVD `examTutor` (Pixel 6, 1080×2400, Android 15) | Headless-запуск работает: `-no-window -gpu swiftshader`; GUI-окно тоже возможно при обычном рабочем столе |
| Gradle | 8.11.1 distribution + кэш AGP/Kotlin/Compose/Hilt/Retrofit | Восстановлен в `data/gradle-home` (1.45 ГБ) из `C:\Users\expro\.gradle`, т.к. домашний каталог недоступен на запись |
| Docker / Docker Desktop | **установлен** (обновлено) | Docker 29.10.2, Compose 5.8.1; Docker Desktop запущен. На момент MVP отсутствовал. `docker compose up --build -d` для v2 — **финальная проверка lead** (TESTING §9) |
| Системный `curl.exe` | не работает: `schannel SEC_E_NO_CREDENTIALS` | Скачивания/проверки выполнялись через Python urllib/pip/httpx |
| Node.js | 24.22.3 (bundled) | Для Android не требовался |
| DeepSeek API key | **предоставлен, live smoke выполнен** (обновлено) | `deepseek-flash`, evaluator, 2335 токенов, ≈$0.0007743, 1.239 с (`data/logs/deepseek-live-smoke.log`); на момент MVP ключа не было. Полный live E2E v2 — TESTING §9 |
| Права | не администратор | Опасные/системные установки не выполнялись; ACL рабочей папки исправлена с одобрения пользователя |

### Исправленные проблемы окружения

1. **ACL `D:\Github`**: запись была запрещена (Win32 error 5). По одобрению запущен диагностический скрипт DSH, выдана FullControl текущему пользователю, backup/rollback — `D:\acl-recovery-examtutor`. Файлы/владелец не менялись.
2. **Домашние каталоги недоступны на запись из песочницы**: `C:\Users\expro\.android` и `.gradle` read-only. Решение: `ANDROID_EMULATOR_HOME/ANDROID_USER_HOME/ANDROID_AVD_HOME` → `data/android`, AVD создан в `data/android/avd`; `GRADLE_USER_HOME` → `data/gradle-home` (копия кэша). `C:\Users\expro\.android` не изменялся.
3. **Эмулятор**: `-gpu swiftshader_indirect` падал (`Failed to load opengl32sw`); рабочий режим — `-gpu swiftshader -no-window` (или окно). Процесс должен жить в foreground DSH background job; `Start-Process` не подходит.
4. **Gradle file watcher**: `Couldn't open current thread, error = 5` → запускать с `--no-watch-fs`; иначе сборка может падать/зависать.
5. **HuggingFace на Windows**: symlink-probe падает с PermissionError; решение — `HF_HUB_DISABLE_SYMLINKS=1` (и `HF_HUB_DISABLE_XET=1`). Модель `Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q` скачана в `data/lead-fastembed-cache`; проверено: load 1.4 c, семантический retrieval (дискриминант 0.74 vs вероятность 0.29 vs трапеция 0.45). В Docker/Linux этой проблемы нет.
6. **PostgreSQL локально**: `pgserver`/`pg_ctl` в песочнице падали (lock/stop signal); `scripts/start_backend_local.py` запускает `pgserver`-бинарник `postgres.exe` напрямую на свободном localhost-порту. Старый `data/pgdata` после жёсткого прерывания мог застрять в WAL recovery (`could not signal for checkpoint: Operation not permitted`); рабочий запуск выполнен на свежем `data/pgdata_lead`. Если локальный PostgreSQL не стартует после аварийного завершения — удалите `data/pgdata*` (это dev-данные) или укажите новый `--pgdata`.
7. **pytest temp**: в ограниченной Windows-песочнице каталоги, создаваемые pytest, становятся недоступны для очистки; финальный прогон сделан с полным доступом к workspace. В `backend/pytest.ini` отключён cacheprovider и задан `.pytest_tmp`; в обычном окружении команда `pytest` работает без особенностей.

## 2. Что установлено/создано

- Python venv: `backend/.venv` (fastapi, uvicorn, SQLAlchemy, asyncpg, alembic, pydantic v2, pydantic-settings, pyjwt, pwdlib[argon2], httpx, redis, qdrant-client, fastembed, pgserver, pytest, pytest-asyncio, aiosqlite).
- AVD `examTutor` и копия `examTutorLead` (для параллельного теста): `data/android/avd`; чужой `foodai` не изменялся.
- Gradle home: `data/gradle-home`; wrapper 8.11.1; локальный кэш зависимостей.
- Модель эмбеддингов: `data/lead-fastembed-cache` (~268 МБ) + `.models/` в backend (тестовые артефакты).
- Локальный `.env` (gitignored): `AI_PROVIDER=scripted`, `DEEPSEEK_API_KEY=` пусто, `EMBEDDING_PROVIDER=hash`, `DATABASE_URL` переопределяется лаунчером, `QDRANT_URL=`, `QDRANT_PATH=.qdrant_local`, `REDIS_URL=` (in-memory), `RAG_SCORE_THRESHOLD=0.05`.
- `.env.example` — production-подобные безопасные placeholder'ы (`AI_PROVIDER=deepseek`, `EMBEDDING_PROVIDER=fastembed`, `EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`).
- **Расширение 1.1 (env; имена сверены с `.env.example` на 2026-12-23):** `BILLING_PROVIDER=mock` (локально; `google_play` — только с реальным Play), `ADMIN_EMAIL`/`ADMIN_PASSWORD`/`ADMIN_NAME` (seed админа; без них не создаётся), `GOOGLE_PLAY_PACKAGE_NAME`/`GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`/`GOOGLE_PLAY_WEBHOOK_SECRET` (пусто/placeholder до 1.2), `VERIFIER_PROVIDER`/`VERIFIER_MODEL` (пусто = без AI-ревью), `UPLOAD_DIR` (локально `data/uploads`, compose `/app/data/uploads`). `AI_DAILY_COST_LIMIT_USD` в `.env.example`/коде на момент проверки **не найден** — в контракте/плане; фактически действует per-plan `ai_cost_per_day_usd` (см. BILLING/ECONOMICS).
- **Новые скрипты:** `backend/scripts/seed_billing.py`, `seed_admin.py`, `seed_skills.py`, `seed_verification_rules.py`, `billing_reconcile.py`; hooks в `app/db/seed.py` (billing/skills/verification/admin; отсутствующие модули не роняют seed).
- **Лимит тела:** `.env.example`/`.env` для v2 — `MAX_BODY_BYTES=8388608` (8 МиБ; нужно для вложений ≤5 МБ). Дефолт `config.py` — 1 МиБ; если env не задан, загрузка 5 МБ упадёт с 413. Комментарий в `.env.example` всё ещё говорит «1 МиБ» — сверить/поправить.

## 3. Запуск на этой машине

```powershell
# Бэкенд (PostgreSQL через pgserver + миграции + seed + uvicorn :8000)
cd D:\Github\exam-tutor
backend\.venv\Scripts\python.exe scripts\start_backend_local.py --port 8000 --pgdata data\pgdata_lead
# в отдельном терминале/фоне; /readyz должен вернуть status=ready

# Эмулятор (если ещё не запущен; занимает порт 5554)
pwsh -File scripts\run_emulator.ps1            # см. актуальные параметры скрипта; headless — -NoWindow
# или вручную с env ANDROID_EMULATOR_HOME/ANDROID_AVD_HOME=data/android:
#   D:\Android\sdk\emulator\emulator.exe -avd examTutor -no-snapshot -no-audio -gpu swiftshader -no-boot-anim -no-window

# Сборка APK
$env:GRADLE_USER_HOME="D:\Github\exam-tutor\data\gradle-home"
$env:ANDROID_HOME="C:\Android"; $env:ANDROID_SDK_ROOT="C:\Android"
cd android
.\gradlew.bat --no-daemon --no-watch-fs assembleDebug

# Установка
D:\Android\sdk\platform-tools\adb.exe install -r D:\Github\exam-tutor\dist\Examtutor-debug.apk
```

Backend default bind `0.0.0.0:8000`; эмулятор обращается к `10.0.2.2:8000` — это хост. Android debug network config разрешает cleartext только для `10.0.2.2`/localhost.

### Расширение 1.1: запуск и проверка

```powershell
# из backend/: миграции и seed (content + plans + skills + rules + admin из env)
cd D:\Github\exam-tutor\backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m scripts.seed_content
# при необходимости отдельно:
.\.venv\Scripts\python.exe -m scripts.seed_billing
.\.venv\Scripts\python.exe scripts\seed_admin.py       # только если заданы ADMIN_EMAIL/ADMIN_PASSWORD
# сверка mock-подписок:
.\.venv\Scripts\python.exe -m scripts.billing_reconcile

# админка после запуска backend: http://127.0.0.1:8000/admin/
# live smoke DeepSeek (ключ в .env, AI_PROVIDER=deepseek):
.\.venv\Scripts\python.exe scripts\smoke_ai.py
```

Локальный `.env` (gitignored) для расширения: `BILLING_PROVIDER=mock`, `ADMIN_EMAIL`/`ADMIN_PASSWORD`/`ADMIN_NAME` — dev-креды (не production, не из `.env.example`), `VERIFIER_PROVIDER=`/`VERIFIER_MODEL=` пусто (AI-ревью выключено), `UPLOAD_DIR=data/uploads`. Для Docker-подобного запуска есть `.env.docker.example` (без секретов). Команды и ограничения — [RUNBOOK.md](RUNBOOK.md) §8–9, [DEPLOYMENT.md](DEPLOYMENT.md).

## 4. Проверка

| Проверка | Результат |
|---|---|
| PostgreSQL 16 через pgserver, Alembic `0001_initial` | Успешно: 22 таблицы; миграция применена |
| Seed | 1 предмет, 2 экзамена, 15 тем, 30 заданий, 30 эталонов/источников, 6 RAG-доков, 52 чанка |
| FastAPI `/readyz` | `{"status":"ready","checks":{"database":true,...}}` |
| RAG `/rag/search` | Возвращает официальный чанк (235 минут) с `https://doc.fipi.ru/...` |
| pytest | 137 passed (с полным доступом к temp; см. TESTING) |
| HTTP E2E | `scripts/smoke_e2e.py` — см. TESTING |
| Android Gradle | Сборка debug APK — см. TESTING (требует `--no-watch-fs`, `GRADLE_USER_HOME`) |
| Docker | **не проверено** — Docker отсутствует |
| Docker (обновлено) | Docker 29.10.2 / Compose 5.8.1 установлены; `docker compose up --build -d` для v2 — **финальная проверка lead** (TESTING §9) |
| Live DeepSeek | **smoke OK**: `deepseek-flash`, evaluator, 2335 токенов, ≈$0.0007743, 1.239 с (`data/logs/deepseek-live-smoke.log`); полный live E2E — TESTING §9 |
| Расширение 1.1 (migration/seed/tests) | **в работе**; фактические счётчики/статусы — TESTING §9; `0002_extension_v2` создаёт 30 таблиц (22+30=52) |

## 5. Что не установлено / что изменилось

- **Docker Desktop / WSL2** — на момент MVP отсутствовали; **обновлено:** Docker Desktop установлен (29.10.2), CLI доступен по `C:\Users\expro\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe` (в PATH текущей сессии может отсутствовать). Compose-прогон v2 — финальная проверка lead.
- **DeepSeek API key** — на момент MVP не был предоставлен; **обновлено:** ключ есть, live smoke выполнен. Ключ не хранится в репозитории/APK; в `.env` (gitignored). Полный live E2E — TESTING §9.
- **Android Studio** — не требовалась: сборка/установка выполняются Gradle wrapper + adb; IDE можно открыть `android/` при наличии.
- **Node/pnpm** — не требуются для MVP; доступны в DSH runtime.
- **Не установлено/не сделано для 1.2:** Play Console/service account, TLS-домен, secret manager, CI, мониторинг, внешний юрист/DPO.

## 6. Безопасность окружения

- Реальные секреты не коммитились; `.env` в `.gitignore`; `.env.example`/`.env.docker.example` без реальных секретов. Локальный `.env` содержит dev-креды админа, live-ключ DeepSeek (не коммитить/не печатать) и dev-значения подписи.
- Внешние данные: официальные файлы ФИПИ (HTTPS), модель эмбеддингов HuggingFace, DeepSeek API (live smoke — один запрос; учебный контекст, без email/имени). Play/service account не использовались.
- Чужие проекты/файлы (`D:\Github\android-app`, AVD `foodai`) не изменялись. Восстановление ACL — см. `D:\acl-recovery-examtutor\` (backup + rollback-команда).
