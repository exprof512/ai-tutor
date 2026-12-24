# Тестирование и приёмка: MVP и расширение 1.1

Дата прогона MVP: **2026-12-23**. Окружение: Windows 11 x64, PostgreSQL 16 через pgserver (локально), Qdrant embedded, AI `scripted`, Android Emulator API 35 (`emulator-5556`, AVD-копия `examTutorLead`), Android 15, 1080×2400. На момент MVP Docker и ключ DeepSeek отсутствовали. **Обновление 2026-12-23:** live DeepSeek smoke выполнен; Docker Desktop установлен; расширение 1.1 реализуется/проверяется — его статус и доказательства ведутся в **§9** (не смешивать с MVP-результатами §1–8).

## 1. Итоговая сводка

| Проверка | Результат | Доказательство |
|---|---|---|
| Backend pytest | **137 passed** (3.69 s) | `backend/tests/*`; см. §2 |
| HTTP E2E (`scripts/smoke_e2e.py`) | **ALL PASS** (включая проверки strengths и отсутствия дубля «Верно!») | `data/logs/lead-smoke-final-latest.log` (последний код на :8001; `lead-smoke-final.log` — первый прогон); см. §3 |
| Android debug build | **BUILD SUCCESSFUL** | APK `dist/Examtutor-debug.apk` (20 028 009 байт, финальная пересборка с полировкой), `BUILD SUCCESSFUL in 1m 48s` |
| Android UI на эмуляторе | **Основной сценарий пройден вручную/через adb** | 14 скриншотов в [`docs/assets/`](assets/); см. §4 |
| Android unit-тесты (domain) | **13 passed, 0 failures** | `android/domain/src/test/.../RulesTest.kt`; `:domain:test` BUILD SUCCESSFUL |
| RAG: fastembed retrieval | **Проверен** (отдельный прогон) | similarity 0.743 / 0.294 / 0.448; `/rag/search` на живом backend вернул официальный чанк |
| Инфраструктура | **PASS статически** (109 checks, 0 ошибок, 3 предупреждения) — на момент MVP | `scripts/validate_infra.py`; `docker compose up` тогда **не запускался**; обновление — §9 |
| DeepSeek live smoke | **OK** (обновлено 2026-12-23): `deepseek-flash`, evaluator, 2335 токенов, ≈$0.0007743, 1.239 с | `data/logs/deepseek-live-smoke.log`; **один вызов**, не полный E2E — §9 |
| Расширение 1.1 (v2) | **Принято** (см. §9) | backend 330 passed (2026-12-23); после аудита 2026-12-24 — **331 passed**, Android 29 passed, E2E v2 ALL PASS, Docker Compose healthy, live DeepSeek, verification/billing/admin/RBAC — §9, §11 |
| Независимый security-аудит / Android QA | **Не завершены** (субагенты остановлены лимитом квоты провайдера) | ручные проверки ниже; см. §7 |

## 2. Backend: 137 passed

Команда (в этой Windows-песочнице нужен полный доступ к временным каталогам pytest; в обычном терминале достаточно `pytest`):

```powershell
cd D:\Github\exam-tutor\backend
.\.venv\Scripts\python.exe -m pytest -q
# 137 passed in 3.69s
```

Покрытие:

- **Доменные алгоритмы — 53 теста** (`test_domain_answers.py`, `test_domain_diagnostics.py`, `test_domain_scoring.py`, `test_domain_planner.py`): нормализация ответов (decimal/integer/text/choice, дроби, запятая, минус, единицы, tolerance, NaN/мусор), адаптивный выбор (темы/сложность/исчерпание/ability), mastery с затуханием, streak/dynamics/preview, readiness gating/formula/confidence/русские окончания, planner (review/gap/practice, лимиты, приоритеты, signature).
- **AI — mock HTTP + guards + service**: JSON mode, модель, `thinking: disabled`, usage/стоимость, retry-политика (408/429/5xx/Retry-After; без ретраев 401/402/400), валидация Pydantic, корректирующий повтор, роли, answer-leak guard, URL allowlist, sanitization.
- **RAG — 37 тестов**: нормализация, allowlist, SHA/манифест, длины, Qdrant store (фильтры, bad URL, count/upsert), RAGService (topic-first, fallback, sources, sanitization, prompt injection), идемпотентность.
- **Tutor state**: прогресс/help level/лимиты/порог разбора/rewind-снимки.

Исправления, найденные при прогоне: отфильтрован недопустимый `source_url` уже на уровне Qdrant-store; fallback-порог общих чанков; тесты RAG приведены в соответствие с контрактом; `pytest.ini` отключает cacheprovider и задаёт `.pytest_tmp`.

## 3. HTTP E2E — ALL PASS

```powershell
# backend уже запущен на :8000 с seed и RAG-коллекцией
backend\.venv\Scripts\python.exe scripts\smoke_e2e.py
# RESULT: ALL PASS
```

Проверено по реальному HTTP (финальный лог `data/logs/lead-smoke-final-latest.log`; последние backend-правки проверены на отдельном процессе :8001 с тем же PostgreSQL и копией Qdrant; основной :8000 остаётся для демо):

1. `/readyz` 200; `register` 201; `me`; `PUT profile` (ОГЭ, цель 24, 45 мин, дата 2027-06-09).
2. Каталог: 14 ОГЭ заданий, фильтр по теме/сложности; `TaskDetail` **не содержит** `correct_answer`/`solution`/`hint_planner`.
3. Диагностика: 10 адаптивных вопросов, 9/10 верно (одна намеренная ошибка), `readiness_percent=83`, уровень high; план создан (7 пунктов), `POST /study-plan/refresh` 200.
4. До попыток: readiness `insufficient_data`, `percent=null`, basis «Нужно ещё 10 попыток»; попытки и эффективность обновляются; после первых 4 попыток — всё ещё `insufficient_data` («Нужно ещё 6 попыток»).
5. Попытки: неверный ответ 0 на задание с эталоном 570 → `is_correct=false`, `error_type=unknown`, эталон/решение возвращены **после** отправки; верный ответ 4,2 → `true`, `plan_updated=true`, mastery темы обновилась.
6. Тьютор (learning): создание 201; неверный ответ → attempts 1, progress 25, help level 1, наводящий вопрос, **эталон не раскрыт**; hint → hints_used 1, progress 35, «Подсказка»; explain → hints_used 2, progress 40, объяснение + проверочный вопрос; rewind → attempts 1, hints_used 1, progress 35, сообщение объяснения удалено; верный ответ → `solved`, progress 100; список сессий работает.
7. Чужой доступ: другой пользователь не читает/не пишет в чужую tutor-сессию и не читает чужой результат диагностики (404); удаление второго пользователя не затронуло первого.
8. RAG `/rag/search`: вернул официальный чанк про 235 минут с `https://doc.fipi.ru/oge/...`; URL прошли allowlist.
9. Refresh rotation: старый refresh после ротации → 401; новый работает; logout → refresh 401.
10. **Readiness после 10 активных попыток**: `status=available`, `percent=75`, `level=high`, `confidence=low`, basis «10 попыток по 7 темам; 8 верных; диагностика: 83%…»; поля прогноза балла нет (`predicted_exam_score` отсутствует), disclaimer присутствует.
11. Logout 204; удаление аккаунта 204; повторный login → 401.
12. После финальных правок: `strengths` в результате диагностики непусты (даже при короткой диагностике); сообщение об успехе тьютора не содержит дубля «Верно! Верно!»; `RESULT: ALL PASS`.

Ограничение E2E: для автоматических ответов на диагностику скрипт читает эталоны из `backend/content/tasks.json` (QA-приёмка), сопоставляя по детерминированному UUID5 — API до отправки эталоны не отдаёт. Проверка rate limiting, SQL-injection и 413 в этот HTTP-скрипт не входят (см. §7).

## 4. Android: сборка и UI-сценарий

### Сборка

```powershell
pwsh -File scripts\build_android.ps1
# или: cd android; GRADLE_USER_HOME=...; .\gradlew.bat --no-daemon --no-watch-fs assembleDebug
```
- **BUILD SUCCESSFUL**; APK 20 028 009 байт; `applicationId ru.examtutor.app`; debug-подпись — проектным `android/debug.keystore` (сгенерирован keytool, не секрет), т.к. `C:\Users\expro\.android` read-only.
- Установка: `adb -s emulator-5556 install -r dist\Examtutor-debug.apk` → Success; Activity запускается, `mCurrentFocus=ru.examtutor.app/.MainActivity`; fatal exceptions в logcat нет.
- Приложение стартует на onboarding (3 слайда). Эмулятор — Android 15, 1080×2400, системная светлая/тёмная тема.

### Пройденный сценарий (фактические действия на `emulator-5556`)

| Шаг | Результат | Скриншот |
|---|---|---|
| Splash → Onboarding | Бренд-экран, 3 слайда, «Пропустить» | [01-onboarding.png](assets/01-onboarding.png) |
| Auth: «Регистрация» | Поля имя/email/пароль; введены `Anna`, `anna2612@example.com`, пароль; создан аккаунт | [02-registration.png](assets/02-registration.png) |
| Выбор экзамена | ОГЭ выбран, «Продолжить» | — |
| Выбор предмета | Математика «Выбрано»; русский/физика/информатика — «Скоро» | — |
| Цель | Цель 24, дата 23.06.2027 (+6 мес.), 45 мин; «Сохранить и продолжить» → диагностика | — |
| Диагностика, 10 вопросов | Таймер 15:00, адаптивные вопросы (topic/№/сложность), формулы KaTeX, варианты и ввод; ответы: 3.9, выбор «2», 15, 10, 341, 4.2, 156, 570, 1.4, 25 | [03-diagnostic-question.png](assets/03-diagnostic-question.png) |
| Результат | 10/10, 90%, «Высокий уровень», «Открыть план» | [04-diagnostic-result.png](assets/04-diagnostic-result.png) |
| План | 7 пунктов, приоритеты, «Почему такой порядок», обновление | [05-study-plan.png](assets/05-study-plan.png) |
| Каталог | 14 заданий, поиск, фильтры, вкладки ОГЭ/ЕГЭ, карточки с источником | [06-catalog.png](assets/06-catalog.png) |
| Задание №6 | Условие с формулами, источник «ExamTutor · авторское задание», режимы, CTA тьютора | [07-task.png](assets/07-task.png) |
| AI-тьютор: приветствие | Условие + KaTeX, прогресс 10%, «Шаг 1», «Без помощи», проверенные источники, поле ввода, кнопки | [08-tutor-welcome.png](assets/08-tutor-welcome.png) |
| Неверный ответ «2» | Прогресс 25%, попытки 1, feedback «Пока неверно…», наводящий вопрос, эталон не показан | [09-tutor-wrong-answer.png](assets/09-tutor-wrong-answer.png) |
| «Подсказка» | Прогресс 35%, подсказки 1, help level «Подсказка»; ступень «общий знаменатель 12» | — |
| «Объясни» | Прогресс 40%, подсказки 2, объяснение концепции + проверочный вопрос | — |
| «Шаг назад» | Диалог подтверждения → восстановлено 35%, попытки 1, подсказки 1; объяснение удалено | — |
| Верный ответ «1.4» | `solved`, 100%, «Ответ засчитан», «Задача решена!», кнопки «К заданию/В каталог/Шаг назад» | [10-tutor-solved.png](assets/10-tutor-solved.png) |
| Прогресс | Решено 1, попытки 2, точность 50%; readiness честно `insufficient_data` с «Ещё 8 попыток» и disclaimer; график динамики; зоны роста | [11-progress.png](assets/11-progress.png) |
| Профиль (светлая) | Имя, email, цель, дата, 45 мин, тема, кнопки редактирования/выхода/удаления | [12-profile-light.png](assets/12-profile-light.png) |
| Тёмная тема | Переключение «Тёмная» мгновенно меняет всю тему; контраст/читаемость сохранены | [13-profile-dark.png](assets/13-profile-dark.png) |
| Главная (тёмная) | Приветствие, 182 дня до экзамена, цель 24, серия 1, решено 1, точность 50%, следующий шаг плана | [14-home-dark.png](assets/14-home-dark.png) |
| Кнопка «В каталог» из тьютора / нижняя навигация | Корректный сброс стека, 5 вкладок работают | — |

### Найденные и исправленные по ходу UI-дефекты

1. **Компиляция**: отсутствующие импорты (`union`, `sp`, `Radii`, `FullScreenLoading`/`AppInlineError`), smart-cast ошибки в существующих экранах, Hilt `@Inject` в новых ViewModel, `@OptIn(ExperimentalLayoutApi)` для `FlowRow` — исправлены; сборка зелёная.
2. **Подпись debug**: `validateSigningDebug` падал на read-only `C:\Users\expro\.android\debug.keystore.lock` → добавлен проектный debug-keystore и signingConfig.
3. **Сеть debug**: основной network security config запрещал cleartext (это правильно для release), поэтому добавлен debug-override только для `10.0.2.2/127.0.0.1/localhost/10.0.3.2`.
4. **Диагностика 10/10**: результат показывал «сильные темы: не выявлены» из-за порога mastery 0.75 при 1–2 заданиях на тему. Backend-логика исправлена: при отсутствии `strong` лучшие `developing` с mastery ≥ 0.6 показываются как сильные (и summary «Явных пробелов не выявлено»). **Проверено pytest; текущий запущенный процесс backend был старше этой правки и не перезапускался** (скриншот результата — до исправления).
5. **Scripted-тьютор**: «Верно! Верно!…» из-за двойного префикса; исправлено в `scripted.py`; pytest 137 passed. Скриншот `10-tutor-solved.png` — до правки. Это non-production провайдер; DeepSeek-ответы формируются иначе.
6. **Источники**: дубли одного документа в сообщении; в UI добавлена дедупликация по документу и лимит 3 (правка в коде; финальная пересборка APK — см. §5).
7. **Тексты прогресса**: «2 попыток» → плюрализация; «темы: 7 из 3» → «7 (минимум 3)» — исправлено в коде.

### Что не проверено на эмуляторе

- Режим «Экзамен» в TaskScreen (код реализован; API-путь экзаменационной попытки проверен HTTP E2E).  
- Logout и удаление аккаунта через UI (API-путь обоих действий проверен E2E; код ProfileScreen/VM реализован).  
- Редактирование имени/цели, смена экзамена через UI; восстановление после process death; поворот экрана; TalkBack/шрифт 200%; физическое устройство.  
- Release-сборка/подпись/Play.  
- Live DeepSeek и AI-ошибки 503 в реальном приложении (в E2E — scripted; экран ошибки тьютора реализован и использует `AppError`).

## 5. Android unit-тесты

Добавлен `android/domain/src/test/kotlin/ru/examtutor/domain/util/RulesTest.kt` — 13 тестов чистых правил: русская плюрализация, missing items для readiness, gating/запрет процента при insufficient_data, прогресс-бары, валидация ответа, формат ответа/процентов, лимиты practice-режима, статусы тьютора, таймер диагностики, метки заданий, диапазоны целей, даты. Запуск:

```powershell
cd android
.\gradlew.bat --no-daemon --no-watch-fs :domain:test
```
Результат: `BUILD SUCCESSFUL in 28s`, отчёт JUnit: **tests=13, failures=0, errors=0, skipped=0** (`android/domain/build/test-results/test/`), лог `data/logs/lead-domain-test.log`.

## 6. RAG и AI

- **Real fastembed** (multilingual MiniLM, 384): проверено на официальных чанках: запрос «формула дискриминанта квадратного уравнения» → 0.743 (дискриминант), 0.294 (вероятность), 0.448 (трапеция). Модель загрузилась за 1.4 с; см. также RAG.md. Артефакт: `data/rag_fastembed_evidence.json` (gitignored data).
- **Hash-эмбеддер** в локальном E2E: `/rag/search` вернул релевантный официальный чанк (235 минут) с корректным URL; tutor показывает источники (после дедупликации — до 3 уникальных документов).
- **Live DeepSeek не вызывался**; mock-тесты 137 passed; `scripts/smoke_ai.py` готов для проверки с ключом.

## 7. Безопасность и ограничения аудита

Проверено вручную/автотестами:

- эталон/решение/подсказки отсутствуют в `/tasks` и `/tasks/{id}` (HTTP E2E + тесты guard);
- чужой tutor session/diagnostic → 404; чужие данные не изменяются; удаление второго пользователя безопасно;
- refresh rotation, отзыв при logout, повторный login после удаления → 401;
- RAG URL allowlist + bad URL отбрасывается store/service (тесты + живой поиск);
- answer-leak guard, prompt-injection sanitization, Pydantic-валидация, retry-политика (pytest);
- `.env` в `.gitignore`; `.env.example` без реальных секретов; в APK нет DeepSeek-ключей; debug cleartext ограничен localhost/10.0.2.2; `allowBackup=false`; токены — DataStore+AES-GCM Keystore; логирование OkHttp — только DEBUG BASIC без тел/заголовков;
- `validate_infra.py`: 109 checks, 0 errors; compose/healthchecks/volumes/переменные согласованы; Docker runtime не проверялся.

Не проверено (честно):

- **Rate limiting под нагрузкой** (unit/код есть; отдельного HTTP-теста 429 нет), 413, SQLi-проба, fuzz валидаторов.
- **Каскад удаления на уровне подсчёта строк** (проверено поведением: логин после удаления 401; структурно — ON DELETE CASCADE).
- **Независимые security-аудит и Android QA не завершены** (субагенты остановлены лимитом квоты провайдера). Ручной QA выполнен Tech Lead; см. §4.
- **Live DeepSeek**, Docker Compose, production TLS/бэкапы/мониторинг, release APK, юридическая экспертиза — вне выполненного объёма; см. SECURITY/ROADMAP.

## 8. Воспроизведение

См. README, [ENVIRONMENT.md](ENVIRONMENT.md), [RUNBOOK.md](RUNBOOK.md). Артефакты: `dist/Examtutor-debug.apk`, `docs/assets/*.png`, `qa/android/screens/*.png`, `data/logs/lead-*.log`, `data/logs/lead-smoke-final.log`, `data/pg_server.json` (локальный DSN, не секрет), `docs/openapi.json` (экспортирован из живого backend, 72 КБ).

## 9. Расширение (v2) — финальная приёмка 2026-12-23

> Историческая приёмка v2 по состоянию на 2026-12-23. Актуальные числа, аудит всех 31 задания и исправления — **§11** (2026-12-24).

Раздел заполнен по фактическим прогонам после завершения параллельной реализации. Baseline MVP (разделы 1–8) остаётся в силе.

### 9.1. Итоговая сводка v2

| Проверка | Результат | Доказательство |
|---|---|---|
| Backend pytest (baseline + v2) | **330 passed, 0 failed, 0 errors, 80.05 s** | `data/logs/pytest-final-v2b.log`; запуск `backend\.venv\Scripts\python.exe -m pytest -q --basetemp=..\data\pytest_lead_v2` (полный доступ к temp в DSH) |
| Baseline HTTP E2E (MVP-регрессия) | **ALL PASS** | `data/logs/smoke-e2e-baseline-docker.log` — прогон на Docker Compose |
| Расширенный HTTP E2E (`scripts/smoke_e2e_v2.py`) | **ALL PASS (v2)** — 110+ проверок | `data/logs/smoke-e2e-v2-final.log` (host :8000, Docker PostgreSQL/Qdrant) и `data/logs/smoke-e2e-v2-docker-final.log` (Docker Compose backend после пересоздания из финального образа); оба зелёные |
| Live DeepSeek | **Проверен в реальном E2E**: 27 вызовов, 83 785 prompt + 5 544 completion токенов, **≈$0.015644** суммарно | `data/logs/deepseek-live-smoke.log`, `smoke-e2e-v2-*.log`, `ai_usage_logs`; модель `deepseek-flash`, prompt `1.0.0`; ключ не логируется |
| Docker Compose | **Работает** (включая пересоздание backend из финального образа): postgres/redis/qdrant/backend healthy; `/readyz` → DB=true, Redis=true, Qdrant=true, AI configured=true; данные/тома сохранились | `docker compose --env-file .env.docker ps`; логи контейнера; см. §9.3 |
| Миграции/seed | `0001 → 0002_extension_v2`; 53 таблицы (52 модели + alembic_version); 31 задание, 37 skill_nodes, 51 task_skill_links (31 primary + 20 secondary), 7 verification rules, 3 плана, admin | Применено на Docker PostgreSQL 16; seed идемпотентен (повторный запуск: 0 созданных) |
| Verification Engine | **104 passed**; x²−5x+6=0 проверяется программно, alt-форма принята, неполный набор отклонён, conflict → quality event, manual review | `tests/test_verification.py`; E2E-проверки quadratic + admin manual review |
| Billing | **28 passed**; mock checkout PRO/FAMILY, entitlements, cancel/resume/restore/refund/reconcile, платёж+возврат, экономика; Google Play — только моки | `tests/test_billing.py`; E2E billing-блок; реальный Play не проверялся |
| Family/history | **17 passed**; E2E: привязка только после согласия ученика, foreign 404, скрытие истории 403, revoke → 404, повторная заявка | `tests/test_family_history.py`; `smoke-e2e-v2-final.log` |
| Feedback/Admin/RBAC | **12 passed** (включая 20+ RBAC-отказов, SPA served/CSP, CSV); E2E: тикет→ответ→статус→уведомление, AI-report с авто-контекстом, review/feedback, manual review, audit, economics | `tests/test_feedback_admin.py`; `smoke-e2e-v2-final.log`; `node --check admin_web/app.js` |
| Android v2 | см. §9.4 | APK/скриншоты/UI-прогон |
| Независимый security-аудит / pentest | **не проводился** | только ручные/авто проверки; см. §9.5 |

**Детализация pytest по файлам:** baseline 137; `test_extension_schema.py` 9; `test_family_history.py` 17; `test_billing.py` 28; `test_diagnostic_engine.py` 23; `test_verification.py` 104; `test_feedback_admin.py` 12 → **330**. Два старых `test_rag_core` с `tmp_path` в песочнице падали из-за ACL временных каталогов; при полном доступе и чистом `--basetemp` в финальном прогоне **оба прошли** (330 passed, без исключений).

### 9.2. E2E v2 — что именно проверено (Docker Compose, live DeepSeek)

Сценарий `scripts/smoke_e2e_v2.py` (новые уникальные пользователи на каждый запуск) — **RESULT: ALL PASS**:

1. **Семья и согласие.** Регистрация student и parent (роль в ответе); parent не может сохранить профиль ученика (403); admin self-register → 422; parent отправляет запрос по email (201); ученик видит входящий запрос; до согласия parent не видит ребёнка (404), parent не может сам принять запрос; ученик принимает → active; parent видит ребёнка, overview/diagnostics/plan/mistakes/report; чужой parent → 404; скрытие истории учеником → 403 `permission_denied`, включение → снова видно; отзыв связи учеником → 204 и немедленный 404; после отзыва parent может отправить новую заявку.
2. **Адаптивная диагностика.** Student A: 8 ответов (early stop по confidence), 2 намеренные ошибки; Student B (all wrong): 8 ответов; **последовательности заданий различаются** (A: numbers-02, geometry-01, geometry-02, functions-01, …; B: geometry-01, numbers-02, numbers-01, algebra-01, …); отчёт содержит `overall_level`, `strengths`, `weaknesses`, `critical_gaps`, `skills`, `recommended_topic_order`, `recommended_sessions_per_week`, `stop_reason`, `confidence`; нет прогноза экзаменационного балла; all-wrong даёт weaknesses/critical gaps; второй `POST /diagnostics/start` на FREE → **402 `quota_exceeded`** с friendly-сообщением/upgrade; после PRO диагностика снова доступна (201). Одиночные ошибки не объявляются «слабой темой» (weaknesses пуст — педагогически корректно; слабые темы появляются при устойчивых ошибках).
3. **AI-тьютор live DeepSeek.** welcome → неверный ответ «2» → «Подсказка» → «Объясни» → верный «1.4» → `solved`, progress 100; сообщения сохраняют `provider=deepseek`, `model=deepseek-flash`, `prompt_version=1.0.0`; у welcome/оценки/подсказки/объяснения/решения есть `verification`; подсказка помечена как проверенный источник (`rule_based`), объяснение AI — не 100%; `solved` model/prompt/verification присутствуют. Квота AI и cost guard подключены в `create_session`/`post_tutor_message` (check + consume); исчерпание AI-квоты на HTTP-уровне в E2E не гонялось (дорого по live-вызовам) — покрыто unit-тестами billing и проверкой usage/лимитов после апгрейда.
4. **История и родительский доступ.** Parent history list (FREE: 7 дней, `history_limited` при обрезке); фильтр `activity_type=tutor`/`task_attempt`, поиск `q`, фильтр `result=correct`; detail tutor-сессии: 9 сообщений в хронологии (user/assistant), 2 попытки, подсказка, verification, модель/промпт, источники, длительность; parent открывает диалог; при выключенной истории — 403; student mistakes 200. UNIT-тесты дополнительно покрывают все фильтры (subject/date/topic/result/type), 402 `history_expired` для старых записей, 404 чужих.
5. **Обратная связь и поддержка.** AI-report из сообщения тьютора → 201, авто-тикет `ET-2026-…` с контекстом (message_text/sources/model/prompt_version/message_created_at), виден в `/ai-reports/mine` и `/support/tickets`; деталь тикета содержит `ai_report`; app review 5★ + feedback suggestion созданы; пользователь видит свои; поддержка: тикет с номером, ответ пользователя, ответ админа, статус `resolved`, пользователь видит ответ и статус, получает notification `ticket_reply`; админ видит очереди, модерирует отзыв (hidden→published), обрабатывает feedback и AI-жалобу; CSV-экспорт тикетов; quality events (2: `other` от user_report + `verification_conflict`); manual verification review; audit log; economics/overview; материалы.
6. **Тарифы и биллинг.** 3 плана (free/pro/family), цены `null` (placeholder, не выдуманы); FREE → PRO mock checkout (trial 7 дней) → effective plan pro, лимиты выросли (AI/day 300, diagnostics/month 20, catalog/day 200, history_days 180), usage-счётчики; cancel at period end → cancel_at_period_end=true; resume → false; restore 200; parent → FAMILY → отчёт extended=true с dynamics/comparison; админ меняет `trial_days` без кода → свежий пользователь оформляет PRO с реальным succeeded-платежом (mock, сумма 0 при null-цене) → платёж в истории → админ-возврат → план free, платёж refunded → админ возвращает trial_days=7; reconcile 200. Реальный Google Play не проверялся (нет Play Console/service account); verify/webhook/refund покрыты mock-тестами в `test_billing.py`.
7. **Verification.** `oge-quadratic-roots` («x²−5x+6=0», эталон «2;3»): ответ `x=2; x=3` принят как корректный через **программную проверку SymPy** (`verification_method=programmatic`, `verification_level=2`, is_correct=true) с override эталонного чекера; неполный набор `2` отклонён; объект содержит раздельные `dimensions.answer_correctness/explanation_quality/criteria_compliance`; `verification_conflict` попал в quality events и админку; manual review переводит результат в `manual_review`; предупреждения/конфликты не маскируются под «100% проверено».
8. **Админка.** Вход по `ADMIN_*` → `/admin/me`; student JWT → 401/403 на admin API; тикеты/фильтры/ответ/статус; отзывы/фидбек/AI-жалобы/quality events/верификация/материалы/аналитика/аудит/CSV; `GET /admin/` + CSP + JS/CSS 200; RBAC по ролям (superadmin/support/analyst/content_manager) реализован и покрыт 20+ тестами отказов; **браузерный клик-тест SPA не выполнялся** (проверены HTTP-выдача, CSP, `node --check`, API-эндпоинты).
9. **Docker Compose.** `postgres:16-alpine`, `redis:7-alpine`, `qdrant/qdrant:latest`, `exam-tutor-backend:local` — все healthy; `/readyz` → `database=true, redis=true, qdrant=true, ai_configured=true`; entrypoint: ожидание PostgreSQL → `alembic upgrade head` (0001→0002) → seed (31 tasks и расширения) → RAG ingest fastembed (52 points, 6 documents) → uvicorn; `/admin/` доступна; данные/пользователи сохраняются в volume; порт 8000, Qdrant 127.0.0.1:6334, PostgreSQL 127.0.0.1:55433 (локальный `.env.docker`, gitignored; пример — `.env.docker.example`).
10. **Android v2** — см. §9.4.

### 9.3. Docker — фактические детали

- CLI: `C:\Users\expro\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe` (Docker 29.10.2, Compose v5.8.1); из DSH-песочницы нужен доступ к named pipe вне ограничений.
- Команды: `docker compose --env-file .env.docker build backend`; `docker compose --env-file .env.docker up -d`; `.env.docker` (gitignored) содержит сгенерированные localhost-пароли, `ADMIN_*`, `BACKEND_PORT=8000`; `.env` (gitignored) даёт `DEEPSEEK_API_KEY`; реальные секреты не в git.
- В образ добавлены `admin_web/` и `/app/data/uploads` (volume `uploads`); `UPLOAD_DIR=/app/data/uploads`.
- RAG: в контейнере fastembed `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384) скачался (~1.5 мин), ingest: `documents=6, chunks=52, qdrant points=52`. Это production-like путь (fastembed, не hash).
- После запуска Docker backend на :8000 на нём прогнаны baseline E2E и v2 E2E — оба ALL PASS; `ai_usage_logs` в Docker DB: 27 вызовов DeepSeek на момент сбора (≈$0.0156), 15 tutor-сообщений с model/prompt/verification.
- Журнал/логи: `docker compose logs backend`; локальные копии логов — `data/logs/` (docker-*, smoke-e2e-*).

### 9.4. Android v2 — фактические артефакты и проверка

**APK:** `dist/Examtutor-debug.apk` — **21 310 725 байт**, 2026-12-23 16:36:37, финальная пересборка `assembleDebug` (1м59с) после полировки verification-карточки и billing-текстов; установлен на `emulator-5556`, холодный запуск успешен, восстановлен экран подписок. Предыдущая проверенная сборка — 21 078 718 байт (15:53); на ней выполнен весь UI-прогон ниже.

**Unit-тесты Android:** `:domain:test` → **29 passed, 0 failed** (16 новых `ExtensionRulesTest` + 13 `RulesTest`; JUnit XML: 16+13, failures=0, errors=0), лог `data/logs/lead-domain-test-v2.log`.

**Проверено через UI на эмуляторе (Android 15, 1080×2400; сборка 15:53 против Docker backend :8000 с live DeepSeek):**
- **Student:** регистрация «Я ученик» → онбординг → профиль; диагностика (интро/вопрос с таймером, выход); неверная попытка `oge-practice-01` → «Пока неверно» + verification-карточка; AI-тьютор: live DeepSeek welcome → неверный ответ → подсказка, verification/model/prompt, «Сообщить об ошибке»; **диалог предпросмотра AI-жалобы** (точный текст ответа, источники, модель, версия промпта, время, ID задания/сессии) → отправка → создано обращение `ET-2026-000007`; история занятий (список, фильтры, поиск) → деталь tutor-сессии с хронологией, сообщениями, источниками, model/prompt, попытками; «Мои ошибки» (1 открытая, действия); «Обратная связь»: тикет из AI-жалобы, деталь с AI-контекстом и формой ответа; 5★ отзыв и идея отправлены.
- **Parent:** регистрация «Я родитель» → пустой кабинет + 4-вкладки; добавление ребёнка по email → pending; у ученика баннер на Home и заявка в Profile с переключателем истории → принятие → связанный родитель, переключатель истории, отзыв; parent Home: карточка ребёнка, непрочитанное, уведомление «Привязка подтверждена»; обзор ребёнка; история ребёнка; деталь истории (без кнопки AI-жалобы, CTA в поддержку, полный диалог); отчёт (readiness/статистика/рекомендации; extended для FAMILY подтверждён E2E); Profile: семья + подтверждение отзыва → привязка удалена (`v2-27/28`).
- **Billing (общий composable, проверен из parent-вкладки):** планы/возможности/лимиты/«Цена не настроена»/7-дневный trial; mock checkout PRO → usage 300/20/200; cancel → resume; история подписок; пустая история платежей; restore; success-состояния (`v2-29…34`).
- **Наблюдения:** после revoke родитель теряет доступ; при попытке открыть скрытую историю UI показывает понятную ошибку (backend 403 проверен E2E). Backend-багов/DTO-несоответствий в пройденных путях не обнаружено.

**Скриншоты:** `qa/android/screens/v2-*.png` — **35**; лучшие **25** — в [docs/assets/](assets/) (`v2-02…v2-34`); список/сырые UI-дампы/helper’ы — `qa/android/ext/README.md`. В README добавлены student- и parent-подборки.

**НЕ проверено на устройстве (честно):**
- Визуально после финальной пересборки (16:36): новый красный badge «Ответ неверный · Проверено по эталонному ответу · 95%» и дедуплицированные строки verification-карточки; AI preview dedupe; billing-тексты free-plan — проверены только сборка/установка/запуск/восстановленный billing-экран, не полный пересмотр экранов.
- Полный цикл hint → explain → correct в UI (в UI пройдены welcome → wrong → hint; hint/explain/solved проверены в API E2E и ранее в MVP).
- Завершение диагностики и новые поля результата (critical gaps/темы/занятия в неделю) в UI — диагностика запускалась, но результат не открывался; backend/E2E проверены.
- 403-состояние после выключения истории в UI; удаление отзыва; отправка ответа в тикет и закрытие; resolve ошибки тапом; отдельный student-маршрут подписки из Profile (тот же composable проверен у parent); Google Play notice; 402 quota CTA; светлая тема и крупный шрифт для новых экранов; landscape/process death/TalkBack.
- Тестовые аккаунты: `ext.student.2312@example.com / Student12345`, `ext.parent.2312@example.com / Parent12345` (dev Docker DB; привязка в конце отозвана; тариф parent — тестовый, мог измениться при финальных тапах).
- Эмулятор после прогона оставлен на лаунчере.

### 9.5. Безопасность и честные ограничения v2

Подтверждено кодом/тестами/E2E:
- RBAC админки enforced и покрыт тестами; student JWT не принимается admin API; audit пишет мутации и отказы.
- Parent access: только active-связь; подтверждение ученика; 404 для чужих; 403 при скрытой истории; revoke немедленно; ученик видит связь и управляет доступом; consent-поля/события сохраняются.
- Admin auth: отдельный JWT `admin_access`/scope, TTL 8 ч; неактивный админ отклоняется; проверка роли из БД.
- Загрузки: magic/тип/размер (5 МБ×3), чужой attachment → 404, файлы вне webroot; webhook secret + идемпотентность; purchase token не логируется; Google Play без credentials → 503 `billing_not_configured`, без имитации.
- Prompt-injection в жалобах/тикетах обрабатывается как данные (тесты sanitization/guard); CSV-экранирование; SPA экранирует текст; CSP `default-src 'self'`; внешних CDN нет.
- Квоты и 402: diagnostics (E2E), catalog/AI (unit + подключены в роутах); cost guard по плану; 402 не 500.
- `.env`/`.env.docker` не в git; APK/SPA не содержат ключей; `docs/openapi.json` будет перегенерирован после финальной сборки.

Не подтверждено / ограничения:
- **Независимый security-аудит/pentest не проводился** (субагенты security/QA не запускались в этой итерации из-за лимита; ручная приёмка + тесты). 2FA, маскирование PII в админке, антифрод-платежи, нагрузочное тестирование, пентест не делались.
- **Реальный Google Play Billing/RTDN** не проверялся (нет Play Console, service account, подписи release). Код провайдера и unit-тесты с моками есть; без `google-auth` verify вернёт 503.
- **Браузерный E2E админ-SPA** не выполнялся; проверены сервер, CSP, JS-синтаксис и все API.
- **Исчерпание AI-квоты на живом HTTP** не гонялось; unit-тесты consume/402/cost guard есть; в E2E проверена диагностическая квота и снятие лимитов после PRO.
- **Откат skill_mastery/калибровок при rewind** не реализован (накопительные; knowledge_map/attempts откатываются). Риск для 1.3.
- `users.role` CHECK допускает legacy `admin`, хотя регистрация admin запрещена, а панель использует `admin_users`; это осознанная совместимость, не публичный путь.
- Реальные цены не заданы (placeholder null); Google Play product IDs — конфигурация; тарифы/лимиты меняются через админку/БД.
- Android: см. §9.4; полный охват всех экранов и accessibility/landscape не гарантируется.
- Юридическая экспертиза (152-ФЗ, согласие законного представителя для <14 лет, возрастная маркировка, оферта/политика ПДн) не проводилась; согласия в приложении — техническая фиксация, не заменяет юридическую проработку.
- RAG: 52 официальных чанка, 31 авторское задание; 0 официальных заданий ФИПИ в каталоге; не полный банк; 20 чанков — заголовки/оглавления. 
- `GET /students/...` отсутствует — используются `/family/children/...`. 
- `GET /progress` без `skills[]` (навыки доступны в diagnostic result и в `family/children/{id}/progress`); API.md поправлен/проверить.

### 9.6. Команды воспроизведения

```powershell
# backend tests (полный доступ к temp в DSH; чистый basetemp)
cd D:\Github\exam-tutor\backend
.\.venv\Scripts\python.exe -m pytest -q --basetemp=..\data\pytest_lead_v2

# compose (PATH до docker.exe)
$env:PATH='C:\Users\expro\AppData\Local\Programs\DockerDesktop\resources\bin;'+$env:PATH
cd D:\Github\exam-tutor
docker compose --env-file .env.docker up -d --build
docker compose --env-file .env.docker ps
Invoke-WebRequest http://127.0.0.1:8000/readyz -UseBasicParsing

# live E2E (после seed; backend :8000)
backend\.venv\Scripts\python.exe scripts\smoke_e2e.py
$env:EXAMTUTOR_BASE_URL='http://127.0.0.1:8000'; backend\.venv\Scripts\python.exe scripts\smoke_e2e_v2.py

# admin SPA: http://127.0.0.1:8000/admin/  (ADMIN_EMAIL/ADMIN_PASSWORD из .env)
# Android: scripts\build_android.ps1; adb -s emulator-5556 install -r dist\Examtutor-debug.apk
```


## 10. Тестовый стенд на ВМ (2026-12-23, после локальной приёмки)

> Стенд обновлён 2026-12-24 (аудит заданий): актуальный APK и результаты — **§11**; ниже сохранена история первого развёртывания.

Бэкенд развёрнут на `root@185.37.228.128`: Ubuntu 22.04, Docker 29.1.3 + compose-v2 2.40.3, `/opt/exam-tutor`. Стек: postgres 16, redis 7, qdrant, backend (порт 80→8000), все healthy; `/readyz` через публичный IP → DB/Redis/Qdrant/AI=true. Из-за 1 vCPU/970 MiB RAM и ~2.7 ГБ свободного диска Docker-образ собран из slim-requirements (без fastembed/onnxruntime), RAG — `EMBEDDING_PROVIDER=hash`, 52 чанка в Qdrant; AI — live DeepSeek. Секреты на ВМ новые (JWT/БД/Redis/admin), DeepSeek-ключ передан из `.env`, не логируется.

- **E2E через публичный URL:** `scripts/smoke_e2e.py` → **ALL PASS** (`data/logs/vm-smoke-e2e-baseline.log`); `scripts/smoke_e2e_v2.py` → **ALL PASS (v2)** (`data/logs/vm-smoke-e2e-v2.log`; админ-пароль передан из `.env.docker` на ВМ, не печатался). Это подтверждает работу backend из интернета, а не только с localhost.
- **Phone APK:** `dist/Examtutor-phone.apk` (21 571 231 байт, SHA-256 `DAD1EC968DC2EC342CA05C4F873849CA3C4C061EEC7AB77187163950216FA163`; предыдущая сборка 2026-12-23 — 21 310 725 байт, `B44ECC84…68CAFC`), `API_BASE_URL=http://185.37.228.128/api/v1/`; доступен по `http://185.37.228.128/admin/assets/Examtutor-phone.apk` (GET 200, байты/SHA совпали). Установлен на эмулятор после `pm clear`, вход `v2_student_1798035025_2ccdd@example.com / Password123!` → Home загрузил данные с ВМ (168 дней, 2 задания, 60%, план, pending-заявка). Доказательство, что телефонный APK ходит на публичный IP; предыдущий `Examtutor-debug.apk` использовал `10.0.2.2:8000` (только эмулятор).
- **Исправление при деплое:** `git archive` на Windows дал CRLF в `backend/entrypoint.sh` → контейнер падал с exit 127; на ВМ выполнен `sed -i 's/\r$//' backend/entrypoint.sh`, образ пересобран, стек поднялся. Учтено в VM_DEPLOYMENT.
- **Host key:** ВМ предъявила новый ED25519 `SHA256:LAHPv1Vi/SJgOTSHemdyn0X99ZQn38C/uzsphGjsyX0` вместо прежнего `SHA256:JuZIAB…`; подключение с прежней записью отклонено. Новый ключ принят в отдельный `data/ssh_known_hosts_vm` (глобальный `known_hosts` не менялся); SSH-ключ `~/.ssh/id_ed25519` принят. Проверьте, что это ожидаемая ВМ.
- **Ограничения стенда:** HTTP без TLS; админка публично доступна по паролю; mock-биллинг; hash-RAG; debug APK; 1 CPU/1 ГБ RAM/2.7 ГБ диска; бэкапов/мониторинга/2FA нет; 443 занят существующим `amnezia-xray` и не трогался; UFW неактивен, новых публичных портов кроме 80 не открывали. Полностью — [VM_DEPLOYMENT.md](VM_DEPLOYMENT.md).

## 11. Аудит заданий и путь ученика — 2026-12-24

Подробный отчёт: [TASK_AUDIT.md](TASK_AUDIT.md). Повод — запрос «проделай тест самих заданий, пройди весь путь ученика, найди баги и исправь их».

### 11.1. Что проверено и итог

- **Все 31 задание** независимо пересчитаны (SymPy + ручной разбор): все ответы совпали с эталонами; ошибок в ответах/решениях нет. Найдены и исправлены дефекты проверки, контента и UX (12 классов) — см. TASK_AUDIT §3.
- **`qa/audit_tasks.py`** (API, реальный путь ученика): 31 задание, **0 issues** на локальном Docker и на ВМ (`http://185.37.228.128`). Проверены: верный/неверный ответ, эталон/решение/verification, 17 пограничных форматов, 4 open-response с `reasoning`, 422 без `reasoning`.
- **Backend:** **331 passed** (`data/logs/pytest-task-audit-final.log`, 61.56 s) — включая обновлённые тесты Verification Engine и миграций 0003.
- **Android:** `testDebugUnitTest` — **29 passed**; `assembleDebug` — BUILD SUCCESSFUL; оба APK пересобраны 2026-12-24 09:14–09:16.
- **ВМ:** `alembic current` → `0003_attempt_reasoning (head)`; `seed_verification_rules --force` — обновлено 3 правила; `POST /admin/assets/Examtutor-phone.apk` = 21 571 231 байт, SHA-256 `DAD1EC96…FA163`; `/readyz` — database/redis/qdrant/ai_configured=true.

### 11.2. Артефакты сборки

| Артефакт | Размер | SHA-256 | Назначение |
|---|---:|---|---|
| `dist/Examtutor-debug.apk` | 21 571 231 | `C59B4DBD48542E0F3782C4200DA81E9D202F08155D30F0D883D7A23468146553` | эмулятор (`http://10.0.2.2:8000/api/v1/`) |
| `dist/Examtutor-phone.apk` | 21 571 231 | `DAD1EC968DC2EC342CA05C4F873849CA3C4C061EEC7AB77187163950216FA163` | телефон/ВМ (`http://185.37.228.128/api/v1/`) |

Оба APK — debug-подпись; unit-тестов в `:app` нет (29 — в `:domain`), сборка прошла успешно. Новый phone APK залит в контейнер ВМ (`/app/admin_web/Examtutor-phone.apk`) и сверен по SHA-256.

### 11.3. UI-прогулка (phone APK против ВМ; свежий ученик)

Эмулятор `emulator-5554` (AVD `examTutorLead`, Android 15, 1080×2400), phone APK, бэкенд ВМ. Создан ученик `qa.audit.20261224@example.com` («QA Student»); скриншоты — `qa/android/ext/qa-*.png`.

1. **Onboarding:** карусель → «до 10 вопросов · 15 минут»; регистрация ученика; выбор ОГЭ/математики; цель 24, дата 24.06.2027, 45 мин/день; сохранение.
2. **Диагностика:** интро «до 10 вопросов»; старт. Отвечено верно 8 вопросов: №7 выбор «8 и 9»; №16 площадь 60; **№23 open-response (156)** — показано пояснение «В диагностике запиши только итоговый ответ — развёрнутое решение сейчас не требуется», поле одно, принят числовой ответ; №11 текст `341` (helper про формат условия); №6 `1.4`; №5 `3.9`; №1 `570`; №9 `25`. После 8-го ответа — **early stop**; результат: 8 из 8, 86%, высокий уровень, «по итогам диагностики», причина остановки. Скриншоты `qa-03-diagnostic-open-response.png`, `qa-04-diagnostic-text-helper.png`, `qa-05-diagnostic-result-8.png`.
3. **План:** создан, 5 пунктов, версия 1, порядок тем объяснён; текущий шаг — «Алгебраические выражения и уравнения».
4. **Каталог → задача №5 (допуск):** поиск `R16`; условие с формулой; практика; ответ **`3.91` → «Пока неверно. Правильный ответ: 3,9»**, verification «Проверено по эталонному ответу», 95%. Раньше 3.91 ошибочно принимался. Скриншот `qa-08-tolerance-391-wrong.png`.
5. **Тьютор (live DeepSeek) из этой ошибки:** welcome с источниками; сообщение `pomogi` → «Пока неверно — разбираемся дальше» + наводящий вопрос (попытка 1); ответ `3.9` → **«Верно!»**, прогресс 100%, попытки 2. Скриншот `qa-09-tutor-hint.png`.
6. **Задача №21 (open-response):** в практике появились поля «РЕШЕНИЕ И РАССУЖДЕНИЕ» (многострочное) и «Итоговый ответ»; отправка только ответа `15` без рассуждения → inline-ошибка «Запиши решение и рассуждение — это обязательная часть развёрнутого ответа» (запрос не ушёл, квота не списана). После заполнения рассуждения и ответа `15` → **«Верно! Ответ 15»**, программная проверка 97%, «Качество объяснения: Не оценивалось», «Соответствие критериям: Нужна ручная проверка», показаны критерии 2/1/0. Скриншоты `qa-06-open-response-form.png`, `qa-07-open-response-result.png`.
7. **История:** запись «Два экскаватора…» → в детали отображаются «ТВОЙ ОТВЕТ 15», **«РЕШЕНИЕ И РАССУЖДЕНИЕ»** с введённым текстом, эталон, комментарий и verification. Скриншот `qa-10-history-reasoning.png`.
8. **Задача №9 (text-корни):** helper «Введи ответ в формате условия… корни через «;»»; ввод `2;3`; вердикт «Верно!», программная проверка 97%. Скриншоты `qa-11-roots-input.png`, `qa-12-roots-correct.png`.
9. **ЕГЭ №6 (отрицательный integer):** helper «Введи целое число; если ответ отрицательный — добавь минус»; ввод `-25`; «Верно! Ответ -25». Скриншот `qa-13-negative-integer-input.png`.
10. **ОГЭ №13 (choice):** варианты-интервалы отрисованы KaTeX; выбран `(-3; 3]`; «Верно!» (эталонный чекер).
11. **Мои ошибки:** после неверного `3.91` и верного разбора с тьютором — «Открытых: 0 · исправлено: 1», запись в «Исправленные».

**Не перепроверялось в этой UI-сессии:** родительский кабинет, подписка/платежи, поддержка/отзывы, семейные привязки, админ-SPA (покрыты ранее в §9 и API-аудитом; код этих экранов не менялся, кроме общего DTO/истории). Android-эмулятор работал медленно (headless/swiftshader), WebView-рендерер один раз падал на старой сессии — MathText штатно откатился в читаемый текст; в этой сессии формулы отображались.

## 12. Release 1.0 «ЭкзамТьютор» — фактическая проверка (2026-12-24)

Ветка `release/1.0.0`. Полный статус/блокеры — `RELEASE_CHECKLIST.md`, `KNOWN_LIMITATIONS.md`.

### 12.1. Сборка и тесты

| Проверка | Команда/лог | Результат |
|---|---|---|
| Backend pytest (финал) | `cd backend; .\.venv\Scripts\python.exe -m pytest -q --basetemp=..\data\pytest_release_final`; `data/logs/pytest-learning-full.log` | **357 passed**, 0 failed (82.05 s) — включает `tests/test_release_1_0.py` (7 тестов free-mode/удаления/валидаторов) |
| Android unit (domain) | `testDebugUnitTest`; `data/logs/android-learning-release-build.log` | **29 passed** (0 failed) |
| Android staging APK | `:app:assembleStaging` | BUILD SUCCESSFUL; staging APK 21 714 081 Б, debug-подпись, `.staging`; сборка для прежней ВМ имела SHA-256 `3847a15c…f24c1`; после развёртывания RF-стенда заменена сборкой `88bfadf4…62a406` (см. §13) |
| Release APK | `:app:assembleRelease` (без URL/ключа) | BUILD SUCCESSFUL; `dist/ekzamtutor-1.0.0-release-unsigned.apk` 13 995 514 Б; `apksigner` — **не подписан** (ожидаемо) |
| Release AAB | `:app:bundleRelease` (без URL/ключа) | BUILD SUCCESSFUL; `dist/ekzamtutor-1.0.0-release-unsigned.aab` 13 618 668 Б; `jarsigner` — **unsigned** |
| Android lint (release) | `:app:lintRelease`; `data/logs/android-release1-lint.log`, `android/app/build/reports/lint-results-release.*` | BUILD SUCCESSFUL; **0 errors / 24 warnings**: GradleDependency 18, AndroidGradlePluginVersion 4, ObsoleteSdkInt 1, DataExtractionRules 1 |
| Product compose | `docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.production.example config --quiet` + JSON parse | валиден; published ports: только nginx 80/443; backend/postgres/redis/qdrant — без ports |
| Release-скрипты | `bash -n scripts/release/{backup,restore,healthcheck,install_host_cron}.sh` | синтаксис OK; **не запускались** на данных |
| `aapt2 dump badging` | staging/release APK | package `ru.examtutor.app.staging` / `ru.examtutor.app`; versionCode `10000`; versionName `1.0.0-staging` / `1.0.0`; label «ЭкзамТьютор»; permissions INTERNET/ACCESS_NETWORK_STATE (+AndroidX internal) |

Артефакты и SHA-256 — `dist/SHA256SUMS`; полный список — `RELEASE_CHECKLIST.md §7`.

### 12.2. Free-mode на ВМ (staging)

После обновления ВМ (`5e60627` snapshot, compose env pass-through, `.env` версии/биллинг):
`/healthz` → `{"status":"ok","service":"ekzamtutor-api","version":"1.0.0"}`; `/readyz` — все true.
`GET /api/v1/billing/plans` и `GET /api/v1/admin/plans` → **403** `billing_disabled`
(«Платежи и подписки отключены: «ЭкзамТьютор» сейчас полностью бесплатный.»); в логах вместо
`billing_reconcile_done` — `billing_disabled` / free_release. `qa/audit_tasks.py` против ВМ:
**31 задание, 0 issues** (`data/logs/task-audit-vm-release1.log`): 31 верный + 31 неверный ответ,
17 пограничных форматов, 4 open-response + 422-пробы; при бесплатном лимите 200 попыток/день
(старый FREE был 10) все попытки прошли; `source.label` в БД — «ЭкзамТьютор · авторское задание».
Регистрация/вход QA-пользователя через staging-приложение работает; AI-сессия создана через API
(DeepSeek welcome).

### 12.3. UI-прогон staging APK Release 1.0 (эмулятор Android 15, ВМ)

APK: `dist/ekzamtutor-1.0.0-staging.apk` (debug, `.staging`, HTTP-IP ВМ); эмулятор
`emulator-5554`, AVD `examTutorLead`. Скриншоты: `qa/android/ext/r1-01-onboarding.png`,
`r1-02-profile.png`, `r1-03-delete-dialog.png`.

1. **Onboarding:** бренд «ЭкзамТьютор», заголовок «Персональный ИИ-репетитор по математике»,
   «до 10 вопросов · 15 минут»; вход существующим QA-пользователем.
2. **Home/профиль:** сессия сохранилась после перезапуска/переустановки; прогресс/план с ВМ;
   профиль: «ЭкзамТьютор · 1.0.0», нет раздела «Подписка и тарифы»; «ИСТОРИЯ И ПОДДЕРЖКА» без
   платёжных пунктов; support-категория оплаты отсутствует (backend/Android).
3. **История:** найдено 6 записей после удаления; фильтр/поиск/детали работают.
4. **Удаление диалога тьютора (2 прохода):**
   - первый диалог удалён через иконку → подтверждение → возврат в историю; список остался
     старым до ручного «Обновить» (найдено как UX-дефект);
   - добавлен `LifecycleEventEffect(ON_RESUME)` в `HistoryScreen`; пересобрано/установлено;
     создан новый tutor-диалог через API (DeepSeek welcome), открыт в истории → «Удалить диалог»
     → подтверждение → возврат: **счётчик автоматически 7 → 6, запись «С тьютором» исчезла без
     ручного обновления**. Backend: сообщения удалены, попытки остались (тест + UI-данные).
5. **Backend-проверка удаления:** чужой пользователь получает 404; после удаления сессии и
   сообщений нет, `TaskAttempt.tutor_session_id=NULL`; см. `tests/test_release_1_0.py`.

**Не проверено в этом UI-прогоне:** release APK/AAB (не подписаны/без URL — не устанавливались);
полный набор экранов после ребрендинга (родительский кабинет, поддержка/отзывы, AI-жалоба,
подписка удалена, диагностика, тьютор, тёмная/светлая тема, большой шрифт, поворот/фон);
quota-402 на живом HTTP; реальные устройства. Это отражено в `KNOWN_LIMITATIONS.md`.

### 12.4. Итог

- **GO для внутреннего теста staging APK** на тестовых данных.
- **NO-GO для публикации:** нет домена/HTTPS, release-ключа, production-запуска/бэкап-проверки,
  юридических документов/согласий/возрастного gate, публичных URL и аккаунтов магазинов.

## 13. RF-стенд 194.226.121.192 — фактическая проверка (2026-12-24)

Полный runbook — [`RF_VM_DEPLOYMENT.md`](RF_VM_DEPLOYMENT.md). Кратко:

| Проверка | Результат |
|---|---|
| Доступ/ресурсы | `root@194.226.121.192`, Ubuntu 26.04.1 LTS, 2 vCPU, 1.9 GiB RAM + 2 GiB swap, 28 GiB; `/opt/exam-tutor`; root по ключу |
| Установка | docker.io 29.1.3, docker-compose-v2 2.40.3, cron, fail2ban; ufw active (22/80/443); Docker/cron/fail2ban enabled; Docker log rotation; logrotate |
| Стек | base `docker-compose.yml`: backend :80, postgres 16 (127.0.0.1:55433), qdrant (127.0.0.1:6334), redis internal; `APP_ENV=staging`, `BILLING_ENABLED=false`, `EMBEDDING_PROVIDER=fastembed`, live DeepSeek |
| Seed/RAG | migrations 0003; seed: 1 subject, 2 exams, 15 topics, 31 tasks/answers/sources, 6 rag_documents, 52 rag_chunks; fastembed dim=384; Qdrant `exam_tutor_knowledge` points=52; admin создан |
| Health | `/healthz` → `ok/ekzamtutor-api/1.0.0`; `/readyz` → database/redis/qdrant/ai_configured=true; публично с локальной машины |
| Free/admin | `/api/v1/billing/plans`, `/api/v1/admin/plans`, `/api/v1/admin/subscriptions`, `/billing/subscription` → 403 `billing_disabled`; `/admin/` 200 «ЭкзамТьютор — Админ-панель»; `/api/v1/admin/auth/login` 200 |
| Регистрация/вход | регистрация 201, `/users/me` 200, профиль/прогресс 200; вход в staging APK |
| Аудит заданий | `qa/audit_tasks.py` → **31 задание, 0 issues** (`data/logs/task-audit-rf2.log`): live DeepSeek, 31+31 ответов, пограничные форматы, 4 open-response + 422-пробы |
| Backup | `backup.sh` создал дампы; `sha256sum -c SHA256SUMS` — OK; env-копия mode 600, каталог 700; cron 03:30 UTC, `COMPOSE_OVERLAY=''` |
| Restore | `restore.sh --backup 2026-12-24_130647 --confirm`: safety backup `130704`, DROP/CREATE, pg_restore, backend перезапущен; после fastembed-ingest `/readyz` 200 |
| Перезагрузка | `reboot` → Docker/cron/fail2ban/ufw/swap active, контейнеры healthy, `/readyz` 200, данные/APK на месте |
| APK | `dist/ekzamtutor-1.0.0-staging.apk` 21 714 081 Б, SHA-256 `88bfadf4…62a406`, URL API `http://194.226.121.192/api/v1/`, network config содержит новый IP; публичный URL → SHA совпал |
| UI (эмулятор Android 15) | онбординг «ЭкзамТьютор» → вход `qa.rf2.lead@example.com` → Home (ОГЭ, профиль, план, «Продолжить занятие») → профиль «ЭкзамТьютор · 1.0.0» без биллинга → история (1 диалог) → удаление диалога → подтверждение → история автоматически пуста (1→0); скриншоты `qa/android/ext/rf2-01-profile.png`, `rf2-02-delete-dialog.png` |
| Очистка 185.37.228.128 | `docker compose down -v --remove-orphans`, удалены `/opt/exam-tutor`, образ `exam-tutor-backend:local` и базовые образы; проверено: остался только `amnezia-xray` (443) + `/opt/amnezia`; 80 свободен; следов exam-tutor нет |

**Найденные и исправленные при развёртывании проблемы:** inline-комментарии в `.env.example`
(портили `CONTENT_DIR` и др. значения), пустой `CONTENT_DIR` перекрывал default, staging-сборка с
HTTP-`-Pexamtutor.apiBaseUrl` упиралась в release-проверку HTTPS, cron backup для base compose не
передавал `COMPOSE_OVERLAY=''`; подробности и внесённые правки — `RF_VM_DEPLOYMENT.md §7`.

## 14. Learning-flow fix: вопрос ≠ попытка, лимиты помощи, запрет утечки эталона (Release 1.1, 2026-12-24)

**Причина изменения:** на скриншоте ученик написал «не понимаю…» в поле ввода в режиме «Обучение» —
backend считал любой текст попыткой ответа, Evaluator/Verification Engine ставили «неверно», а
карточка `verification` показывала «Правильный ответ: -25» уже на 2-й попытке (до порога 3).
Исправлено:

- `app/services/tutor/intents.py` — классификация свободного текста: `answer` (число/явный ответ/
  `=`/«получается»/короткая запись), `help` («не понимаю», «не пойму», «не знаю», «как?»,
  «почему?», «объясни», «помоги», вопрос без варианта ответа), `solve_request` («сдаюсь/покажи
  решение»). При сомнении — помощь, не ошибка; явный ответ — ответ.
- `TutorService`: `_handle_help` (шаг помощи → следующая авторская подсказка, `kind="hint"`, без
  AI/Evaluator/Verification/TaskAttempt), `_handle_solve` (детерминированный проверенный разбор +
  эталон, `solution_shown`, без AI/попытки; `TaskAttempt` не создаётся), `_persist_notice`
  (граница помощи/подсказка про кнопку «Разобрать решение», дедуп повторов).
- Лимиты: **3 попытки ответа** (только `answer`), **3 шага помощи** в learning (подсказки/вопросы +
  максимум 1 «Объясни»), practice — 2 шага (1 подсказка + 1 объяснение). Свободный вопрос после
  лимита → детерминированное «Шаги помощи закончились…» без роста счётчиков и без новых AI-вызовов;
  повтор не добавляет сообщения. «Объясни» повторно → `409 explain_limit_reached`; лимит помощи →
  `409 help_limit_reached`; исчерпание лестницы → `409 hint_limit_reached`.
- `TutorSessionOut`: `attempts_limit=3`, `help_limit` (3/2), `can_hint`, `can_explain`, `can_solve`;
  `hints_used` = шаги помощи. Android показывает «Попытки X из 3 · Помощь Y из 3» вместо
  «Прогресс решения N%»; «Разобрать решение» — вторичная ссылка с диалогом подтверждения;
  placeholder «Твой ответ или вопрос…»; подпись «Вопрос не считается ответом — он расходует шаг
  помощи. Подсказки не уменьшают попытки.»
- **Утечка эталона закрыта:** для неверных попыток 1–2 (`status=active`, `kind=text`)
  `verification=null` в API; `_serialize_message` также вырезает `verification` с эталоном у старых
  промежуточных сообщений. Verification с эталоном отдаётся только при `solved` / `solution_shown`.
  UI рисует карточку «Проверка ответа» только для `solution` или верного ответа; для
  `hint`/`explanation`/помощи — не рисует; для неверного ответа — только «Пока неверно —
  разбираемся дальше». `showReferenceAnswer=true` только для `solution`.

### Проверка

- **Backend:** `357 passed` (338 прежних + 19 новых в `tests/test_tutor_learning.py`; 82.05 s;
  `data/logs/pytest-learning-full.log`). Новые тесты: классификация намерений; «не понимаю» →
  `attempts=0`, `hints_used=1`, `evaluation=null`, `verification` без эталона, `TaskAttempt=0`;
  лимит 3 шага помощи и дедуп повторов; 1–2 неверные попытки без `verification`/`-25`, 3-я —
  разбор с эталоном; явный `solve` без попытки/без AI; «Объясни» один раз; «сдаюсь» → просьба
  подтвердить кнопку, без счётчиков.
- **Live E2E на RF-ВМ** (`data/logs/rf2-learning-live-e2e.log`): новый пользователь, `learning`,
  задача `log_2(7-x)=5`: 3 вопроса-помощи → `attempts=0`, `hints_used=1..3`, `kind=hint`,
  `evaluation=None`, в JSON нет `-25`/«Правильный ответ»; 4-й вопрос → граница помощи, `attempts=0`;
  неверные `0`, `1` → `attempts=1,2`, `verification=false`, `-25` отсутствует; третий неверный `2` →
  `solution_shown`, `kind=solution`, verification с `-25`; отдельная сессия: `action=solve` →
  `solution_shown`, `attempts=0`, `hints_used=0`, `kind=solution`, verification с эталоном; после
  завершения → `409 tutor_session_closed`; `explain` дважды → второй `409 explain_limit_reached`.
- **Android:** `testDebugUnitTest` — **29 passed**; `assembleStaging`, `assembleRelease`,
  `bundleRelease`, `lintRelease` — BUILD SUCCESSFUL; lint — **0 errors / 24 warnings**
  (`data/logs/android-learning-release-build.log`, `android-learning-staging-build.log`).
  Артефакты после исправления: staging `21 714 081 Б`, SHA-256 `88bfadf4…62a406`; release APK
  `13 995 514 Б`, SHA-256 `466a6065…eb09`; AAB `13 618 668 Б`, SHA-256 `439f8689…bca6`;
  `dist/SHA256SUMS`. Release APK/AAB по-прежнему **без подписи/без HTTPS-URL**, не для магазинов.
- **UI на эмуляторе Android 15 (RF-ВМ, новый staging APK):** `learning-01-start` — шапка
  «ПОПЫТКИ 0 из 3 · ПОМОЩЬ 0 из 3», подпись про помощь, ссылка «Не получается? Разобрать решение»;
  отправка вопроса «how to solve?» через поле ввода (кириллица через `adb input text` не вводится —
  русские фразы проверены API/юнит-тестами) → `attempts=0`, `hints_used=1`, `kind=hint`, bubble
  «ПОДСКАЗКА», **нет** «ПРОВЕРКИ ОТВЕТА»/«Ответа неверного»/«Правильного ответа»;
  `learning-02-help`; две «Подсказки» → «ПОМОЩЬ 3 из 3», подпись «Шаги помощи закончились…»,
  последняя подсказка с «Это был последний шаг помощи…» (`learning-03-help-exhausted`);
  ввод «0» → «ПОПЫТКИ 1 из 3», «Пока неверно — разбираемся дальше», без verification/эталона
  (`learning-04-wrong-1`); ссылка → диалог «Показать полное решение?» (`learning-05-solve-dialog`)
  → подтверждение → «Разбор открыт», `kind=solution`, «ПРОВЕРКА ОТВЕТА», «Проверено по эталонному
  ответу», «Эталонный ответ: -25», задача отмечена как разобранная, а не решённая
  (`learning-06-solution`). Скриншоты — `qa/android/ext/learning-01…06-*.png`.
- **Ограничения:** 3 неверные попытки через UI не прогонялись (тот же путь проверен live API);
  ввод русской фразы через UI-автоматизацию ADB не проверялся из-за ограничения `input text`;
  в `practice` новые правила покрыты общей логикой/юнит-тестами классификации и сервиса; полный
  прогон practice на устройстве не выполнялся. См. `KNOWN_LIMITATIONS.md`.
