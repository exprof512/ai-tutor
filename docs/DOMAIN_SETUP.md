# Подключение домена, DNS и HTTPS (Release 1.0)

> **Статус на 2026-12-24:** домен НЕ куплен, DNS НЕ настроен, сертификат НЕ выпущен, production НЕ
> запущен. Сейчас работает только HTTP staging на IP `185.37.228.128` для внутреннего тестирования.
> Этот документ — план действий владельца после покупки домена. Ничего из перечисленного не выполнено
> автоматически и не должно считаться проверенным до фактического выполнения.

## 1. Что нужно от владельца

1. **Домен** (например, `ekzamtutor.ru`; пример условный — не используйте его, пока не купите).
2. **Доступ к DNS-панели** регистратора/хостинга: создание A/CAA/TXT-записей, изменение TTL.
3. **Свободный порт 443** на ВМ. Сейчас `443/tcp` слушает сторонний `amnezia-xray` (см.
   `docs/VM_DEPLOYMENT.md`); production nginx не сможет занять 443, пока конфликт не решён.
   Варианты (выбрать один, ничего не трогая без согласования):
   - перенести/остановить `amnezia-xray` (сначала проверить, кто им пользуется);
   - завести отдельный IP/ВМ под production;
   - если xray нужен на этом же IP — public HTTPS на стандартном 443 не заработает; для магазинов
     нужен стандартный 443, поэтому этот вариант не подходит для публикации.
4. **Контактный email для Let's Encrypt** (можно `[EMAIL ДЛЯ ОБРАЩЕНИЙ]` после его утверждения) и
   согласие с условиями Let's Encrypt.
5. **Реквизиты оператора** для юридических документов (см. `docs/PRIVACY_POLICY_DRAFT.md`).

## 2. DNS-записи

Целевой вариант: один домен обслуживает и API, и админку. Если нужен отдельный `api.<домен>`,
понадобится ещё один сертификат/имя в nginx и `API_BASE_URL=https://api.<домен>/api/v1/`.

| Тип | Имя | Значение | TTL | Назначение |
|---|---|---|---|---|
| A | `@` (или `api`, если выбран поддомен) | `185.37.228.128` (после подтверждения, что IP production неизменен) | 300–3600 | API + admin + HTTPS |
| A | `www` (опционально) | тот же IP | 300–3600 | редирект на основной домен (настроить в nginx/панели) |
| AAAA | `@` | **не создавать**, пока у ВМ нет реального IPv6 | — | иначе Let's Encrypt может пойти по IPv6 и не пройти проверку |
| CAA | `@` | `0 issue "letsencrypt.org"` | 3600 | разрешает выпуск только Let's Encrypt; добавлять только если уверены, что других CA не будет |
| TXT | `_acme-challenge` | не нужен для HTTP-01; добавлять только при DNS-01 | — | HTTP-01 использует порт 80 |

Проверка после создания/изменения (DNS может кэшироваться до TTL):

```powershell
Resolve-DnsName <ВАШ_ДОМЕН> -Type A
# на Linux/ВМ:
dig +short A <ВАШ_ДОМЕН>
dig +short CAA <ВАШ_ДОМЕН>
```

Ожидаемо: A-запись указывает на IP ВМ; AAAA отсутствует (или реальный IPv6). Проверьте, что с
внешней сети доступен порт 80 (для ACME) и 443 (после запуска nginx).

## 3. Подготовка ВМ и файлов

```bash
# на ВМ (пример; выполнять после согласования и освобождения 443)
cd /opt/exam-tutor
cp .env.production.example .env.production
chmod 600 .env.production
# заполнить: DOMAIN, SECRET_KEY, JWT_SECRET, POSTGRES_PASSWORD, REDIS_PASSWORD,
# DEEPSEEK_API_KEY, ADMIN_EMAIL/ADMIN_PASSWORD, [EMAIL ДЛЯ ОБРАЩЕНИЙ], при необходимости
# EMBEDDING_PROVIDER=hash (если на 1 ГБ RAM не тянет fastembed) и параметры лимитов.
```

Требования backend к production (проверяются при старте `APP_ENV=production`):

- `JWT_SECRET`/`SECRET_KEY` — минимум 32 символа, не dev-значение;
- `CORS_ORIGINS` — не `*`, а `https://<домен>`;
- `AI_PROVIDER=deepseek` и непустой `DEEPSEEK_API_KEY`; `scripted` в staging/production запрещён;
- `BILLING_ENABLED=false` (задано overlay; платежи отключены);
- `DOMAIN` — только имя без `https://` и без слэша.

Осторожно с ресурсами ВМ (1 vCPU, ~1 ГБ RAM): production overlay задаёт memory limits; сборка
образа может требовать swap; `EMBEDDING_PROVIDER=fastembed` тяжелее, чем `hash` на staging. Не
меняйте `EMBEDDING_PROVIDER` на `hash` для боевого запуска без понимания потери качества RAG; при
нехватке памяти рассматривайте отдельную ВМ/больший объём. См. `docs/PRODUCTION_OPS.md`.

## 4. Первый выпуск сертификата (до запуска production nginx)

Nginx в `docker-compose.prod.yml` ссылается на сертификат и **не стартует без него**. Поэтому
первый сертификат выпускается отдельно, при свободном порту 80:

1. Остановите то, что занимает 80/443 на ВМ. Сейчас это staging-стек `exam-tutor` на 80 (и,
   возможно, `amnezia-xray` на 443). Простой staging допустим; production-данные не затрагиваются,
   если использовать отдельный project `exam-tutor-prod` и отдельные volumes. Команды остановки
   staging — только после подтверждения владельца:
   ```bash
   cd /opt/exam-tutor
   docker compose -f docker-compose.yml --env-file .env.docker down   # НЕ -v! данные сохраняются
   # и решить вопрос с 443/amnezia-xray (не трогать без согласования)
   ```
2. Убедитесь, что 80/443 свободны: `ss -lntp | grep -E ':80 |:443 '`.
3. Выпустите сертификат standalone-профилем certbot (порт 80 публикуется только для этого запуска):
   ```bash
   DC="docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.production"
   $DC --profile certbot run --rm --service-ports certbot certonly --standalone \
       -d "$DOMAIN" --email "<EMAIL>" --agree-tos --no-eff-email
   ```
   Если у вас уже есть сертификат/другой ACME-клиент — используйте его, разместив
   `fullchain.pem` и `privkey.pem` в `/etc/letsencrypt/live/<DOMAIN>/` (volume `letsencrypt`).
4. Запустите production-стек (сертификат уже есть):
   ```bash
   $DC up -d --build
   $DC ps
   ```
   nginx проверит конфиг (`nginx -t`) и поднимется; при ошибке смотрите `$DC logs nginx`.
5. Проверьте HTTPS с внешнего хоста:
   ```bash
   curl -I http://<ДОМЕН>/            # 301 -> https://<ДОМЕН>/
   curl -fsS https://<ДОМЕН>/healthz
   curl -fsS https://<ДОМЕН>/readyz
   curl -I https://<ДОМЕН>/docs       # 404 (Swagger выключен в production)
   ```
   Проверьте сертификат: `openssl s_client -connect <ДОМЕН>:443 -servername <ДОМЕН>` —
   дата/CN/SAN, цепочка Let's Encrypt. Только после этого можно включать HSTS-политику в
   браузере/магазинах (заголовок уже отдаётся nginx; до валидного HTTPS не используйте домен).

## 5. Продление сертификата

- При работающем nginx используйте webroot:
  ```bash
  $DC --profile certbot run --rm certbot renew --webroot -w /var/www/certbot --quiet
  $DC exec nginx nginx -s reload
  ```
- Для автоматизации: `scripts/release/install_host_cron.sh` (по умолчанию dry-run; `--apply`
  ставит cron задач backup/healthcheck/certbot). Профиль `certbot` в обычном `up` не запускается —
  это сделано намеренно, чтобы не конфликтовать за порт 80.
- Let's Encrypt выдаёт сертификаты на 90 дней; cron `certbot renew` по умолчанию проверяет срок и
  продлевает за 30 дней. После продления перезагрузите nginx (в compose уже есть периодический
  `nginx -s reload` каждые 6 часов, но проверяйте логи).
- Проверьте автопродление на тестовом стенде/через `--dry-run` до публикации; не считайте его
  проверенным, пока не выполните.

## 6. Переключение Android на production HTTPS

1. Соберите release с единственным параметром:
   ```powershell
   cd android
   .\gradlew.bat --no-daemon --no-watch-fs :app:bundleRelease :app:assembleRelease `
       "-Pexamtutor.apiBaseUrl=https://<ДОМЕН>/api/v1/"
   ```
   Gradle отклоняет `http://` для release. Без URL release-сборка собирается только как
   «configuration pending» (не публикуйте её).
2. Убедитесь, что APK/AAB подписаны **release-ключом** (не debug), см. `docs/STORE_PUBLICATION.md`.
3. Установите APK на тестовое устройство, проверьте регистрацию/вход/диагностику/задание/тьютора.
4. Только после успешной проверки и юридической готовности загружайте AAB/APK в RuStore/Google Play
   (см. `docs/STORE_PUBLICATION.md`). **Не публикуйте автоматически.**

## 7. Откат и безопасность

- При проблеме с сертификатом/доменом: остановите `exam-tutor-prod` (`$DC down`, без `-v`);
  staging-стек можно поднять обратно из `docker-compose.yml` + `.env.docker`. Production-БД и
  volumes не удаляйте (`down -v` уничтожит данные).
- Не отключайте проверку TLS в приложении; release network security config — HTTPS-only.
- Не публикуйте `.env.production`, ключи, сертификат private key, CSV/логи с ПДн.
- Перед публикацией проверьте: `curl -I https://<ДОМЕН>/api/v1/...` не отдаёт debug-заголовки;
  `/docs`, `/redoc`, `/openapi.json` закрыты; Postgres/Redis/Qdrant не опубликованы (проверка
  `docker compose ... config --format json` — только nginx 80/443).
