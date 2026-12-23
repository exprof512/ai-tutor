# Развёртывание

## 1. Docker Compose (рекомендуемый production-подобный путь)

Требования: Docker Engine/Desktop с Compose v2, 2+ ГБ RAM, доступ в интернет при сборке/первом ingest (pip-пакеты, модель эмбеддингов), домен + TLS-терминация для реального использования.

```bash
cp .env.example .env
# 1) сгенерировать JWT_SECRET и SECRET_KEY (>=32 байт)
# 2) задать POSTGRES_PASSWORD, REDIS_PASSWORD (URL-safe), QDRANT_API_KEY (по желанию)
# 3) DEEPSEEK_API_KEY=<ключ>; AI_PROVIDER=deepseek; EMBEDDING_PROVIDER=fastembed
docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8000/readyz
docker compose exec backend python scripts/ingest_fipi.py     # один раз / после обновления RAG
```

Сервисы: `backend` (uvicorn :8000, миграции + seed в entrypoint), `postgres:16-alpine` (volume `pgdata`, healthcheck), `redis:7-alpine` (AOF, volume `redisdata`, requirepass), `qdrant/qdrant:latest` (volume `qdrant_storage`, опциональный API key). Backend стартует после healthy-зависимостей; `modelcache` хранит fastembed/модель. Наружу опубликованы `backend:8000` (настраивается `BACKEND_BIND`), `127.0.0.1:5432` и `127.0.0.1:6333`; Redis не публикуется.

Переменные: см. `.env.example` (полный список с комментариями). Compose пересобирает `DATABASE_URL`, `REDIS_URL`, `QDRANT_URL` под имена сервисов. `SEED_ON_STARTUP=true` — идемпотентно; `INGEST_RAG_ON_STARTUP=false` по умолчанию (модель/сеть, лучше отдельным шагом). `RUN_MIGRATIONS=true` — `alembic upgrade head` в entrypoint.

**Статус проверки:** Docker Desktop на машине разработки отсутствует; `docker compose up` не запускался. `scripts/validate_infra.py` проверяет compose-переменные, healthcheck-и, volumes, отсутствие секретов в `.env.example`; YAML/структура проверены. При первом запуске на целевом хосте следует убедиться, что healthcheck Qdrant (`bash /dev/tcp`) поддерживается образом, и при необходимости заменить на curl-сайдкар/официальный healthcheck.

### Production-замечания

- Поставить TLS reverse proxy (nginx/traefik/Caddy) перед backend; не публиковать Postgres/Qdrant наружу; `BACKEND_BIND=127.0.0.1` за прокси.
- Секреты — в Docker secrets/secret manager; не коммитить `.env`. Ротировать JWT_SECRET (инвалидирует сессии), пароли БД/Redis, ключ DeepSeek.
- `APP_ENV=production` требует надёжный JWT_SECRET; CORS — явный список. Не оставлять `AI_PROVIDER=scripted` и `EMBEDDING_PROVIDER=hash`.
- Бэкапы: `pg_dump`/volume snapshot Postgres по расписанию; проверять восстановление. Qdrant/Redis — производные/эфемерные (Redis — лимитер), но снапшоты Qdrant полезны. Модель можно перекачать.
- Логи — в stdout (Docker logging driver), без промптов/секретов; настроить retention. `GET /readyz` — для оркестратора; `/healthz` — liveness.
- Лимиты ресурсов/реплики: backend stateless; несколько реплик требуют Redis rate limiting и внешних Postgres/Qdrant; миграции запускать один раз (job/entrypoint с блокировкой).
- До публичного запуска: юридическая проверка 152-ФЗ/несовершеннолетних, политика ПДн, подтверждение email/сброс пароля, live-приёмка DeepSeek, пентест/red-team (см. SECURITY/ROADMAP).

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

- `alembic upgrade head` — из `backend/`; `alembic downgrade base` — только на dev (удаляет данные).
- Seed: `python -m scripts.seed_content` (из `backend/`; идемпотентно; обновляет контент по slug).
- RAG: `python scripts/ingest_fipi.py [--recreate] [--dry-run]`; требует Qdrant/модель; пишет `rag_documents/rag_chunks` и векторы. Для офлайна `EMBEDDING_PROVIDER=hash` + `RAG_SCORE_THRESHOLD` 0.05.
- После обновления API: перегенерировать `docs/openapi.json` (`python scripts/export_openapi.py` или из `/openapi.json`), обновить `docs/API.md` и Android DTO.

## 5. Rollback

- Backend: откатить образ/коммит; миграции — только совместимые (вперёд), для отката схемы использовать `alembic downgrade <rev>` на копии/с бэкапом.
- Контент: seed по slug перезапишет поля из `backend/content`; вернуть предыдущую версию файлов и перезапустить seed/ingest.
- Android: предыдущий APK/версия; серверный API обратно совместим (v1).
