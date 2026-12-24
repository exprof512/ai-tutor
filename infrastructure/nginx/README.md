# Nginx для production «ЭкзамТьютор»

Файлы:

- `examtutor.conf.template` — монтируется в `/etc/nginx/templates/`; официальный entrypoint nginx
  подставляет только `DOMAIN` и кладёт результат в `/etc/nginx/conf.d/examtutor.conf`. Требует
  сертификат `/etc/letsencrypt/live/${DOMAIN}/fullchain.pem` + `privkey.pem` (см.
  `docs/DOMAIN_SETUP.md`) — без него nginx не стартует.
- `security-headers.conf` — подключается в HTTPS `server{}`; CSP/HSTS/X-Frame-Options/и т.д.

Ключевые решения:

- 80 — только ACME HTTP-01 (`/.well-known/acme-challenge/` из webroot) и 301 на HTTPS.
- 443 — TLS 1.2/1.3 (без TLS 1.0/1.1), HTTP/2, security headers, прокси на `backend:8000`.
- `/docs`, `/redoc`, `/openapi.json` в production отдают 404 (Swagger несовместим с CSP; backend
  также отключает их при `APP_ENV=production`).
- `/healthz`, `/readyz` проксируются backend без rate limit (для мониторинга).
- Nginx rate limits (грубый внешний рубеж): general 300 r/m, auth 30 r/m, tutor 30 r/m; backend
  дополнительно применяет свои `RATE_LIMIT_*`/`AI_RATE_LIMIT_PER_MINUTE`.
- `client_max_body_size 8m` согласован с `MAX_BODY_BYTES=8388608` backend (вложения поддержки до
  5 МБ). Таймауты AI-запросов — 100 с (согласовано с OkHttp callTimeout 100 с).
- HSTS включён (`includeSubDomains`, без preload); не используйте домен/поддомены без HTTPS.
- 443 на текущей ВМ занят `amnezia-xray`; production nginx НЕ запускался. См.
  `docs/DOMAIN_SETUP.md` §1 и `docs/PRODUCTION_OPS.md`.

Проверка шаблона без запуска production:

```bash
# на ВМ (после появления сертификата; синтаксис)
docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.production \
  run --rm --no-deps --entrypoint "nginx -t" nginx
```

Не запускайте эту команду на текущем staging: она требует production-конфиг и сертификат.
