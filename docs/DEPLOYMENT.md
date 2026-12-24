# Развёртывание

> **Release 1.0 (2026-12-24): актуальные инструкции — в отдельных документах.**
> Ниже сохранена история развёртывания MVP/v2; часть команд устарела (например, mock-биллинг и
> `billing_reconcile` в 1.0 отключены; актуальны бесплатный режим `BILLING_ENABLED=false` и
> миграции до `0003_attempt_reasoning`). Используйте:
>
> - **Production (ВМ + nginx + HTTPS + домен):** [`PRODUCTION_OPS.md`](PRODUCTION_OPS.md) и
>   [`DOMAIN_SETUP.md`](DOMAIN_SETUP.md); файлы `docker-compose.prod.yml`,
>   `.env.production.example`, `infrastructure/nginx/`, `scripts/release/`.
> - **Staging на текущей ВМ в РФ (HTTP, IP):** [`RF_VM_DEPLOYMENT.md`](RF_VM_DEPLOYMENT.md)
>   (`194.226.121.192`, `/opt/exam-tutor`; `APP_ENV=staging`, fastembed RAG, `BILLING_ENABLED=false`,
>   backup/restore/cron/ufw/fail2ban; version 1.0.0). Это **не** production: без TLS/домена/юр.
>   готовности. Прежняя ВМ `185.37.228.128` очищена — [`VM_DEPLOYMENT.md`](VM_DEPLOYMENT.md)
>   исторический.
> - **Android:** [`STORE_PUBLICATION.md`](STORE_PUBLICATION.md) — staging APK (debug-подпись,
>   внутренний тест), release APK/AAB без подписи/URL (заблокированы до release-ключа и домена);
>   единый `API_BASE_URL` (`-Pexamtutor.apiBaseUrl=https://<домен>/api/v1/`).
> - **Честные ограничения/блокеры:** [`KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md),
>   [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md), [`PRIVACY_DATA_MAP.md`](PRIVACY_DATA_MAP.md).
> - **Секреты:** `.env`, `.env.docker`, `.env.production`, release-keystore — никогда в git;
>   production-значения создаются владельцем, не использовать CHANGE_ME/примеры.
> - **Платежи:** в Release 1.0 полностью отключены (`BILLING_ENABLED=false`); не запускать
>   `billing_reconcile` и mock-checkout; `/api/v1/billing/*` → 403 `billing_disabled`.
> - **Порты:** в production наружу только nginx 80/443; Postgres/Redis/Qdrant/backend не
>   публикуются. На текущем staging Postgres/Qdrant остаются на `127.0.0.1`, backend :80 — только
>   для внутреннего теста.


## 1. Docker Compose (рекомендуемый production-подобный путь)

Требования: Docker Engine/Desktop с Compose v2, 2+ ГБ RAM, доступ в интернет при сборке/первом ingest (pip-пакеты, модель эмбеддингов), домен + TLS-терминация для реального использования.

```bash
cp .env.example .env
# 1) сгенерировать JWT_SECRET и SECRET_KEY (>=32 байт)
# 2) задать POSTGRES_PASSWORD, REDIS_PASSWORD (URL-safe), QDRANT_API_KEY (по желанию)
# 3) DEEPSEEK_API_KEY=<ключ>; AI_PROVIDER=deepseek; EMBEDDING_PROVIDER=fastembed
# 4) расширение 1.1: BILLING_PROVIDER=mock (local/demo) | google_play;
#    ADMIN_EMAIL/ADMIN_PASSWORD/ADMIN_NAME (админ создаётся seed'ом);
#    GOOGLE_PLAY_* (пусто до 1.2); VERIFIER_PROVIDER/VERIFIER_MODEL (пусто = без AI-ревью);
#    UPLOAD_DIR (в compose — /app/data/uploads, volume uploads)
docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8000/readyz
docker compose exec backend python scripts/ingest_fipi.py     # один раз / после обновления RAG
docker compose exec backend python -m scripts.billing_reconcile   # сверка/продление mock-подписок (или POST /admin/billing/reconcile)
```

Сервисы: `backend` (uvicorn :8000, миграции + seed в entrypoint), `postgres:16-alpine` (volume `pgdata`, healthcheck), `redis:7-alpine` (AOF, volume `redisdata`, requirepass), `qdrant/qdrant:latest` (volume `qdrant_storage`, опциональный API key), volume `uploads` (`/app/data/uploads` — вложения поддержки вне webroot). Backend стартует после healthy-зависимостей; `modelcache` хранит fastembed/модель. Наружу опубликованы `backend:8000` (настраивается `BACKEND_BIND`), `127.0.0.1:5432` и `127.0.0.1:6333`; Redis не публикуется. Админка — <http://localhost:8000/admin/> (в production — только за TLS/VPN/allowlist).

Переменные: см. `.env.example` (полный список с комментариями). Compose пересобирает `DATABASE_URL`, `REDIS_URL`, `QDRANT_URL` под имена сервисов. `SEED_ON_STARTUP=true` — идемпотентно; `INGEST_RAG_ON_STARTUP=false` по умолчанию (модель/сеть, лучше отдельным шагом). `RUN_MIGRATIONS=true` — `alembic upgrade head` в entrypoint.

**Статус проверки (обновлено 2026-12-23):** Docker Desktop установлен (Docker 29.10.2, Compose 5.8.1); `docker compose up --build -d` для расширения 1.1 — **финальная проверка lead**, результаты — [`TESTING.md`](TESTING.md) §9. На момент приёмки MVP Docker отсутствовал, и compose проверялся только статически (`scripts/validate_infra.py`: 109 checks, 0 ошибок, 3 предупреждения). При первом запуске на целевом хосте убедиться, что healthcheck Qdrant (`bash /dev/tcp`) поддерживается образом, и при необходимости заменить на curl-сайдкар/официальный healthcheck.

### Расширение 1.1: env, admin, uploads

| Переменная | Назначение | Значение по умолчанию / примечание |
|---|---|---|
| `BILLING_PROVIDER` | Провайдер платежей | `mock` локально; `google_play` — только с реальным Play/service account (1.2) |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `ADMIN_NAME` | Seed администратора | Пусто → админ не создаётся (предупреждение); пароль ≥10 символов, не из `.env.example`; `.env` gitignored |
| `GOOGLE_PLAY_PACKAGE_NAME` | Package name приложения | `ru.examtutor.app` (сверить с applicationId) |
| `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` | JSON service account или путь к файлу | Пусто → `503 billing_not_configured`; **не коммитить**, не логировать |
| `GOOGLE_PLAY_WEBHOOK_SECRET` | Секрет RTDN webhook | Случайный ≥32 байта; пусто/placeholder → webhook не работает; constant-time |
| `VERIFIER_PROVIDER`, `VERIFIER_MODEL` | Независимый AI-верификатор | Пусто → AI-ревью не вызывается (честный fallback); same-model → `independent=false`/≤0.55 |
| `UPLOAD_DIR` | Каталог вложений | Локально `data/uploads` (относительно `backend/`); compose — `/app/data/uploads` (volume `uploads`); вне webroot |
| `MAX_BODY_BYTES` | Лимит тела запроса | Для v2 — `8388608` (8 МиБ) в `.env`/`.env.example`, чтобы принимать вложения ≤5 МБ; дефолт кода — 1 МиБ (проверить env) |
| `AI_DAILY_COST_LIMIT_USD` | Глобальный предохранитель стоимости AI | **В коде на 2026-12-23 не найден** — в контракте/плане; фактически действует per-plan `limits.ai_cost_per_day_usd`. Добавить/сверить до production |
| `GOOGLE_PLAY_*` прочие | — | См. `backend/app/services/billing/providers/google_play.py`, `.env.example` |

- **Админ:** создаётся идемпотентным `seed_admin` (входит в общий seed) из env; `GET /admin` → SPA; креды — только в env/менеджере секретов; после первого входа сменить пароль; 2FA — 1.2.
- **uploads:** volume обязателен (иначе файлы теряются при пересоздании контейнера); бэкапить вместе с БД; не монтировать в webroot; учитывать при удалении аккаунта (файлы) — 1.2.
- **Reconcile:** `python -m scripts.billing_reconcile` (cwd `backend/`) или `POST /admin/billing/reconcile`; вызывается при старте/по расписанию (расписание — 1.2; multi-instance без блокировки — риск).
- **Cookies/CORS:** админка same-origin; CORS — явный список; JWT в `sessionStorage`; CSP/security headers — проверить в SPA.
- **Секреты:** DeepSeek, Play service account, webhook secret, admin-пароль, JWT — только env/secret manager; `.env.example`/`.env.docker.example` — placeholders; проверить `git grep` перед коммитом.

### Production-замечания

- Поставить TLS reverse proxy (nginx/traefik/Caddy) перед backend; не публиковать Postgres/Qdrant наружу; `BACKEND_BIND=127.0.0.1` за прокси.
- Секреты — в Docker secrets/secret manager; не коммитить `.env`. Ротировать JWT_SECRET (инвалидирует сессии), пароли БД/Redis, ключ DeepSeek.
- `APP_ENV=production` требует надёжный JWT_SECRET; CORS — явный список. Не оставлять `AI_PROVIDER=scripted` и `EMBEDDING_PROVIDER=hash`.
- Бэкапы: `pg_dump`/volume snapshot Postgres по расписанию; проверять восстановление. Qdrant/Redis — производные/эфемерные (Redis — лимитер), но снапшоты Qdrant полезны. Модель можно перекачать.
- Логи — в stdout (Docker logging driver), без промптов/секретов; настроить retention. `GET /readyz` — для оркестратора; `/healthz` — liveness.
- Лимиты ресурсов/реплики: backend stateless; несколько реплик требуют Redis rate limiting и внешних Postgres/Qdrant; миграции запускать один раз (job/entrypoint с блокировкой).
- До публичного запуска: юридическая проверка 152-ФЗ/несовершеннолетних, политика ПДн, подтверждение email/сброс пароля, live-приёмка DeepSeek, пентест/red-team (см. SECURITY/ROADMAP).
- **v2:** админка `/admin` — только за TLS reverse proxy, VPN/IP-allowlist; 2FA и RBAC-детализация — 1.2 (в 1.1 роль в JWT может не ограничивать действия); CSP/security headers для SPA; не индексировать (`X-Robots-Tag`/robots).
- **v2:** `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` — вне git, права 600, отдельный сервисный аккаунт с минимальными правами; `GOOGLE_PLAY_WEBHOOK_SECRET` — случайный ≥32 байт; webhook — только HTTPS, без логирования query/token; `BILLING_PROVIDER=mock` **запрещён** в production (иначе бесплатная активация).
- **v2:** volume `uploads` — бэкапить, не отдавать статикой, учитывать retention/удаление; аудит и `billing_events` — бэкапить; `admin_audit_logs`/`ai_quality_events`/тикеты — retention (1.2).
- **v2:** при старте/расписании — reconcile подписок (mock); в multi-instance нужна блокировка/воркер, иначе гонки продлений (1.2). Платежи/оферта/налоги/54-ФЗ — только после 1.2.
- **v2:** перед `alembic upgrade head` — бэкап; миграция `0002` несовместима с откатом на старый код без потери данных.

## 2. Android

### Debug (эмулятор/тест)

- Backend доступен с хоста на :8000; эмулятор использует `http://10.0.2.2:8000/api/v1/` (default BuildConfig). Для физического устройства: `adb reverse tcp:8000 tcp:8000` + сборка с `-Pexamtutor.apiBaseUrl=http://127.0.0.1:8000/api/v1/`, либо LAN-IP.
- Debug network config разрешает cleartext только `10.0.2.2/127.0.0.1/localhost/10.0.3.2`; release — только HTTPS.
- Сборка: `cd android; ./gradlew.bat --no-daemon --no-watch-fs assembleDebug`; APK — `app/build/outputs/apk/debug/app-debug.apk`; артефакт также в `dist/Examtutor-debug.apk`.
- Установка: `adb install -r dist/Examtutor-debug.apk`; на эмуляторе запуск через launcher (Activity `ru.examtutor.app/.MainActivity`).

### Release (вне MVP)

- Нужен собственный keystore/подпись, `versionCode/versionName`, HTTPS endpoint (`-Pexamtutor.apiBaseUrl=https://api.example.ru/api/v1/`), release-сборка (`assembleRelease`), Play App Signing/политика конфиденциальности/Data safety, проверка сетевой безопасности (cleartext запрещён), отсутствие debug-логирования.
- Не встраивать ключ DeepSeek в APK. Не публиковать приложение без разрешения владельца.

## 3. Локальный запуск без Docker

См. README и ENVIRONMENT: `scripts/start_backend_local.py` (pgserver-PostgreSQL, локальный Qdrant, in-memory Redis), AVD `examTutor`, `scripts/run_emulator.ps1`, `scripts/build_android.ps1` (если присутствует; иначе команда Gradle). Это dev/E2E, не production: hash-эмбеддинги, scripted AI, один процесс.

## 4. Миграции и seed

- `alembic upgrade head` — из `backend/` (применяет `0001` MVP и `0002_extension_v2`); `alembic downgrade base` — только на dev (удаляет данные). **Перед `0002` — бэкап БД.**
- Seed: `python -m scripts.seed_content` (из `backend/`; идемпотентно; обновляет контент по slug); общий seed вызывает хуки расширения (планы, навыки, правила верификации, админ), если модули доступны. Отдельно:
  - `python -m scripts.seed_billing` — добавляет отсутствующие планы; **существующие строки не перезаписывает** (правки админки сохраняются);
  - `python scripts/seed_skills.py` — граф навыков; `python scripts/seed_verification_rules.py` — правила верификации (оба входят в `seed_all`; идемпотентны);
  - `python scripts/seed_admin.py` — администратор из `ADMIN_EMAIL`/`ADMIN_PASSWORD`/`ADMIN_NAME`; без env не создаёт;
  - `python -m scripts.billing_reconcile` — сверка/продление mock-подписок (не для google_play/manual: их источник истины — Play/webhook).
- Проверка после seed: 3 плана (`free/pro/family`, цены `null`), 31 навык/6 доменов/31 задача в графе, 7 правил (на 2026-12-23), 31 задание (включая `oge-quadratic-roots`), admin создан (если env задан), 52 таблицы по миграциям. Фактические счётчики — в TESTING §9.
- RAG: `python scripts/ingest_fipi.py [--recreate] [--dry-run]`; требует Qdrant/модель; пишет `rag_documents/rag_chunks` и векторы. Для офлайна `EMBEDDING_PROVIDER=hash` + `RAG_SCORE_THRESHOLD` 0.05.
- После обновления API: перегенерировать `docs/openapi.json` (`python scripts/export_openapi.py` или из `/openapi.json`), обновить `docs/API.md` и Android DTO.
- Seed vs админка: планы/материалы, изменённые через админку, не должны затираться повторным seed (для планов — проверено кодом: только вставка отсутствующих); для правил/навыков уточнить. Перед массовым seed в production — бэкап.

## 5. Rollback

- Backend: откатить образ/коммит; миграции — только совместимые (вперёд), для отката схемы использовать `alembic downgrade <rev>` на копии/с бэкапом.
- Контент: seed по slug перезапишет поля из `backend/content`; вернуть предыдущую версию файлов и перезапустить seed/ingest.
- Android: предыдущий APK/версия; серверный API обратно совместим (v1).
- **v2:** откат `0002` → `0001` удаляет новые таблицы/поля (данные семьи/биллинга/верификации теряются) — только на копии/с бэкапом; при откате приложения админка/эндпоинты v2 могут быть недоступны; uploads/бэкапы сохранить. Миграции несовместимы с откатом на старый код без потери данных.
