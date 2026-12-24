# Тестовый стенд ExamTutor на ВМ (обновлено 2026-12-24)

> **ИСТОРИЧЕСКИЙ ДОКУМЕНТ. ВМ `185.37.228.128` ОЧИЩЕНА 2026-12-24.** Весь проект ExamTutor
> (контейнеры, volumes, network, образы, `/opt/exam-tutor`, APK, БД) удалён с этой ВМ; оставлен
> только сторонний `amnezia-xray` (443). Ссылки/команды/хэши ниже относятся к прежнему стенду и
> **не работают**. Актуальный работающий стенд в РФ — **`194.226.121.192`**, см.
> [`RF_VM_DEPLOYMENT.md`](RF_VM_DEPLOYMENT.md); актуальный APK —
> `http://194.226.121.192/admin/assets/ekzamtutor-1.0.0-staging.apk`
> (SHA-256 `126c899d…42c8fe`).

> **Обновление Release 1.0 (2026-12-24, позже первого развёртывания):** стенд обновлён до ветки
> `release/1.0.0` (бренд «ЭкзамТьютор», `APP_VERSION=1.0.0`, `BILLING_ENABLED=false`, free-режим;
> backend собран из `5e60627`; контент пере-сидирован). Старые `Examtutor-phone.apk`/`Examtutor-debug.apk`
> удалены из раздачи; вместо них — staging APK `ekzamtutor-1.0.0-staging.apk` (debug, `.staging`,
> `API_BASE_URL=http://185.37.228.128/api/v1/`). Это **HTTP staging**, не production; release-артефакты
> и блокеры — `STORE_PUBLICATION.md`, `KNOWN_LIMITATIONS.md`. Детали Release 1.0 — `TESTING.md §12`,
> `RELEASE_CHECKLIST.md`. Ниже — историческая часть первого развёртывания (даты/хэши старых APK
> сохранены как история; текущий APK — в таблице ниже и в `dist/SHA256SUMS`).

> Это **тестовый/dev-стенд для проверки приложения с телефона**, не production. Публичный HTTP без TLS, mock-платежи, hash-эмбеддинги, dev-БД и тестовые аккаунты. Не используйте реальные пароли, личные данные и реальные платежи; после тестирования смените DeepSeek-ключ и пароль администратора.

## 1. Доступ

| Что | Адрес / значение |
|---|---|
| Backend API | `http://185.37.228.128/api/v1/` |
| Health / readiness | `http://185.37.228.128/healthz` · `http://185.37.228.128/readyz` |
| Swagger | `http://185.37.228.128/docs` |
| Админ-панель | `http://185.37.228.128/admin/` |
| APK для внутреннего теста (Release 1.0 staging) | `http://185.37.228.128/admin/assets/ekzamtutor-1.0.0-staging.apk` (21 427 570 байт, SHA-256 `3847A15C…F24C1`; debug-подпись, `ru.examtutor.app.staging`, HTTP-IP ВМ, **не для магазинов**) |
| ВМ | `root@185.37.228.128`, Ubuntu 22.04.1 LTS, 1 vCPU, 970 MiB RAM + 1.6 GiB swap, 8.8 GiB диск |
| Каталог деплоя | `/opt/exam-tutor` (права 700; `.env`/`.env.docker` — 600) |

**Почему раньше телефон «ломался в никуда»:** прежний APK был собран с `API_BASE_URL=http://10.0.2.2:8000/api/v1/` — это адрес *хост-машины эмулятора*, с физического телефона он недоступен. Для телефона собран отдельный `Examtutor-phone.apk` с `http://185.37.228.128/api/v1/`; в debug-конфиге cleartext разрешён только для localhost/10.0.2.2/10.0.3.2 и этого IP (release остаётся HTTPS-only). На эмуляторе телефонный APK проверен: вход в аккаунт с ВМ, Home/профиль/план загрузились с публичного сервера.

**Администратор:** `admin@examtutor.local`. Пароль сгенерирован случайно и лежит только на ВМ:

```bash
ssh root@185.37.228.128 'grep ^ADMIN_PASSWORD= /opt/exam-tutor/.env.docker'
```

**Тестовые пользователи** (созданы `smoke_e2e_v2.py` на ВМ; пароль `Password123!`): `v2_student_1798035025_2ccdd@example.com`, `v2_parent_1798035025_2ccdd@example.com` и др. В конце E2E привязка отозвана; у ученика осталась входящая заявка от другого E2E-родителя — её можно отклонить в Profile. Для чистой проверки зарегистрируйте новый аккаунт в приложении.

## 2. Что развёрнуто

- Docker 29.1.3 (уже был на ВМ) + `docker-compose-v2` 2.40.3 (установлен из `jammy-updates/universe`).
- `/opt/exam-tutor`: `backend/`, `docker-compose.yml`, `.env`, `.env.docker`. Исходники — из коммита `d2142db` (аудит заданий; git archive); Docker-сборка на ВМ из slim-`requirements.txt` (без `fastembed`, `onnxruntime`, `pgserver`, `pytest`) — образ `exam-tutor-backend:local` заметно меньше.
- `docker compose --env-file .env.docker up -d --build`: **postgres 16, redis 7, qdrant, backend — healthy**.
- Порты: backend `0.0.0.0:80 → 8000`; PostgreSQL `127.0.0.1:55433`; Qdrant `127.0.0.1:6334`; Redis только внутри compose-сети. Порт 443 занят существующим `amnezia-xray` — **не трогали**.
- Entrypoint: ожидание PostgreSQL → `alembic upgrade head` (0001 → 0002_extension_v2 → 0003_attempt_reasoning) → `scripts.seed_content` (31 задание, 15 тем, 3 плана, 37 skill_nodes, 51 task_skill_link, 7 verification rules, admin создан) → RAG ingest → uvicorn. `billing_reconcile` выполняется при старте.
- **RAG:** `EMBEDDING_PROVIDER=hash`, `RAG_SCORE_THRESHOLD=0.05`; Qdrant collection `exam_tutor_knowledge` — 6 документов / 52 чанка. Hash выбран из-за 1 vCPU/970 MiB RAM и 2.7 ГБ свободного диска: fastembed/onnxruntime на этой ВМ не устанавливались. Семантика поиска слабее, чем у fastembed (см. RAG.md); для теста приложения источники работают.
- **AI:** `AI_PROVIDER=deepseek`, `DEEPSEEK_MODEL=deepseek-flash`, ключ передан из локального `.env` (не в git, не в логах). Live-диалог тьютора проверен через публичный URL.
- **Биллинг:** `BILLING_PROVIDER=mock`; цены тарифов `null`/placeholder; реальный Google Play не подключён. Админ-панель использует сгенерированный `ADMIN_PASSWORD`.
- Секреты на ВМ: новые `SECRET_KEY`/`JWT_SECRET`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `ADMIN_PASSWORD`, `GOOGLE_PLAY_WEBHOOK_SECRET` (не совпадают с локальными); `.env`/`.env.docker` — mode 600, каталог 700.

### Docker-исправление при первом запуске

`git archive` на Windows отдал `backend/entrypoint.sh` с CRLF → контейнер падал `exec /usr/local/bin/entrypoint.sh failed: No such file or directory` (фактически не находился интерпретатор `/bin/sh\r`). В деплое 2026-12-24 CRLF снова проявился. Надёжный способ: локально нормализовать `backend/entrypoint.sh` (Python: заменить `\r\n`→`\n`), проверить `file` = LF, скопировать `scp` и пересобрать образ. **Не использовать `tr -d "\r"`**: в shell это может удалить буквы `r` (получилось `pintf`). После правки `git archive` — проверять `file backend/entrypoint.sh` и `grep -c printf backend/entrypoint.sh` до сборки.

## 3. Проверка стенда (фактические прогоны через интернет)

С локальной машины (`193.32.179.108`), т.е. по публичному пути, не через localhost:

- `GET http://185.37.228.128/readyz` → `{"status":"ready","checks":{"database":true,"redis":true,"qdrant":true,"ai_configured":true}}`.
- `GET /admin/` → 200 (SPA, CSP); `GET /admin/assets/Examtutor-phone.apk` → 200, 21 571 231 байт, SHA-256 совпал с локальным (`DAD1EC96…FA163`).
- **`scripts/smoke_e2e.py`** против `http://185.37.228.128` → **RESULT: ALL PASS** (`data/logs/vm-smoke-e2e-baseline.log`): регистрация, диагностика, план, live DeepSeek тьютор, RAG-поиск (hash), refresh rotation, readiness, удаление.
- **`scripts/smoke_e2e_v2.py`** против `http://185.37.228.128` → **RESULT: ALL PASS (v2)** (`data/logs/vm-smoke-e2e-v2.log`): семья/согласие/404/403/revoke, адаптивная диагностика, live DeepSeek, история родителя/ученика, AI-жалоба, поддержка, админка/RBAC, тарифы/mock checkout/refund/reconcile, verification (programmatic override).
- **Android phone APK** установлен на `emulator-5556` (чистая установка после `pm clear`), вход `v2_student_…@example.com` → Home загрузил данные с ВМ (168 дней до экзамена, 2 решённых, 60% точности, план, pending-заявка родителя). Это подтверждает, что APK ходит на публичный IP, а не на `10.0.2.2`. Первый холодный старт на перегруженном эмуляторе занял ~1 минуту; на реальном телефоне ожидаемо быстрее.
- **Аудит заданий и исправления (2026-12-24):** `qa/audit_tasks.py` против `http://185.37.228.128` → **31 задание, 0 issues** (`data/logs/task-audit-vm-fixed.log`): все верные ответы приняты, неверные отклонены, 17 пограничных форматов (включая `3.91`→false, `2,3`→false, дубли корней→false), 4 open-response с отдельным `reasoning` → true, без `reasoning` → 422. На ВМ: `alembic current` → `0003_attempt_reasoning (head)`, `seed_verification_rules --force` обновил 3 правила; новый phone APK залит в контейнер и сверен по SHA-256. Подробно — [TASK_AUDIT.md](TASK_AUDIT.md).


## 4. Установка на телефон

1. Откройте на телефоне `http://185.37.228.128/admin/assets/Examtutor-phone.apk` (или скачайте файл с компьютера и передайте на телефон).
2. Разрешите установку из неизвестного источника для браузера/файлового менеджера. APK — **debug-подпись** (проектный `android/debug.keystore`), не Play-релиз.
3. Откройте ExamTutor → «Регистрация» (или войдите тестовым пользователем). Приложение обращается к `http://185.37.228.128/api/v1/`.
4. Для повторной сборки под другой адрес: `cd android; .\\gradlew.bat --no-daemon --no-watch-fs assembleDebug "-Pexamtutor.apiBaseUrl=http://185.37.228.128/api/v1/"`; для нового IP добавьте его в `android/app/src/debug/res/xml/network_security_config.xml` (debug only).

## 5. Эксплуатация

```bash
ssh root@185.37.228.128
cd /opt/exam-tutor
docker compose --env-file .env.docker ps
docker compose --env-file .env.docker logs --tail=100 backend
docker compose --env-file .env.docker restart backend
docker compose --env-file .env.docker down          # остановить (данные в named volumes сохранятся)
docker compose --env-file .env.docker up -d         # поднять снова
docker compose --env-file .env.docker exec backend python -m scripts.billing_reconcile
```

- Данные: named volumes `exam-tutor_pgdata`, `_redisdata`, `_qdrant_storage`, `_uploads`, `_modelcache`. `docker compose down -v` уничтожит тестовые данные.
- Логи entrypoint/uvicorn — `docker compose logs backend`; при первом запуске был CRLF entrypoint (исправлено).
- Обновление кода: загрузить новый `git archive` в `/opt/exam-tutor`, нормализовать `*.sh` (LF), `docker compose --env-file .env.docker up -d --build`.
- APK, положенный в контейнер через `docker cp ...:/app/admin_web/Examtutor-phone.apk`, исчезнет при пересоздании контейнера; после обновления положите его снова (или добавьте volume/bind-mount для `admin_web`).

## 6. Безопасность и ограничения стенда

- **Публичный HTTP (порт 80), без TLS.** Логин/пароль, JWT и сообщения передаются в открытом виде; подходит только для короткого теста. Не вводите реальные пароли/персональные данные. Для постоянного доступа нужен HTTPS-домен/сертификат (443 занят xray; варианты: отдельный домен/порт или reverse-proxy с TLS) и смена ключей/паролей.
- **Порт 80 открыт всему интернету**; админка `/admin/` тоже доступна публично (защищена паролем; 2FA нет). Postgres/Qdrant опубликованы только на `127.0.0.1`; Redis — только внутри compose-сети. UFW на ВМ неактивен; iptables INPUT по умолчанию ACCEPT, но новых публичных портов, кроме 80 (и уже существовавшего 443 xray), мы не открывали.
- **Host key ВМ изменился** по сравнению с прежней записью в `C:\\Users\\expro\\.ssh\\known_hosts` (старый ED25519 `SHA256:JuZIAB…`, сервер предъявил `SHA256:LAHPv1Vi/SJgOTSHemdyn0X99ZQn38C/uzsphGjsyX0`). SSH-клиент отказался подключаться; для этого деплоя новый ключ принят в **отдельный** файл `data/ssh_known_hosts_vm` (глобальный `known_hosts` не изменялся). Ключ `~/.ssh/id_ed25519` принят сервером. Если вы не переустанавливали ВМ и не меняли её host key — не доверяйте стенду и проверьте машину.
- **Не production:** `APP_ENV=development`, mock-платежи, hash-эмбеддинги, debug APK, тестовые данные; AI-квоты/cost guard работают по планам, но нагрузочно не проверялись; Google Play/RTDN не подключены; бэкапов/мониторинга/автозапуска после перезагрузки ВМ (restart policy `unless-stopped` у контейнеров есть) нет; юридическая часть (152-ФЗ, согласия несовершеннолетних, оферта) не проверялась.
- DeepSeek-ключ хранится в `/opt/exam-tutor/.env` (mode 600) и используется на ВМ; после теста рекомендуется перевыпустить его в кабинете DeepSeek и заменить. Доступ к ВМ — только по SSH-ключу; root-пароль не менялся.
- Для реального пилота: отдельный домен + TLS, закрыть админку по IP/VPN/2FA, реальные тарифы и Play Billing, бэкапы, мониторинг, ротация секретов, аудит безопасности.

## 7. Локальные артефакты деплоя

- `data/logs/vm-deploy-build.log`, `vm-deploy-restart.log` — сборка/запуск на ВМ;
- `data/logs/vm-smoke-e2e-baseline.log`, `vm-smoke-e2e-v2.log` — E2E через публичный URL;
- `dist/Examtutor-phone.apk` — APK для телефона (URL ВМ); `dist/Examtutor-debug.apk` — эмуляторная сборка (`10.0.2.2:8000`);
- `docs/assets/v2-*` — скриншоты UI v2 (сняты на эмуляторе против локального Docker-стенда до переезда на ВМ).
