# Рабочее окружение и аудит

Дата аудита: 2026-12-23. Проект: `D:\Github\exam-tutor` (Windows). Существующий `D:\Github\android-app` (FoodAI) не изменялся.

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
| Docker / Docker Desktop | **отсутствует** | Установка требует прав администратора; WSL2 недоступен (`E_ACCESSDENIED`). Compose/Dockerfile созданы и статически проверены; `docker compose up` не запускался |
| Системный `curl.exe` | не работает: `schannel SEC_E_NO_CREDENTIALS` | Скачивания/проверки выполнялись через Python urllib/pip/httpx |
| Node.js | 24.22.3 (bundled) | Для Android не требовался |
| DeepSeek API key | **не предоставлен** | В `.env` пусто; production-клиент написан по актуальной документации; live-вызовы не выполнялись; E2E — `AI_PROVIDER=scripted` |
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

## 5. Что не установлено и почему

- **Docker Desktop / WSL2** — требуются права администратора/перезагрузка; не устанавливались без подтверждения. Compose-стек описан и статически валидирован; для production нужен Linux/Docker Desktop.
- **DeepSeek API key** — не предоставлен; не запрашивался в чате, не хранится в репозитории. Инструкция — README/AI.md; после добавления ключа в локальный `.env` — `scripts/smoke_ai.py` и E2E с `AI_PROVIDER=deepseek`.
- **Android Studio** — не требовалась: сборка/установка выполняются Gradle wrapper + adb; IDE можно открыть `android/` при наличии.
- **Node/pnpm** — не требуются для MVP; доступны в DSH runtime.

## 6. Безопасность окружения

- Реальные секреты не коммитились; `.env` в `.gitignore`; `.env.example` без секретов. Локальный `.env` содержит только dev-значения подписи (не production) и пустой ключ DeepSeek.
- Внешние данные не передавались, кроме официальных файлов ФИПИ (скачаны через HTTPS) и модели эмбеддингов с HuggingFace. DeepSeek live не вызывался.
- Чужие проекты/файлы (`D:\Github\android-app`, AVD `foodai`) не изменялись. Восстановление ACL — см. `D:\acl-recovery-examtutor\` (backup + rollback-команда).
