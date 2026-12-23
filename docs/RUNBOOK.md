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

> **Статус 2026-12-23:** ключ предоставлен; smoke выполнен успешно (`deepseek-flash`, evaluator, 2335 токенов, ≈$0.0007743, 1.239 с; лог `data/logs/deepseek-live-smoke.log`). Полный live E2E с тьютором/верификацией — см. TESTING §9.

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

## 8. Расширение 1.1: запуск, админка, seed

```powershell
cd D:\Github\exam-tutor\backend
.\.venv\Scripts\python.exe -m alembic upgrade head            # 0001 + 0002
.\.venv\Scripts\python.exe -m scripts.seed_content            # + hooks: plans/skills/rules/admin
# отдельно (при необходимости):
.\.venv\Scripts\python.exe -m scripts.seed_billing
.\.venv\Scripts\python.exe scripts\seed_admin.py
.\.venv\Scripts\python.exe -m scripts.billing_reconcile
```

- **Админка:** <http://127.0.0.1:8000/admin/>. Админ создаётся только при `ADMIN_EMAIL` + `ADMIN_PASSWORD` (≥10 символов); без env — предупреждение, входа нет. Пароль/хеш не логируются.
- **Нет админа / не пускает:** проверить env и лог seed; перезапустить `seed_admin.py`; проверить, что `ADMIN_EMAIL` не пуст и пароль ≥10; войти с теми же кредами. `401` — неверный пароль/токен; `403` — неактивный админ/неверный тип токена. Студенческий JWT в `/admin` не работает — это ожидаемо.
- **`/admin` 404:** проверить `admin_web_router`/mount, миграцию, что SPA-файлы есть в `backend/admin_web/`; `/admin` должен редиректить на `/admin/`.
- **Права ролей:** в 1.1 роль хранится в JWT, но детальные проверки по эндпоинтам могут отсутствовать — не считать, что `support` ограничен; см. ADMIN_PANEL §2 / SECURITY §12.3.
- **`seed_billing` не меняет существующие планы** (правки админки сохраняются); если нужно вернуть дефолты — вручную/через админку, с бэкапом. Цены по умолчанию `null` (placeholder) — это не ошибка.
- **Демо-подписка:** `BILLING_PROVIDER=mock`; checkout PRO/FAMILY в приложении/через API активирует mock-подписку (без денег). После рестарта/времени — `billing_reconcile`. **Не включать mock в production.**
- **Сверка подписок:** `python -m scripts.billing_reconcile` (cwd `backend/`), флаги `--no-mock-renew`, `--now ...`; или `POST /admin/billing/reconcile`. Смотреть `billing_events`, `subscriptions`, `payments`, `user_entitlements`.

## 9. Расширение 1.1: диагностика проблем

| Симптом | Причина/решение |
|---|---|
| `402 quota_exceeded` у ученика | Лимит тарифа (AI-сообщения/диагностики/попытки). Проверить `GET /billing/subscription` (usage), effective plan, `usage_counters`, дату сброса; апгрейд/ожидание. Это не ошибка сервера |
| `402 cost_limit_reached` | Исчерпан `ai_cost_per_day_usd` плана (cost guard). Проверить `ai_usage_logs`, план; не отключать глобально; дождаться сброса/апгрейд. Глобальный `AI_DAILY_COST_LIMIT_USD` в коде не подтверждён — см. BILLING |
| `402 history_expired` / `history_limited=true` | История глубже `history_days` тарифа; это ограничение тарифа, не потеря данных. Проверить план/дату |
| `403 permission_denied` у родителя | Нет разрешения (`parental_permissions`) или `share_history=false`; проверить связь/разрешения в БД/`family_link_events` |
| Родитель не видит ребёнка (404) | Связь не `active`/отозвана/чужой id/не подтверждена учеником; проверить `parent_student_links.status`, события. Это ожидаемое сокрытие существования |
| Ученик не видит запрос родителя | Запрос не создан/не на его email/статус; проверить `pending_student`, уведомления; повторить запрос |
| Не создаётся тикет/жалоба (409) | Дубликат в окне — в `details` номер существующего; проверить «Мои обращения» |
| 429 в поддержке | Дневной лимит (feedback 10 / reviews 5 / tickets 10 / AI-reports 5); `Retry-After`; не обходить сменой аккаунта |
| Вложение не загружается | Тип (PNG/JPEG/WebP/PDF), размер ≤5 МБ, ≤3 на сообщение, права; проверить `UPLOAD_DIR`, volume `uploads`, место на диске, права на каталог |
| Вложение 404 у владельца | Файл не в `UPLOAD_DIR`/volume потерян/неверный `storage_key`; проверить volume/бэкап; не отдавать файл напрямую |
| AI-жалоба не видна админу | Проверить `ai_error_reports`, связанный тикет, `ai_quality_events`, фильтры админки |
| `503 billing_not_configured` | `BILLING_PROVIDER=google_play`, но нет/невалиден service account; для локальной демо — `mock`; Play — 1.2 |
| Webhook Google Play 401/403 | Неверный/отсутствует `?token=`/`GOOGLE_PLAY_WEBHOOK_SECRET`; секрет не логировать; проверить прокси/URL-кодирование; constant-time |
| Webhook приходит, но подписка не меняется | Дубликат `provider_event_id` (идемпотентность), неизвестное событие, verify ещё не был; смотреть `billing_events`; `restore`/`reconcile` |
| Mock-подписка не продлилась | `cancel_at_period_end=true`/`auto_renew=false`/период не истёк; запустить `billing_reconcile`; проверить `--now` |
| Effective plan не тот | Несколько родителей/связей/подписок: проверить active-связи и статусы; пересчёт по запросу; `user_entitlements` — история, не истина |
| `needs_review` в верификации | Конфликт reference vs SymPy/правило; открыть админку → «Проверка ответов», проверить задание/правило/эталон, принять решение `POST .../review`; не скрывать конфликт |
| `verification_conflict`/`evaluator_conflict` в quality events | Разобрать: устаревший эталон/правило, ошибка AI, формат; исправить контент/правило (с аудитом), перепроверить тесты; при необходимости manual review |
| Неверный ответ помечен «Проверено программно» | Проверить правило/`expected`/`config`/`allowed_forms`, подстановку/ОДЗ; остановить правило (`is_active=false`) до исправления; не отключать проверку молча |
| Тесты/сид падают на Windows | `pytest` — см. §6 (полный доступ к temp); seed — из `backend/`; проверять `DATABASE_URL`/pgserver; `0002` — на свежей БД |

## 10. Расширение 1.1: бэкап, восстановление, инциденты

1. **Бэкап:** PostgreSQL (`pg_dump`/volume snapshot) + volume `uploads` (вложения) + `.env`/секреты (в защищённом месте, не в git). Qdrant — производный (переиндексация); Redis — эфемерный. Проверять восстановление на копии (1.2 — регулярное учение).
2. **Восстановление:** поднять Postgres (или pgserver) на восстановленном дампе → `alembic upgrade head` (если нужно) → `seed_content` (идемпотентно) → вернуть `uploads` → запустить backend → проверить `/readyz`, вход, историю/тикеты, подписки. Не запускать `seed` с пустыми env поверх рабочей БД без необходимости.
3. **Удаление аккаунта:** каскад в БД; проверить, что файлы вложений удалены (в 1.1 — отдельная процедура; иначе остаточные файлы); бэкапы/логи — по retention 1.2.
4. **Инцидент с секретами:** отозвать DeepSeek-ключ, Play service account, сменить `GOOGLE_PLAY_WEBHOOK_SECRET`, `ADMIN_PASSWORD`, `JWT_SECRET` (инвалидирует сессии), пароли БД/Redis; проверить логи/`git status` на утечку; уведомить по регламенту (1.2).
5. **Инцидент с AI-ответом/утечкой эталона:** зафиксировать `ai_quality_events`/жалобу, отключить проблемное правило/промпт (версия), проверить затронутые сессии, уведомить lead; не удалять свидетельства.
6. **Утечка ПДн/вложений:** ограничить доступ, проверить `support_attachments`/логи/экспорты, оценить уведомление субъектов/регулятора (юрист, 1.2).
7. **Админ-доступ:** при подозрении — деактивировать `admin_users.is_active`, сменить пароль, перевыпустить JWT_SECRET (отзывает все токены, включая пользовательские), проверить `admin_audit_logs`.
8. **Остановка/перезапуск:** backend stateless; миграции — один раз; `reconcile` — не параллельно в нескольких инстансах (1.2 — воркер/блокировка).
