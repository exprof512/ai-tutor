# Production-эксплуатация «ЭкзамТьютор» (Release 1.0)

> **Статус:** production-конфигурация подготовлена и проверена только статически
> (`docker compose config`, `bash -n`); **на реальной ВМ production НЕ запускался**, домен не куплен,
> TLS-сертификат не выпущен, release-ключ подписи не создан. Текущий стенд
> `194.226.121.192:80` — HTTP staging для внутреннего теста (Ubuntu 26.04, 2 vCPU / 1.9 GiB RAM + 2 GiB swap, fastembed RAG; прежняя ВМ `185.37.228.128` очищена 2026-12-24). Не считать этот документ отчётом о
> выполненных действиях: команды ниже — runbook для владельца после устранения блокеров.

## 1. Архитектура production

```
Интернет ──80/443──> nginx (TLS, CSP/HSTS, rate limit)
                        ├─ /, /api/v1/*, /admin/*, /healthz, /readyz  ──> backend:8000
                        └─ /.well-known/acme-challenge/                  (webroot)
backend (FastAPI, без публикации порта) ──> postgres:5432, redis:6379, qdrant:6333 (внутренняя сеть)
certbot (profile, не демон) ──> Let's Encrypt; сертификаты в volume letsencrypt
```

- `docker-compose.yml` — базовый стек (dev/staging).
- `docker-compose.prod.yml` — production overlay; project name `exam-tutor-prod`, отдельные сети и
  volumes (`exam-tutor-prod_*`), чтобы не смешивать данные со staging.
- В overlay: `ports: !reset []` для backend/postgres/qdrant/redis — **наружу публикуется только
  nginx 80/443**; `restart: unless-stopped`; healthchecks; memory/CPU limits; json-file logs
  (10 МБ × 3); `APP_ENV=production`; `BILLING_ENABLED=false`; `CORS_ORIGINS=https://${DOMAIN}`;
  `AI_PROVIDER=deepseek`; `INGEST_RAG_ON_STARTUP=false` по умолчанию.
- `certbot` — профиль `certbot`, не стартует при обычном `up` (не конфликтует за 80).
- `.env.production.example` — шаблон; реальный `.env.production` создаётся вручную, `chmod 600`, в
  git не коммитится.
- `infrastructure/nginx/` — шаблон reverse proxy и security headers.
- `scripts/release/` — backup/restore/healthcheck/cron-install.
- Домен/TLS — см. [`DOMAIN_SETUP.md`](DOMAIN_SETUP.md).

## 2. Блокеры до production-запуска

| Блокер | Почему | Что делать |
|---|---|---|
| Домен/DNS | Android release требует HTTPS; публиковать HTTP нельзя | Купить домен; A-запись; см. `DOMAIN_SETUP.md` |
| 443 на новой ВМ свободен, но nginx/TLS не запускались | Нет домена/сертификата; staging занимает :80 | Выпустить сертификат и запустить prod overlay (см. `DOMAIN_SETUP.md`); старую ВМ с xray не трогать |
| Release-ключ подписи | Без него APK/AAB не подписаны для магазинов; текущий ключ не менять | Создать/предоставить keystore по `STORE_PUBLICATION.md`; секреты — только в безопасном хранилище |
| Юридическая проверка | Нет утверждённой политики/согласий/реквизитов оператора; 152-ФЗ, несовершеннолетние, DeepSeek, РКН | Владелец + юрист; черновики в `docs/*_DRAFT.md`, `PRIVACY_DATA_MAP.md` |
| Ресурсы ВМ | 2 vCPU / 1.9 GiB RAM + 2 GiB swap; fastembed RAG проверен на staging, но production добавит nginx/certbot и бэкапы | Следить за RAM/swap; при необходимости увеличить память; hash-RAG только осознанно (теряет семантику) |
| Реальная проверка backup/restore | На RF staging (base compose) backup/restore **проверены** 2026-12-24; production-overlay/volumes — нет | Для production прогнать отдельно на копии/отдельном стенде; offsite-бэкап не настроен |
| RuStore/Google Play | Нет аккаунтов, privacy URL, подписанного AAB | После домена/ключа/юр. готовности; см. `STORE_PUBLICATION.md` |

## 3. Подготовка и первый деплой

```bash
# 0) prerequisites: домен указывает на ВМ; 80/443 свободны; Docker+compose; .env.production готов
cd /opt/exam-tutor
cp .env.production.example .env.production && chmod 600 .env.production
# заполнить DOMAIN, SECRET_KEY, JWT_SECRET, POSTGRES_PASSWORD, REDIS_PASSWORD,
# DEEPSEEK_API_KEY, ADMIN_EMAIL/ADMIN_PASSWORD; проверить ресурсы/EMBEDDING_PROVIDER.
# Пароли не печатать в терминал/логи; не использовать CHANGE_ME-значения.

# 1) проверить, что секреты заменены (не выводить значения)
grep -nE 'CHANGE_ME|^DOMAIN=$|^DEEPSEEK_API_KEY=$|^ADMIN_PASSWORD=$' .env.production || true

# 2) валидировать compose (вывод содержит секреты — не публиковать)
DC="docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.production"
$DC config --quiet
$DC config --format json | python3 -c '...'   # убедиться: ports только у nginx (80/443)

# 3) первый сертификат — ДО запуска production nginx (см. DOMAIN_SETUP.md)
#    остановить staging на :80 (без -v!) — сейчас там base-compose стенд 194.226.121.192; 443 свободен
$DC --profile certbot run --rm --service-ports certbot certonly --standalone \
    -d "$DOMAIN" --email "<EMAIL>" --agree-tos --no-eff-email

# 4) собрать/запустить production
$DC up -d --build
$DC ps
```

При первом старте backend: ожидание PostgreSQL → `alembic upgrade head` → `scripts.seed_content`
(31 задание, темы, планы, skill graph, admin) → (RAG ingest только если `INGEST_RAG_ON_STARTUP=true`)
→ uvicorn. `APP_ENV=production` проверяет JWT/CORS/AI-провайдер и отключает `/docs`, `/redoc`,
`/openapi.json`. `BILLING_ENABLED=false` — `/api/v1/billing/*` и админские платёжные маршруты
отвечают 403 `billing_disabled`; reconcile не запускается. Внимание: на 1 ГБ RAM `fastembed` при
ingest может не поместиться — запускайте ingest отдельно/после проверки памяти; для RAG см.
`docs/RAG.md`, `docs/EMBEDDING*`/README. Не используйте hash-эмбеддинги в production без понимания
деградации качества.

Проверка после старта:

```bash
curl -fsS https://$DOMAIN/healthz
curl -fsS https://$DOMAIN/readyz      # database/redis/qdrant/ai_configured=true
curl -I https://$DOMAIN/docs         # 404
curl -s -o /dev/null -w '%{http_code}\n' https://$DOMAIN/api/v1/billing/plans  # 403/401 (не 200)
curl -fsS https://$DOMAIN/admin/     # 200 SPA (вход по admin-паролю)
# проверка, что БД/Redis/Qdrant не торчат наружу:
ss -lntp | grep -E ':(5432|6379|6333|6334|8000)\b' || true
```

## 4. Обновление кода и откат

```bash
# бэкап перед обновлением
cd /opt/exam-tutor && scripts/release/backup.sh
# получить новый код (git pull/архив), проверить .env, затем:
$DC up -d --build
$DC ps
curl -fsS https://$DOMAIN/readyz
```

- Миграции применяются entrypoint'ом (`RUN_MIGRATIONS=true`). Перед миграцией — бэкап.
- Откат приложения: вернуть предыдущий образ/коммит и `$DC up -d`; если миграция несовместима —
  restore БД из бэкапа (см. §6). Не делать `down -v` на production.
- Проверить `docker compose logs backend --tail=200`; не логировать секреты/ПДн.

## 5. Бэкапы

`scripts/release/backup.sh` (на хосте, обычно root/cron):

- создаёт `/var/backups/exam-tutor/<UTC timestamp>/`: `postgres.dump.gz` (pg_dump custom + gzip),
  `uploads.tar.gz` (named volume), копии env-файлов (mode 600 — **секреты**), `manifest.txt`,
  `SHA256SUMS`; атомарная публикация каталога;
- **не** печатает секреты, не запускает/не перезапускает контейнеры;
- retention: `BACKUP_RETENTION_DAYS` (по умолчанию 14); копии только на той же ВМ — это НЕ замена
  offsite-бэкапу; для реальной эксплуатации настройте выгрузку в отдельное хранилище (внешний диск,
  защищённый S3/object storage в РФ и т.п.) — не реализовано и требует решения владельца;
- проверка целостности: `cd <backup> && sha256sum -c SHA256SUMS`.

Рекомендуемый запуск: ежедневно cron (`scripts/release/install_host_cron.sh --apply` — только на
ВМ, после проверки dry-run; ставит backup, healthcheck, certbot renew) + ручной/внешний контроль.
Логи: `/var/log/exam-tutor/*.log`; ротация — logrotate (вручную/добавить конфиг; в 1.0 не
установлена автоматически). Docker-логи ротируются compose (`json-file`, 10m×3).

**Проверено на RF staging (base compose, ВМ `194.226.121.192`, 2026-12-24):** backup с проверкой
SHA-256 и восстановление БД через `restore.sh --confirm`; safety backup создан, backend перезапущен,
`/readyz` 200 (см. `RF_VM_DEPLOYMENT.md` §5). Для production-overlay/отдельных volumes и
`--with-uploads` восстановление ещё не проверялось; offsite-бэкап не настроен.

## 6. Восстановление из бэкапа (DESTRUCTIVE)

```bash
# Сначала — на отдельном стенде/копии. Требуются явные --backup и --confirm.
cd /opt/exam-tutor
$DC stop backend
scripts/release/restore.sh --backup /var/backups/exam-tutor/<timestamp> --confirm [--with-uploads]
$DC start backend
curl -fsS https://$DOMAIN/readyz
```

`restore.sh` проверяет `SHA256SUMS`/gzip, делает страховочный backup текущего состояния (если не
`--skip-safety-backup`), останавливает backend, пересоздаёт пустую БД, `pg_restore
--single-transaction --exit-on-error`, при `--with-uploads` накладывает файлы (не удаляя новые),
запускает backend (entrypoint выполнит `alembic upgrade head`). Это простой в обслуживании; nginx
может отдавать 502. `.env` из бэкапа **не восстанавливается автоматически** — секреты хранить
отдельно и сверить вручную. Не запускать на живом production без окна обслуживания и проверенной
копии; при ошибке остановиться и не делать `down -v`.

## 7. Мониторинг и автоматический перезапуск

- Docker: `restart: unless-stopped` для postgres/redis/qdrant/backend/nginx; healthchecks в
  `docker-compose.prod.yml`; логи `docker compose logs --tail=... backend`.
- `scripts/release/healthcheck.sh`: проверяет `/healthz` (`status=ok`) и `/readyz`
  (`status=ready`, не `degraded`); `--require-ai` дополнительно требует `ai_configured=true`.
  Возвращает 0/1; умеет `--base-url https://$DOMAIN`, `--resolve` для hairpin-NAT, уведомления
  через `HEALTHCHECK_NOTIFY_CMD` (получает отчёт на stdin и env `HEALTHCHECK_STATUS=ok|fail`).
  Пример cron: `*/5 * * * * ... healthcheck.sh --base-url https://$DOMAIN --require-ai`.
- `install_host_cron.sh` (dry-run по умолчанию) добавляет backup (03:30), healthcheck (каждые 5 мин),
  certbot renew; **не** запускает сам cron-демон (`systemctl enable --now cron`) и не настраивает
  внешний uptime-мониторинг. Рекомендуется внешняя проверка `https://$DOMAIN/readyz` с другой
  сети/сервиса (не создавать аккаунты без согласования). Алерты в 1.0 не реализованы; канал
  уведомлений — на усмотрение владельца (`HEALTHCHECK_NOTIFY_CMD`).
- `docker compose` сам перезапускает упавшие контейнеры; при падении хоста/ВМ — systemd/docker
  restart (проверить после перезагрузки).

## 8. Безопасность production (чек-лист)

- [ ] `APP_ENV=production`, `BILLING_ENABLED=false`, сильные `JWT_SECRET`/`SECRET_KEY` (≥32),
      отдельные пароли PostgreSQL/Redis, `DEEPSEEK_API_KEY` только в env/секрет-хранилище.
- [ ] `CORS_ORIGINS=https://<домен>` (не `*`); HTTPS-only; HSTS/CSP/security headers из nginx;
      `/docs`, `/redoc`, `/openapi.json` закрыты; nginx не отдаёт версию.
- [ ] `ss -lntp`: наружу только 80/443; Postgres/Redis/Qdrant/backend не опубликованы.
- [ ] TLS-сертификат валиден, автопродление проверено; HTTP→HTTPS редирект.
- [ ] `/api/v1/billing/*` и админ-биллинг → 403 `billing_disabled`; mock-платежи не работают.
- [ ] Backup/restore **production** проверены на копии (staging RF — проверено 2026-12-24);
      бэкапы защищены (root 600/700); offsite настроен; retention согласован; восстановление
      задокументировано и проверено.
- [ ] Мониторинг `/readyz` извне + healthcheck в cron; алерты настроены; логи не содержат секретов.
- [ ] Юридические документы утверждены, реквизиты оператора заполнены; согласия/возрастной gate —
      см. `PRIVACY_DATA_MAP.md` (в 1.0 не реализованы — блокер); уведомление РКН/локализация/DPA
      DeepSeek проверены юристом.
- [ ] Release APK/AAB подписаны release-ключом, без debug/cleartext; `API_BASE_URL` — HTTPS;
      секретов в APK нет; см. `STORE_PUBLICATION.md`.
- [ ] 2FA админки отсутствует — ограничить доступ к `/admin/` по IP/VPN на уровне nginx/файрвола
      (не настроено в шаблоне; рекомендуется до публикации); не публиковать админку без защиты.

## 9. Отличия от текущего staging

- Staging (с 2026-12-24): `194.226.121.192`, HTTP :80, `APP_ENV=staging`, fastembed-RAG (52 чанка),
  `BILLING_ENABLED=false`, 2 vCPU / 1.9 GiB + 2 GiB swap, бэкапы/cron/healthcheck/ufw/fail2ban
  настроены, restore проверен, перезагрузка проверена; нет TLS/домена/offsite/внешних алертов;
  используется для внутренних тестов и staging-APK. Прежняя ВМ `185.37.228.128` очищена
  (остался только сторонний xray). Подробно — [`RF_VM_DEPLOYMENT.md`](RF_VM_DEPLOYMENT.md).
- Production: отдельный project/volumes, HTTPS-домен, nginx, fastembed (или осознанный выбор),
  `APP_ENV=production`, `BILLING_ENABLED=false`, backup/cron. Не смешивать данные staging и prod.

## 10. Связанные файлы

- [`DOMAIN_SETUP.md`](DOMAIN_SETUP.md) — DNS, Let's Encrypt, переключение Android.
- [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) — приёмка.
- [`KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md) — что ещё не сделано.
- [`RF_VM_DEPLOYMENT.md`](RF_VM_DEPLOYMENT.md) — текущий staging в РФ (194.226.121.192).
- [`VM_DEPLOYMENT.md`](VM_DEPLOYMENT.md) — исторический стенд 185.37.228.128 (очищен 2026-12-24).
- [`../infrastructure/nginx/README.md`](../infrastructure/nginx/README.md) — nginx.
- [`../scripts/release/`](../scripts/release/) — backup/restore/healthcheck/cron.
