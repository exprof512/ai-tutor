# Тестирование и приёмка MVP

Дата прогона: **2026-12-23**. Окружение: Windows 11 x64, PostgreSQL 16 через pgserver (локально), Qdrant embedded, AI `scripted`, Android Emulator API 35 (`emulator-5556`, AVD-копия `examTutorLead`), Android 15, 1080×2400. Docker и ключ DeepSeek отсутствуют (см. ENVIRONMENT).

## 1. Итоговая сводка

| Проверка | Результат | Доказательство |
|---|---|---|
| Backend pytest | **137 passed** (3.69 s) | `backend/tests/*`; см. §2 |
| HTTP E2E (`scripts/smoke_e2e.py`) | **ALL PASS** (включая проверки strengths и отсутствия дубля «Верно!») | `data/logs/lead-smoke-final-latest.log` (последний код на :8001; `lead-smoke-final.log` — первый прогон); см. §3 |
| Android debug build | **BUILD SUCCESSFUL** | APK `dist/Examtutor-debug.apk` (20 028 009 байт, финальная пересборка с полировкой), `BUILD SUCCESSFUL in 1m 48s` |
| Android UI на эмуляторе | **Основной сценарий пройден вручную/через adb** | 14 скриншотов в [`docs/assets/`](assets/); см. §4 |
| Android unit-тесты (domain) | **13 passed, 0 failures** | `android/domain/src/test/.../RulesTest.kt`; `:domain:test` BUILD SUCCESSFUL |
| RAG: fastembed retrieval | **Проверен** (отдельный прогон) | similarity 0.743 / 0.294 / 0.448; `/rag/search` на живом backend вернул официальный чанк |
| Инфраструктура | **PASS статически** (109 checks, 0 ошибок, 3 предупреждения) | `scripts/validate_infra.py`; `docker compose up` **не запускался** |
| DeepSeek live | **Не проверялось** (нет ключа, деньги без согласования не тратятся) | mock-тесты; `scripts/smoke_ai.py` для post-key проверки |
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
