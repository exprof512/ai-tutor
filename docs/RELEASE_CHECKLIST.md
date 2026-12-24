# Release 1.0 «ЭкзамТьютор» — чек-лист приёмки

Дата: 2026-12-24. Ветка: `release/1.0.0`. Статус: **Release Candidate / НЕ опубликован**.
Отметка `[x]` — фактически проверено в этой итерации; `[ ]` — не сделано/не проверено или требует
владельца. Не превращайте `[ ]` в `[x]` без выполнения и доказательства.

## 1. Git и границы работ

- [x] `main` = `96ba86e` (чистый, синхронизирован с `origin/main`); рабочее дерево перед стартом
      было чистым — коммитить было нечего.
- [x] Создана ветка `release/1.0.0` от `main`; работа ведётся только в ней, `main` не изменялся.
- [x] Package name/applicationId `ru.examtutor.app` и debug-ключ не менялись; release-ключ не
      создавался и не подменялся.
- [x] Секреты (`.env`, `.env.docker`, release-keystore, токены) не добавлены в git; проверка
      tracked-дерева на `sk-…` — чисто.
- [ ] Финальный code review владельцем; push ветки/PR — см. итог задачи; слияние в `main` не
      выполнялось.

## 2. Бренд, русский язык и бесплатность

- [x] Пользовательское имя «ЭкзамТьютор» / «ЭкзамТьютор — подготовка к ОГЭ и ЕГЭ»: launcher label,
      splash, onboarding, auth, профиль, поддержка, каталог, история, тьютор, admin SPA, source
      labels (31 задание), подписи Verification/RAG, AI-промпты, подсказки/ошибки.
- [x] В пользовательском UI Android/backend/admin убраны `ExamTutor`, `MVP`, `Original`,
      `Demo/Test`, `AI-тьютор`, `Жалоба на ответ AI` (внутренние technical ids/package/log names
      сохранены осознанно).
- [x] Позиционирование «персональный ИИ-репетитор по математике…» отражено в онбординге/сплэше/
      дисклеймере; предмет только «Математика», другие предметы не заявлены доступными.
- [x] Платежи/подписки выключены: `BILLING_ENABLED=false` (base/prod compose, staging VM);
      `/api/v1/billing/*`, `/api/v1/admin/plans|subscriptions|billing/reconcile` → 403
      `billing_disabled`; reconcile не запускается; старые подписки игнорируются; бесплатные
      лимиты — 30 AI/день, 600/мес, 10 диагностик/мес, 200 попыток/день, 5 детей, история 3650 дн,
      cost cap $0.15/день (настраиваются `FREE_*`).
- [x] Android: удалены точки входа в биллинг (профиль, вкладка родителя, 402-CTA); 402-подсказки
      нейтральны; dormant `BillingScreen`/billing API не достижимы из UI; support-категория
      «Оплата и подписка» убрана.
- [x] Admin: вкладки «Тарифы/Подписки» скрыты, overview без платёжных карточек/экспорта платежей;
      `BILLING_ENABLED` на фронте false.
- [x] FREE-режим на ВМ проверен: `/healthz` version 1.0.0, `service=ekzamtutor-api`;
      `/billing/plans` и `/admin/plans` → 403; аудит 31 задания прошёл (лимит 200, не 10);
      source labels в БД — «ЭкзамТьютор · авторское задание».

## 3. Backend: функции, ошибки, безопасность

- [x] Регистрация/вход/refresh/logout/восстановление сессии: существующие тесты + ручной вход в
      staging-приложении; удаление аккаунта — существующий endpoint + тесты; recovery пароля/email
      подтверждение — **не реализовано** (см. KNOWN_LIMITATIONS).
- [x] Диагностика, план, каталог, попытки, история, семья, поддержка, отзывы, AI-жалобы,
      Verification Engine: 338 backend-тестов passed. Аудит 31 задания: 0 issues (локально + ВМ).
- [x] Удаление диалога тьютора: `DELETE /api/v1/tutor/sessions/{id}` (только владелец; чужая →
      404); сообщения удаляются, попытки отвязываются (`tutor_session_id=NULL`); тест
      `test_delete_tutor_session_owner_only_and_detaches_attempts`; UI-проверка на staging.
- [x] AI-ошибки/таймауты/повторная отправка/guard-ы: существующие тесты; живой DeepSeek-диалог
      ранее; при недоступности AI — `ai_unavailable` 503 и понятные сообщения. Стриминг/отмена
      генерации — не поддерживаются (честно в UI/доках).
- [x] `APP_ENV=production/staging`: запрет `AI_PROVIDER=scripted`, пустого DEEPSEEK_API_KEY,
      `CORS=*`, слабого JWT; `/docs`/`/openapi.json` отключены в production; `safe_summary` без
      секретов.
- [x] Бесплатный режим и лимиты: тесты `test_release_1_0.py` (игнор активной Pro-подписки;
      лимиты из настроек; 403 на billing; neutral 402-сообщения; checkout guard).
- [x] `docker compose prod config` — валиден; наружу только nginx 80/443; БД/Redis/Qdrant/backend
      не публикуются (проверено `config --format json`).
- [x] backup/restore/healthcheck/cron — `bash -n` OK; **на RF staging 194.226.121.192**: backup
      (SHA-256 проверен), cron backup 03:30 UTC + healthcheck каждые 5 мин установлены, restore
      фактически выполнен (safety backup, БД восстановлена, `/readyz` 200), logrotate настроен;
      offsite-бэкапы и внешние алерты — не настроены; production-overlay restore — не проверялся.
- [x] Защита API: rate limiting (Redis/in-memory), body limit, JWT rotation, RBAC, ownership-404,
      AI cost/usage, security headers/CSP в admin; пентест/независимый аудит — **не проводился**.
- [x] PII: email/display_name/контакты не отправляются в DeepSeek (проверено по коду AI-слоя:
      передаётся учебный контекст/сообщения/источники); карта потоков — `PRIVACY_DATA_MAP.md`.
- [ ] Юридическая проверка 152-ФЗ/РКН/несовершеннолетних/DeepSeek DPA/локализации; согласия и
      возрастной gate; retention/DSAR; удаление вложений из storage — **блокеры**.
- [ ] 2FA админки, ограничение `/admin/` по IP/VPN, аудит чтения — нет.
- [ ] Реальная ротация секретов/ключей после тестов; production-секреты создать.

## 4. Android: качество и функциональность

- [x] Jetpack Compose, навигация, тёмная/светлая тема, KaTeX, обработка клавиатуры/back/поворота —
      существующая база; в этой итерации UI-прогон staging APK: онбординг → вход → профиль →
      история → удаление диалога.
- [x] Убраны биллинг-экраны/вкладки/CTA; support-категория оплаты; бренд/русские тексты;
      placeholder/helper форматов ответа; early-stop текст «до 10 вопросов».
- [x] Open-response: многострочное «Решение и рассуждение» + итоговый ответ; пустое рассуждение
      не отправляется; результат/история показывают рассуждение и ручную проверку критериев.
- [x] Удаление диалога: иконка в истории диалога → подтверждение → удаление; возврат в историю
      с автообновлением (`LifecycleEventEffect ON_RESUME`) — проверено на RF-стенде: счётчик 1→0,
      запись «С тьютором» исчезла без ручного обновления; ошибка удаления показывается.
- [x] Unit-тесты: **29 passed** (domain); `assembleStaging`, `assembleRelease`, `bundleRelease`
      — BUILD SUCCESSFUL (см. `data/logs/android-learning-release-build.log`).
- [x] Release/build config: `versionCode=10000`, `versionName=1.0.0`; staging `.staging` +
      debug-подпись + HTTP-IP только в staging/debug; release HTTPS-only, `isDebuggable=false`;
      `API_BASE_URL` из единого параметра; release с `http://` отклоняется; пустой URL → понятная
      ошибка без сети; signing config из env/`gradle.properties` (без секретов в git).
- [x] `aapt2 dump badging`: label «ЭкзамТьютор», permissions только INTERNET/ACCESS_NETWORK_STATE
      (+AndroidX internal); `apksigner`: staging подписан debug, release — unsigned; AAB unsigned.
- [x] `lintRelease` — BUILD SUCCESSFUL; **0 errors / 24 warnings** (GradleDependency 18,
      AndroidGradlePluginVersion 4, ObsoleteSdkInt 1, DataExtractionRules 1); отчёт
      `android/app/build/reports/lint-results-release.*`, лог `data/logs/android-release1-lint.log`.
      Warnings не исправлены (в основном версии зависимостей); не заявлять «lint clean».
- [ ] Release APK/AAB с release-подписью и HTTPS-URL — **заблокировано** (ключ/домен).
- [ ] Ручной smoke **release**-сборки на устройстве (невозможен без подписи/URL); полный UI-прогон
      всех экранов на staging после ребрендинга (родитель, поддержка/отзывы, диагностика, тьютор,
      ошибки, светлая тема, поворот/фон, большой шрифт) — не выполнялся; проверены онбординг,
      вход, профиль, история, удаление диалога (+автообновление списка); см. TESTING §12.3.
- [ ] Инструментальные/Compose UI-тесты, CI — нет.
- [ ] R8/minify — выключен; release не проверялся на устройстве.

## 5. Инфраструктура и production

- [x] `docker-compose.prod.yml`, `.env.production.example`, `.env.staging.example`,
      nginx-шаблон+security headers, `scripts/release/*`, `docs/DOMAIN_SETUP.md`,
      `docs/PRODUCTION_OPS.md`; compose config валиден; скрипты `bash -n` OK.
- [x] Free-mode env pass-through в base compose (`BILLING_ENABLED`, `FREE_*`, APP_VERSION/NAME);
      staging VM обновлена (код, compose, env; без потери данных).
- [ ] Домен/DNS/TLS/сертификат; 443-конфликт с xray; production-запуск; HTTPS-smoke.
- [ ] Backup/restore на копии, offsite, cron --apply, внешний мониторинг/алерты; проверка
      автопродления сертификата.
- [ ] Production-ресурсы (1 ГБ RAM + fastembed), логирование/retention, проверка контейнеров после
      reboot.
- [ ] Бэкап/восстановление существующих staging-данных на ВМ не выполнялись (риск: нет резервной
      копии перед production-миграциями; staging-данные тестовые).

## 6. Документы

- [x] `RELEASE_1_0_PLAN.md`, `RELEASE_CHECKLIST.md`, `DOMAIN_SETUP.md`, `PRODUCTION_OPS.md`,
      `KNOWN_LIMITATIONS.md`, `STORE_PUBLICATION.md`, `PRIVACY_DATA_MAP.md`, `DEPLOYMENT.md`
      (обновлён), `TESTING.md §11–12`, `README.md`, `CONTENT_PROVENANCE.md`, `DATABASE.md`, `API.md`,
      `docs/openapi.json` (106 paths), `TASK_AUDIT.md` (предыдущая итерация).
- [x] Юридические черновики: `PRIVACY_POLICY_DRAFT.md`, `TERMS_OF_USE_DRAFT.md`,
      `PERSONAL_DATA_CONSENT_DRAFT.md`, `ACCOUNT_DELETION.md`, `SUPPORT_CONTACTS.md` — с
      placeholders и блокерами, без выдуманных реквизитов/контактов/доменов.
- [ ] Заполнить реквизиты оператора, контакты, домен; утвердить юристом; опубликовать публичные
      URL; получить согласия/возрастной gate (код).
- [ ] Обновить `docs/SECURITY.md`/`FAMILY_PRIVACY.md`/`ARCHITECTURE.md`/`DEPLOYMENT.md` по всем
      расхождениям, найденным в `PRIVACY_DATA_MAP.md` §12 (RBAC/файлы вложений/ретенция/152-ФЗ);
      часть исторических разделов может быть устаревшей — приоритет у кода и этого чек-листа.

## 7. Тесты и артефакты (фактические)

- Backend: **357 passed** (2026-12-24, 82.05 s, `data/logs/pytest-learning-full.log`) — включая
  `test_delete_tutor_session_owner_only_and_detaches_attempts`.
- Android: **29** domain unit-test passed; `assembleStaging` / `assembleRelease` / `bundleRelease`
  BUILD SUCCESSFUL; `lintRelease` — 0 errors / 24 warnings; staging APK установлен/запущен на
  эмуляторе (VM staging), удаление диалога и автообновление истории проверены.
- Аудит заданий: `qa/audit_tasks.py` — 31 задание, **0 issues** против free-mode RF-ВМ
  (`data/logs/task-audit-rf2.log`, fastembed RAG + live DeepSeek; ранее также `task-audit-vm-release1.log`).
- Артефакты: `dist/ekzamtutor-1.0.0-staging.apk` (21 714 081 Б, debug, SHA-256 `88bfadf4…62a406`; RF-сборка под `194.226.121.192`, файл скачан по публичному URL и SHA совпал), `dist/ekzamtutor-1.0.0-release-unsigned.apk` (13 995 514 Б, SHA `466a6065…eb09`), `dist/ekzamtutor-1.0.0-release-unsigned.aab` (13 618 668 Б, SHA `439f8689…bca6`); `dist/SHA256SUMS`.

## 8. Go / No-Go

**Текущее решение: NO-GO для публикации.** Release 1.0 как кодовая база/RC готов к дальнейшей
приёмке, но публичный запуск заблокирован: домен/HTTPS, release-ключ, юридические документы и
согласия/возрастной gate, публичные URL, аккаунты магазинов, production backup/restore и
независимый security-аудит. **GO для внутреннего тестирования staging APK** на тестовых данных.
Публикация — только после закрытия блокеров и явного разрешения владельца.

## 9. RF-стенд 194.226.121.192 и очистка прежней ВМ (2026-12-24)

- [x] Новая ВМ в РФ `root@194.226.121.192`: Ubuntu 26.04.1 LTS, 2 vCPU, 1.9 GiB RAM + 2 GiB swap,
      28 GiB; установлены `docker.io` 29.1.3, `docker-compose-v2` 2.40.3, cron, fail2ban;
      ufw active (22/80/443); Docker/cron/fail2ban enabled; лог-ротация Docker и logrotate.
- [x] Проект развёрнут в `/opt/exam-tutor` (архив Release 1.0 + staging-правки): PostgreSQL 16,
      Redis 7, Qdrant, backend :80; `APP_ENV=staging`, `BILLING_ENABLED=false`,
      **`EMBEDDING_PROVIDER=fastembed`** (6 документов/52 чанка), live DeepSeek; seed 31 задания.
- [x] `/healthz` version 1.0.0; `/readyz` все true; `/admin/` 200; admin login 200; billing/admin
      plans → 403; регистрация/вход; аудит 31 задания — 0 issues; staging APK (RF) на эмуляторе:
      вход, профиль без биллинга, история, удаление диалога с автообновлением.
- [x] Backup и restore фактически проверены; cron backup/healthcheck; отчёт:
      [`RF_VM_DEPLOYMENT.md`](RF_VM_DEPLOYMENT.md). Offsite/внешние алерты/HTTPS — нет.
- [x] Перезагрузка ВМ: Docker/cron/fail2ban/ufw/swap и стек поднялись, `/readyz` 200, данные/APK
      на месте.
- [x] **Прежняя ВМ `185.37.228.128` очищена:** удалены все 4 контейнера `exam-tutor-*`, volumes
      `exam-tutor_*`, network `exam-tutor-backend`, образ `exam-tutor-backend:local`, базовые
      образы и `/opt/exam-tutor`; проверено — остались только `amnezia-xray` (443) и его данные,
      `/opt/amnezia`, `/opt/containerd`; `exam-tutor`-следов нет.
- [ ] Production по-прежнему NO-GO: нет домена/HTTPS, release-ключа, юридической готовности,
      согласий/возрастного gate, публичных URL, аккаунтов магазинов, offsite/внешнего мониторинга.

## 10. Learning-flow fix (Release 1.1, 2026-12-24) — выполнено

- [x] Вопрос/просьба о помощи отделены от ответа (`intents.py`): «не понимаю» не увеличивает
      `attempts`, не создаёт `TaskAttempt`/ошибку, не вызывает Evaluator/Verification; ответ —
      следующий шаг авторской помощи. `solve_request` («сдаюсь/покажи решение») не проверяется.
- [x] Лимиты: 3 попытки ответа; 3 шага помощи в learning (максимум 1 «Объясни»); 2 шага в practice;
      после лимита — детерминированная граница без AI-вызовов и без роста счётчиков; повтор не
      плодит сообщения.
- [x] «Разобрать решение» (`action="solve"`): подтверждение в Android; детерминированный
      проверенный разбор + эталон; `solution_shown`; не считается попыткой/решённой задачей; сессия
      закрывается; доступно `rewind`.
- [x] Эталон больше не утекает на 1–2-й неверной попытке: `verification=null` у промежуточных
      `text`-ответов (включая старые сохранённые сообщения при сериализации); карточка «Проверка
      ответа» в UI — только для `solution`/верного ответа. `0/1` неверные — без `-25`.
- [x] Android: счётчики «Попытки X из 3 · Помощь Y из 3» вместо «Прогресс решения N%» и «Шаг N»;
      подписи про помощь; кнопка «Разобрать решение» с диалогом; placeholder «Твой ответ или
      вопрос…»; `can_hint/can_explain/can_solve` из API.
- [x] Тесты: backend **357 passed** (19 новых в `test_tutor_learning.py`); live E2E на
  `194.226.121.192` (3 помощи → 0 попыток; 1–2 ошибки без эталона; 3-я → разбор; solve; explain);
  Android **29 unit passed**, lint **0 errors / 24 warnings**, staging/release/AAB
  BUILD SUCCESSFUL; UI-прогон на эмуляторе (помощь, лимит помощи, неверный ответ без эталона,
  диалог разбора → разбор с эталоном) — см. `TESTING.md §14`.
- [x] Задеплоено на RF-стенд `194.226.121.192` (backend пересобран/перезапущен, новый staging APK
  `88bfadf4…62a406` опубликован); production-публикация не выполнялась (домен/TLS/ключ/юрист — как
  прежде).
- [ ] Полный UI-прогон 3 неверных попыток и practice-режима на устройстве; кириллический ввод
  через UI-автоматизацию ADB — ограничение инструмента, не приложения (фразы проверены API).
