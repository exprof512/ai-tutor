# Стенд «ЭкзамТьютор» Release 1.0 на ВМ в РФ — 194.226.121.192

Дата развёртывания: 2026-12-24 (UTC). Статус: **работающий staging-стенд с боевым DeepSeek и
fastembed RAG**, доступен по HTTP на IP. Это **не production**: домена/HTTPS/сертификата нет,
release-ключ не создан, юридические документы не утверждены, магазины не используются.

## 1. Доступ и ресурсы

| Параметр | Значение |
|---|---|
| SSH | `ssh root@194.226.121.192` (ключ `~/.ssh/id_ed25519`; root-вход только по ключу) |
| hostname | `se-46278` |
| ОС | Ubuntu 26.04.1 LTS (`resolute`), x86_64, ядро 7.0.0 |
| CPU / RAM / диск | 2 vCPU / 1.9 GiB RAM + **2 GiB swap** / 28 GiB (занято ~7 GiB) |
| Каталог проекта | `/opt/exam-tutor` (**в git-репозитории нет**; привезён архивом `git archive HEAD` = `118d2f0` + локальные правки staging) |
| Публичный URL | `http://194.226.121.192/` |
| API | `http://194.226.121.192/api/v1/` |
| Health | `/healthz` → `{"status":"ok","service":"ekzamtutor-api","version":"1.0.0"}`; `/readyz` → `database/redis/qdrant/ai_configured=true` |
| Swagger/OpenAPI | `http://194.226.121.192/docs`, `/openapi.json`, `/redoc` (доступны, т.к. `APP_ENV=staging`; в production отключаются автоматически) |
| Админка | `http://194.226.121.192/admin/` — «ЭкзамТьютор — Админ-панель» |
| APK (внутренний тест) | `http://194.226.121.192/admin/assets/ekzamtutor-1.0.0-staging.apk` |

**Учётные данные администратора:** email `admin@examtutor.local`; пароль — только в
`/opt/exam-tutor/.env` (root, mode 600), строка `ADMIN_PASSWORD=...`:
```bash
ssh root@194.226.121.192 "grep '^ADMIN_PASSWORD=' /opt/exam-tutor/.env"
```
Не отправляйте пароль/секреты в чат/репозиторий. Пароль сгенерирован случайно при развёртывании
(`secrets.token_urlsafe(18)`), не совпадает с прежним стендом.

## 2. Что установлено на ВМ

| Компонент | Версия/состояние |
|---|---|
| Docker Engine | `docker.io` **29.1.3** (Ubuntu), `systemctl enable --now docker`, active |
| Docker Compose | `docker-compose-v2` **2.40.3** |
| cron | установлен, `enable --now`, active; `/etc/cron.d/exam-tutor` |
| fail2ban | установлен, active; jail `sshd`: maxretry 6 / findtime 10m / bantime 1h |
| ufw | active; default deny incoming; разрешены **22/tcp, 80/tcp, 443/tcp** (v4+v6); 443 пока никем не занят |
| swap | `/swapfile` 2 GiB, в `/etc/fstab`; переживает перезагрузку |
| логи Docker | `/etc/docker/daemon.json`: json-file, `max-size=10m`, `max-file=3` |
| logrotate | `/etc/logrotate.d/exam-tutor` для `/var/log/exam-tutor/*.log` (weekly, 8, compress, copytruncate) |
| время | UTC, синхронизация включена |

## 3. Стек и конфигурация

Запуск — **базовый** `docker-compose.yml` (не production-overlay: nginx/TLS/certbot не
используются, потому что нет домена). Project name: `exam-tutor`; volume-префикс `exam-tutor_`.

| Сервис | Порт/доступ | Состояние |
|---|---|---|
| `backend` (FastAPI/uvicorn, uid 10001) | `0.0.0.0:80 → 8000` | healthy; `restart: unless-stopped` |
| `postgres` 16-alpine | `127.0.0.1:55433 → 5432` | healthy; volume `exam-tutor_pgdata` |
| `qdrant/qdrant` | `127.0.0.1:6334 → 6333` | healthy; volume `exam-tutor_qdrant_storage` |
| `redis` 7-alpine | только внутренняя сеть, AOF | healthy; volume `exam-tutor_redisdata` |
| `modelcache` | fastembed/HF-модель | volume `exam-tutor_modelcache` |
| `uploads` | `/app/data/uploads` | volume `exam-tutor_uploads` |

Ключевые параметры `/opt/exam-tutor/.env` (mode 600; секреты не копируются в git):

- `APP_ENV=staging`, `APP_NAME=ekzamtutor-api`, `APP_VERSION=1.0.0`;
- **`BILLING_ENABLED=false`** → `/api/v1/billing/*`, `/api/v1/admin/plans|subscriptions` → 403
  `billing_disabled`; reconcile не запускается; free-лимиты (`FREE_*`) действуют;
- `AI_PROVIDER=deepseek`, `DEEPSEEK_MODEL=deepseek-flash`, ключ DeepSeek перенесён из локального
  `.env` (рабочий, live-проверка ниже); `DEEPSEEK_API_KEY` не выводился в логи/документы;
- **`EMBEDDING_PROVIDER=fastembed`** (`paraphrase-multilingual-MiniLM-L12-v2`, 384 dim),
  `QDRANT_URL=http://qdrant:6333`, `RAG_SCORE_THRESHOLD=0.35`;
- `CONTENT_DIR=/app/content` (обязательно: пустое значение из `.env.example` ломало seed — см. §7);
- `SEED_ON_STARTUP=true`, `INGEST_RAG_ON_STARTUP=true`, `RUN_MIGRATIONS=true`;
- `CORS_ORIGINS=http://194.226.121.192,http://127.0.0.1:8000` (нужно для браузерных сценариев);
- `JWT_SECRET`/`SECRET_KEY`/`POSTGRES_PASSWORD`/`REDIS_PASSWORD`/`ADMIN_PASSWORD` — новые
  случайные значения (не от старого стенда);
- `.env` строился из `.env.example` с удалением inline-комментариев после значений (иначе
  pydantic получал строки вида `# пусто → ...`); в репозитории `.env.example` также исправляется.

**Проверено после запуска и после перезагрузки:**

- `/healthz`: `status=ok`, `service=ekzamtutor-api`, `version=1.0.0`;
- `/readyz`: `database=true`, `redis=true`, `qdrant=true`, `ai_configured=true`;
- старт: миграции `0003`, seed `subjects=1, exams=2, topics=15, tasks=31, task_answers=31,
  task_sources=31, rag_documents=6, rag_chunks=52`, admin создан; RAG ingest:
  `fastembed dim=384`, PostgreSQL `documents=6, chunks=52`, Qdrant collection
  `exam_tutor_knowledge`, `points=52` (модель скачана с HuggingFace, кэш в volume);
- `/api/v1/admin/auth/login` → 200; `/admin/` → 200, title «ЭкзамТьютор — Админ-панель»;
- `/api/v1/billing/plans` и `/api/v1/admin/plans|subscriptions` → 403 `billing_disabled`;
  `/api/v1/billing/subscription` → 403; регистрация/вход новых пользователей → 201/200;
- `qa/audit_tasks.py` против ВМ: **31 задание, 0 issues** (`data/logs/task-audit-rf2.log`) —
  live DeepSeek, 31 верный + 31 неверный ответ, пограничные форматы, 4 open-response + 422-пробы;
- staging APK (см. §4): вход, Home/план, профиль «ЭкзамТьютор · 1.0.0» без биллинга, история,
  удаление диалога тьютора с автообновлением списка (1→0) — проверено на эмуляторе Android 15;
- после `reboot` ВМ: Docker/cron/fail2ban/ufw/swap поднялись, контейнеры healthy, `/readyz` 200,
  данные и APK на месте; `APP_ENV=staging`, `billing_enabled=False`, `embedding=fastembed`.

## 4. Android staging APK для этого стенда

- Файл: `dist/ekzamtutor-1.0.0-staging.apk` — 21 427 570 Б,
  SHA-256 `126c899d241fe5da895a17bc60af97aae3e886a585a7d32ab41fe6f47742c8fe`.
- Собран `:app:assembleStaging -Pexamtutor.apiBaseUrl=http://194.226.121.192/api/v1/`;
  `applicationId=ru.examtutor.app.staging`, debug-подпись, label «ЭкзамТьютор», `versionCode=10000`,
  `versionName=1.0.0-staging`.
- В `android/app/src/staging/res/xml/network_security_config.xml` HTTP разрешён для
  `194.226.121.192` (а также прежних debug-адресов); release-конфиг остаётся HTTPS-only.
- Публичный URL: `http://194.226.121.192/admin/assets/ekzamtutor-1.0.0-staging.apk` (SHA-256
  скачанного файла совпал с локальным). Файл лежит в контейнере `/app/admin_web/` (через
  `docker cp`); при пересоздании контейнера его нужно скопировать заново (или положить в volume).
- Старый staging APK (на 185.37.228.128) заменён этим файлом; прежняя ВМ очищена.
- **Не для магазинов**: release APK/AAB по-прежнему без подписи и HTTPS-URL (см.
  `STORE_PUBLICATION.md`).

Установка на эмулятор/телефон:
```powershell
adb install -r dist\ekzamtutor-1.0.0-staging.apk
```
(если установлен прежний staging с тем же package — `adb shell pm clear ru.examtutor.app.staging`
перед запуском, чтобы сбросить старую сессию/токены).

## 5. Эксплуатация

```bash
ssh root@194.226.121.192
cd /opt/exam-tutor
docker compose --env-file .env ps
docker compose --env-file .env logs --tail=100 backend
docker compose --env-file .env restart backend      # ~40–60 с: entrypoint снова делает RAG ingest
# health:
curl -fsS http://127.0.0.1/healthz; curl -fsS http://127.0.0.1/readyz
# healthcheck с проверкой AI:
HEALTHCHECK_BASE_URL=http://127.0.0.1 scripts/release/healthcheck.sh --require-ai
```

- **Автозапуск:** Docker включён в systemd; у всех сервисов `restart: unless-stopped`;
  проверено перезагрузкой ВМ. `cron`/`fail2ban`/`ufw` тоже active.
- **Бэкапы:** `/var/backups/exam-tutor/<UTC timestamp>/` — `postgres.dump.gz`, `uploads.tar.gz`,
  `env/.env` (mode 600), `manifest.txt`, `SHA256SUMS`; каталог mode 700. Уже созданы бэкапы
  `2026-12-24_130205`, `130223`, `130647`, `130704`; checksum проверен (`sha256sum -c`). Cron:
  ежедневно **03:30 UTC** (`30 3 * * *`) с `COMPOSE_OVERLAY=''` и `BACKUP_ENV_FILES` (иначе
  backup.sh взял бы prod overlay). Retention 14 дней. **Offsite-копии не настроены** — только эта
  ВМ; для production нужен внешний бэкап.
- **Healthcheck:** cron `*/5 * * * *` → `HEALTHCHECK_BASE_URL=http://127.0.0.1
  HEALTHCHECK_REQUIRE_AI=1 scripts/release/healthcheck.sh` → `/var/log/exam-tutor/healthcheck.log`.
  Внешний uptime-мониторинг/алерты не настроены (см. `KNOWN_LIMITATIONS.md`).
- **Восстановление проверено фактически:** взят свежий бэкап `2026-12-24_130647`, выполнен
  `scripts/release/restore.sh --backup ... --confirm` с `COMPOSE_OVERLAY=''`; safety backup
  `2026-12-24_130704`; БД пересоздана/восстановлена, backend перезапущен; после прогрева RAG
  `/readyz` 200. Учтите: при `INGEST_RAG_ON_STARTUP=true` после restore backend снова выполняет
  ingest (≈40–60 с), поэтому `/readyz` появляется не мгновенно. `--with-uploads` не проверялся
  (uploads пуст на стенде).
- **Логи:** `/var/log/exam-tutor/{backup,healthcheck}.log`, `docker compose logs` (json-file
  10 МБ × 3), logrotate для файлов cron-логов.
- **Обновление кода:** скопировать новый архив/файлы в `/opt/exam-tutor` → `docker compose
  --env-file .env build backend` → `docker compose --env-file .env up -d` → проверить `/readyz`.
  Перед обновлением — `scripts/release/backup.sh` с `COMPOSE_OVERLAY=''`.
- **Смена `.env`:** после правки `.env` — `docker compose --env-file .env up -d --force-recreate
  backend`; при добавлении нового пакета/зависимости — пересборка образа.

## 6. Очистка прежней ВМ 185.37.228.128

2026-12-24 проект полностью удалён с прежней ВМ, **чужие сервисы не затронуты**:

- остановлен и удалён compose-проект `exam-tutor`: контейнеры `exam-tutor-backend-1`,
  `exam-tutor-postgres-1`, `exam-tutor-qdrant-1`, `exam-tutor-redis-1`; volumes
  `exam-tutor_pgdata`, `exam-tutor_redisdata`, `exam-tutor_qdrant_storage`,
  `exam-tutor_modelcache`, `exam-tutor_uploads`; network `exam-tutor-backend`; образ
  `exam-tutor-backend:local`; базовые образы postgres/redis/qdrant (после проверки, что они не
  используются другими контейнерами);
- удалён `/opt/exam-tutor` (код, `.env`, `.env.docker`, dist/APK, docs);
- проверено: на ВМ остались только `amnezia-xray` (контейнер/volume/network/образ),
  `/opt/amnezia`, `/opt/containerd`; 443 слушает `amnezia-xray`, 22 — sshd, **80 свободен**;
  `/opt/exam-tutor`, `/var/backups/exam-tutor*`, `/etc/cron.d/exam-tutor` отсутствуют;
- `main`/release-репозиторий не менялись этой очисткой; на ВМ не осталось копий БД/APK/секретов
  проекта.

## 7. Найденные при развёртывании проблемы (исправлены)

1. **`.env.example` с inline-комментариями после значений** (`KEY=value   # комментарий`): при
   копировании в `.env` pydantic-settings получал значение вместе с `# ...`. Особенно критично для
   пустых ключей: `CONTENT_DIR=` + комментарий → `seed_content` искал `/app/# пусто ...`.
   Исправлено: из `.env` удалены inline-комментарии; `CONTENT_DIR=/app/content`; в репозитории
   `.env.example` также очищается от комментариев после значений (см. коммит с документацией).
2. **`CONTENT_DIR=` (пусто) переопределяет default `backend/content`** → внутри контейнера
   получался `/app/topics.json`. На новом стенде задано `CONTENT_DIR=/app/content`.
3. **Android: `-Pexamtutor.apiBaseUrl=http://...`** отвергался release-валидацией даже для
   `assembleStaging`. Проверка HTTPS перенесена в `gradle.taskGraph.whenReady` только для задач
   release-варианта; staging с HTTP-IP собирается. Для release `http://` по-прежнему запрещён.
4. **Cron backup для base-compose (staging)** не передавал `COMPOSE_OVERLAY=''` → backup.sh брал
   prod overlay. `install_host_cron.sh` теперь прокидывает `COMPOSE_OVERLAY`/`BACKUP_ENV_FILES`,
   если они заданы при установке; cron на ВМ переустановлен и проверен.
5. **Восстановление после restore** занимает больше времени, чем простой рестарт, из-за
   повторного fastembed-ingest при `INGEST_RAG_ON_STARTUP=true`; healthcheck ждёт готовность.

## 8. Что осталось для production (не сделано)

- Домен/DNS + Let's Encrypt + nginx (prod overlay) → HTTPS; сейчас только HTTP по IP.
- Release-ключ и подписанные APK/AAB; публикация в RuStore/Google Play.
- Юридическая проверка/реквизиты/согласия/возрастной gate, публичные privacy/support/delete URL.
- Offsite-бэкап, внешний мониторинг/алерты, независимый security-аудит/пентест.
- См. `KNOWN_LIMITATIONS.md`, `RELEASE_CHECKLIST.md`, `PRODUCTION_OPS.md`, `DOMAIN_SETUP.md`.

## 9. Связанные документы

- [`../README.md`](../README.md) — актуальный стенд и артефакты.
- [`TESTING.md`](TESTING.md) §12–13 — проверки Release 1.0 и RF-стенда.
- [`PRODUCTION_OPS.md`](PRODUCTION_OPS.md), [`DOMAIN_SETUP.md`](DOMAIN_SETUP.md) — production
  (ещё не запускался).
- [`STORE_PUBLICATION.md`](STORE_PUBLICATION.md), [`KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md),
  [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md).
- [`VM_DEPLOYMENT.md`](VM_DEPLOYMENT.md) — исторический стенд 185.37.228.128 (очищен).
