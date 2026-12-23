# Runbook: локальный запуск, диагностика, восстановление

## 1. Локальный backend (Windows, без Docker)

Запуск (из корня репозитория, в отдельном фоне):
```powershell
backend\.venv\Scripts\python.exe scripts\start_backend_local.py --port 8000 --pgdata data\pgdata_lead
```
Скрипт: запускает `pgserver`-PostgreSQL на свободном localhost-порту (DSN → `data/pg_server.json`), применяет `alembic upgrade head`, запускает seed (`scripts.seed_content`), поднимает `uvicorn app.main:app --host 0.0.0.0 --port 8000`. Он также выставляет `AI_PROVIDER=scripted`, `EMBEDDING_PROVIDER=hash`, `QDRANT_URL=`, `REDIS_URL=` (in-memory), `RAG_SCORE_THRESHOLD=0.05`, если они не заданы в `.env`. Логи — в `data/logs/` (`lead-backend-start*.log`, `postgres.log`).

Проверка:
```powershell
Invoke-WebRequest http://127.0.0.1:8000/healthz -UseBasicParsing
Invoke-WebRequest http://127.0.0.1:8000/readyz  -UseBasicParsing
```
`/readyz`: `database=true` обязателен; `redis`/`qdrant` могут быть `null`/`false` в локальном режиме; `ai_configured` — настроен ли провайдер.

Остановка: Ctrl+C / `job_kill` для DSH background job. PostgreSQL может остановиться не изящно; при следующем запуске возможна WAL recovery. **Если PostgreSQL не стартует после аварийного завершения** (`could not signal for checkpoint` / `database system is starting up`):
```powershell
# убедиться, что процессы postgres/python от вашего запуска не живы
Get-Process postgres -ErrorAction SilentlyContinue | Stop-Process -Force
# dev-данные можно удалить (вНИМАНИЕ: это удалит локальные учебные данные)
Remove-Item -Recurse -Force data\pgdata_lead
# либо просто указать новый каталог:
backend\.venv\Scripts\python.exe scripts\start_backend_local.py --pgdata data\pgdata_lead2
```
Свежий каталог инициализируется заново; миграции и seed применятся автоматически.

Остановить зависший backend: найти PID python/uvicorn из job или `Get-NetTCPConnection -LocalPort 8000`; остановить только свой процесс. Не убивать чужие процессы.

## 2. RAG

- Проверка корпуса: `backend\.venv\Scripts\python.exe backend\scripts\ingest_fipi.py --dry-run --json` (из корня; либо из backend: `python -m scripts.ingest_fipi --dry-run`).
- Боевой ingest (Qdrant должен быть доступен, backend может быть остановлен): `ingest_fipi.py --recreate` с env `DATABASE_URL` из `data/pg_server.json`, `QDRANT_PATH=.qdrant_local`, `EMBEDDING_PROVIDER=hash` (локально) или `fastembed` + `HF_HUB_DISABLE_SYMLINKS=1` + `EMBEDDING_CACHE_DIR=...` (Windows).
- Дымовой поиск: `GET /api/v1/rag/search?q=...&exam_type=oge` с Bearer. Ожидается официальный чанк и URL `https://doc.fipi.ru/...`. Пустой ответ: коллекция не создана/не совпадает провайдер эмбеддингов (hash vs fastembed — векторы несовместимы; пересоздайте коллекцию тем же провайдером, что и backend).
- Fastembed не грузится на Windows: проверить `HF_HUB_DISABLE_SYMLINKS=1`, `HF_HUB_DISABLE_XET=1`; кэш модели — `data/lead-fastembed-cache` или `backend/.cache/fastembed`; модель `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`.
- Qdrant local lock: один процесс на `.qdrant_local`; не запускайте ingest одновременно с работающим backend, использующим тот же path (для ingest используйте отдельный путь либо остановите backend).

## 3. Backend: частые проблемы

| Симптом | Причина/решение |
|---|---|
| `/readyz` 503, `database=false` | PostgreSQL не запущен/неверный DSN; смотреть `data/logs/postgres.log`, `data/pg_server.json`; перезапустить на свежем pgdata |
| `alembic` ошибка подключения | Использовать env `DATABASE_URL` актуального pgserver; скрипт лаунчера подставляет его сам; вручную — из `data/pg_server.json` |
| 401 на всех запросах | Токен истёк/неверный; Android выполнит refresh; при `invalid_refresh_token` — войти заново. Проверить `JWT_SECRET` одинаков в процессах |
| 429 `rate_limited` | Лимит; подождать `Retry-After`; в production Redis, локально in-memory (сбрасывается при рестарте) |
| `/tutor` 503 `ai_not_configured` | `AI_PROVIDER=deepseek`, но ключ пуст. Для демо — `AI_PROVIDER=scripted` (только тесты/E2E); для реального — ключ в `.env` и перезапуск |
| `/tutor` 503 `ai_unavailable` | DeepSeek недоступен/таймаут/429 после повторов; проверить баланс/сеть/ключ; повторить позже |
| `/tutor` 502 `ai_invalid_response` | Модель не вернула валидный JSON после повтора; повторить/переформулировать; смотреть логи с role/problem (без содержимого) |
| RAG пуст | См. раздел 2; проверить `readyz` qdrant; local Qdrant не должен быть занят другим процессом |
| `pytest` PermissionError `.pytest_tmp`/`tmp_path` | Особенность Windows-песочницы DSH; запускать тесты с полным доступом к workspace или в обычном терминале; `pytest.ini` уже отключает cacheprovider |
| 500 | Смотреть `data/logs`/stdout backend; клиенту не отдаются детали; завести баг с request_id |

## 4. DeepSeek live-проверка

1. Получить ключ в <https://platform.deepseek.com/api_keys>, вписать в локальный `.env` (`DEEPSEEK_API_KEY=...`), не коммитить.
2. `AI_PROVIDER=deepseek`, `DEEPSEEK_MODEL=deepseek-flash`; перезапустить backend.
3. `backend\.venv\Scripts\python.exe scripts\smoke_ai.py` — один структурированный запрос, печатает usage/стоимость; ключ не печатается. Проверить `/readyz` → `ai_configured=true`.
4. Прогнать `scripts/smoke_e2e.py` (тьютор будет использовать реальную модель) и вручную 2–3 диалога: не выдаёт эталон сразу, одна подсказка, корректная математика.
5. Остановить/удалить ключ после проверки при необходимости; следить за расходом в кабинете DeepSeek и `ai_usage_logs`.

## 5. Android / эмулятор

- Запуск AVD (headless): `data/android/avd/examTutor`; env `ANDROID_EMULATOR_HOME=ANDROID_USER_HOME=data/android`, `ANDROID_AVD_HOME=data/android/avd`; `emulator.exe -avd examTutor -no-snapshot -no-audio -gpu swiftshader -no-boot-anim -no-window` в foreground DSH background job.
- Проверка: `adb devices` (может понадобиться `adb kill-server; adb start-server`), `adb shell getprop sys.boot_completed` → 1.
- Установка APK: `adb install -r dist\Examtutor-debug.apk`; запуск: `adb shell am start -n ru.examtutor.app/.MainActivity`.
- Логи приложения: `adb logcat -d | Select-String 'ru.examtutor|AndroidRuntime'` (не логировать токены в своих сообщениях).
- Приложение ходит на `http://10.0.2.2:8000/api/v1/` (debug). Если backend на другом порту/адресе: пересобрать с `-Pexamtutor.apiBaseUrl=...` или `adb reverse tcp:8000 tcp:8000` + localhost URL.
- Эмулятор не стартует: проверить ошибки `C:\Users\expro\.android` (нужны env выше), GPU (`-gpu swiftshader`), WHPX (`emulator-check accel`). Не трогать AVD `foodai`.
- Сборка: `$env:GRADLE_USER_HOME=data\gradle-home; .\gradlew.bat --no-daemon --no-watch-fs assembleDebug`. Без `--no-watch-fs` возможен native file watcher error.
- Ошибка сборки из-за прав: не писать в `C:\Users\expro\.gradle`; использовать `data/gradle-home`. APK после успешной сборки — `android/app/build/outputs/apk/debug/app-debug.apk`; копия — `dist/Examtutor-debug.apk`.

## 6. Тесты

```powershell
cd D:\Github\exam-tutor\backend
.\.venv\Scripts\python.exe -m pytest -q                 # 137 тестов (с доступом к temp)
cd ..\android
.\gradlew.bat --no-daemon --no-watch-fs testDebugUnitTest
cd ..
backend\.venv\Scripts\python.exe scripts\smoke_e2e.py   # требуется запущенный backend :8000 и RAG-коллекция
```
`scripts/smoke_e2e.py` создаёт уникального пользователя, проходит диагностику, план, тьютора (wrong→hint→explain→rewind→correct), экзаменационную попытку, RAG-поиск, refresh rotation, добирает 10+ попыток и проверяет readiness, затем удаляет аккаунт. Отчёт — stdout (строки PASS/FAIL и `RESULT: ALL PASS`); при необходимости перенаправьте вывод в `data/logs/`.

## 7. Восстановление после сбоя

1. Backend: остановить/перезапустить на свежем/существующем pgdata; миграции/seed идемпотентны; проверить `/readyz`.
2. Qdrant: `ingest_fipi.py --recreate` тем же эмбеддером; при недоступности RAG тьютор продолжает без источников.
3. Android: очистить данные приложения (`adb shell pm clear ru.examtutor.app`) при «залипшем» состоянии или удалить/переустановить APK; при ошибке refresh приложение очистит токены и вернёт на Auth.
4. Секреты: при подозрении на утечку — отозвать ключ DeepSeek, сменить JWT_SECRET/пароли БД/Redis, перевыпустить `.env`; проверить `git status`/историю на секреты.
