# «ЭкзамТьютор» REST API — контракт v1 (Release 1.0)

Статус: **v1 зафиксирован для MVP; расширение 1.1 — сводка в §11** (2026-12-23). Источник истины для машинной схемы — `GET /openapi.json` и файл [`docs/openapi.json`](openapi.json), который генерируется из FastAPI (после интеграции v2 перегенерировать; до этого файл может отражать MVP). Полный контракт расширения — [`EXTENSION_SPEC.md`](EXTENSION_SPEC.md); этот документ объясняет семантику, которой нет в OpenAPI. Существующие v1-эндпоинты и поля сохраняются обратно совместимо; новые поля аддитивны.

- Base URL: `http://<host>:8000/api/v1`
- Формат: JSON UTF-8, `snake_case`.
- Время: ISO 8601 UTC (`2026-12-23T09:00:00Z`), даты без времени — `YYYY-MM-DD`.
- ID: UUID в виде строки (кроме `subjects`, `topics`, `exams` — целые).
- Аутентификация: `Authorization: Bearer <access_token>` на всех маршрутах `/api/v1/*`, кроме `/auth/register`, `/auth/login`, `/auth/refresh`. Документация `/docs`, `/redoc`, `/openapi.json` и health-маршруты публичны.
- Язык пользовательских текстов и сообщений об ошибках: русский.

## 1. Единый формат ошибок

Все ошибки (включая 422 от FastAPI) возвращаются в одном виде:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Проверьте правильность заполнения полей.",
    "details": [
      { "field": "body.email", "message": "Некорректный email." }
    ]
  }
}
```

`details` может отсутствовать. Коды:

| HTTP | code | Когда |
|---|---|---|
| 400 | `bad_request` | Некорректный запрос |
| 401 | `invalid_credentials` | Неверный email или пароль |
| 401 | `unauthorized` | Нет/просрочен/некорректен access token |
| 401 | `invalid_refresh_token` | Неизвестный/просроченный refresh token |
| 403 | `forbidden` | Доступ к чужому ресурсу |
| 404 | `not_found` | Ресурс не найден |
| 404 | `task_not_found` / `topic_not_found` / `plan_not_found` / `diagnostic_not_found` / `tutor_session_not_found` | Частные случаи |
| 409 | `email_already_registered` | Email уже занят |
| 409 | `profile_required` | Действие требует заполненного профиля |
| 409 | `diagnostic_not_completed` | Результат запрошен до завершения |
| 409 | `diagnostic_already_completed` | Повторный ответ в завершённой диагностике |
| 409 | `diagnostic_expired` | Время диагностики истекло |
| 409 | `diagnostic_wrong_task` | `task_id` не совпадает с текущим вопросом диагностики |
| 409 | `tutor_session_closed` | Сессия уже завершена |
| 409 | `nothing_to_rewind` | Нельзя вернуться к предыдущему шагу |
| 409 | `hint_limit_reached` | В режиме практики исчерпан лимит подсказок (1) |
| 409 | `explain_limit_reached` | В режиме практики исчерпан лимит объяснений (1) |
| 413 | `payload_too_large` | Тело запроса больше лимита |
| 422 | `validation_error` | Ошибка Pydantic-валидации |
| 422 | `exam_mode_no_tutor` | Попытка создать AI-сессию в режиме `exam` |
| 429 | `rate_limited` | Превышен лимит запросов (есть `Retry-After`) |
| 502 | `ai_invalid_response` | Модель вернула невалидный структурированный ответ после повтора |
| 503 | `ai_not_configured` | AI-тьютор вызван без настроенного провайдера/ключа |
| 503 | `ai_unavailable` | DeepSeek недоступен после повторов (таймаут, 429, 5xx) |
| 500 | `internal_error` | Внутренняя ошибка (без утечки деталей) |

Лимит тела запроса — **1 МиБ** для обычного API (baseline). **v2:** базовый лимит поднят до **8 МиБ** (`MAX_BODY_BYTES=8388608` в `.env`/`.env.example`, нужно для multipart-вложений ≤5 МБ; дефолт кода остаётся 1 МиБ — проверить, что env задан). Rate limiting: по умолчанию 120 запросов/мин на IP для анонимных маршрутов и 240 запросов/мин на пользователя для авторизованных; отдельный более строгий лимит для AI-маршрутов (`AI_RATE_LIMIT_PER_MINUTE`, по умолчанию 12 сообщений/мин на пользователя), лимит на логин и дневные лимиты обратной связи. Значения в `Retry-After` — секунды.

## 2. Аутентификация и пользователь

### POST `/auth/register`

```json
{ "email": "student@example.com", "password": "secure-pass-123", "display_name": "Аня" }
```

- `email` — валидный email, до 254 символов, нормализуется в lower-case.
- `password` — 8–128 символов, минимум одна буква и одна цифра.
- `display_name` — 2–60 символов, пробелы по краям обрезаются. Не просим ФИО, школу, телефон и дату рождения.

Ответ `201`:

```json
{
  "access_token": "<jwt>",
  "refresh_token": "<jwt>",
  "token_type": "bearer",
  "expires_in": 3600,
  "user": {
    "id": "…", "email": "student@example.com", "display_name": "Аня",
    "role": "student", "created_at": "…", "profile": null
  }
}
```

### POST `/auth/login`

`{ "email": "...", "password": "..." }` → `200 AuthResponse` (та же схема). Неверные данные → `401 invalid_credentials` (без указания, что именно неверно). Неактивный пользователь → `401 invalid_credentials`.

### POST `/auth/refresh`

`{ "refresh_token": "<jwt>" }` → `200 AuthResponse` (ротация: старый refresh отзывается, выдаётся новая пара и `user`). Повторное использование отозванного refresh → `401 invalid_refresh_token`.

### POST `/auth/logout`

`{ "refresh_token": "<jwt>" }` → `204` без тела. Идемпотентно; отзывает refresh, если он принадлежит пользователю.

### GET `/users/me`

→ `200 UserMe` (схема `user` выше). `profile` — `null`, пока профиль не заполнен.

### PATCH `/users/me`

`{ "display_name": "Аня" }` (все поля опциональны, хотя бы одно) → `200 UserMe`.

### PUT `/users/me/profile`

Создаёт или обновляет профиль (идемпотентный upsert). Все поля обязательны, кроме `exam_date`.

```json
{
  "exam_type": "oge",
  "subject_code": "math",
  "target_score": 24,
  "exam_date": "2027-06-09",
  "daily_minutes": 45
}
```

- `exam_type`: `"oge" | "ege"`.
- `subject_code`: пока `"math"`; проверяется наличие предмета и экзамена.
- `target_score`: целое; для ОГЭ 4–31, для ЕГЭ (профиль) 7–32 первичных баллов. Это цель, а не обещание.
- `exam_date`: дата в будущем, не позже чем через 2 года; `null` допустим — тогда план без дедлайна.
- `daily_minutes`: 15–240.
- Изменение `exam_type` сбрасывает `diagnostic_completed` и архивирует активный план; пройденная диагностика другого экзамена не учитывается.
- Ответ: `200 UserProfile`:

```json
{
  "exam_type": "oge", "subject_code": "math", "target_score": 24,
  "exam_date": "2027-06-09", "daily_minutes": 45,
  "onboarding_completed": true, "diagnostic_completed": false,
  "updated_at": "…"
}
```

### DELETE `/users/me`

Удаляет аккаунт и все пользовательские данные (профиль, диагностики, планы, сессии тьютора, сообщения, попытки, прогресс, ошибки, knowledge map, refresh tokens, AI usage). Каскадно, необратимо. → `204`. Требует `Authorization`. Чужие данные не затрагиваются.

## 3. Каталог

### GET `/subjects`

→ `200 SubjectList`:

```json
{
  "items": [
    {
      "id": 1, "code": "math", "name": "Математика",
      "description": "Алгебра, геометрия, вероятность и статистика",
      "exams": [
        { "id": 1, "code": "oge_math", "exam_type": "oge", "title": "ОГЭ · Математика", "max_primary_score": 31, "duration_minutes": 235 },
        { "id": 2, "code": "ege_math", "exam_type": "ege", "title": "ЕГЭ · Математика (профиль)", "max_primary_score": 32, "duration_minutes": 235 }
      ]
    }
  ]
}
```

### GET `/topics?exam_type=oge&subject_code=math`

→ `200 { "items": [TopicOut…] }`.

```json
{ "id": 3, "code": "oge_algebra", "title": "Алгебраические выражения и уравнения", "description": "…", "exam_type": "oge", "subject_code": "math", "order_index": 2, "task_count": 3 }
```

### GET `/tasks`

Query-параметры (все опциональны): `exam_type=oge|ege`, `subject_code=math`, `topic_id` (int), `difficulty` (1–5), `exam_number` (int ≥ 1), `task_type=single_choice|short_answer|open_response`, `search` (строка до 100 символов), `page` (≥1, по умолчанию 1), `size` (1–50, по умолчанию 20).

→ `200 PagedTasks`:

```json
{
  "items": [
    {
      "id": "uuid", "exam_type": "oge", "subject_code": "math",
      "topic": { "id": 1, "title": "Числа и вычисления" },
      "exam_number": 6, "difficulty": 1,
      "task_type": "short_answer", "answer_format": "decimal",
      "statement": "Найдите значение выражения $5{,}2 \\cdot 3{,}1$.",
      "has_formula": true, "unit": null,
      "is_verified": true,
      "source": { "kind": "exam_tutor_original", "label": "ЭкзамТьютор · авторское задание", "url": null, "publication_year": 2026 }
    }
  ],
  "total": 12, "page": 1, "size": 20, "pages": 1
}
```

Сортировка по умолчанию: `exam_number ASC, difficulty ASC, id`. В каталоге только проверенные задания (`is_verified=true`). Правильный ответ и решение в каталоге **не возвращаются**.

`source.kind`: `official_fipi` | `exam_tutor_original` | `teacher_authored` | `user_authored`. Только `official_fipi` может иметь непустой `url` на `fipi.ru`/`doc.fipi.ru`; авторские задания явно помечаются и не выдаются за материалы ФИПИ.

### GET `/tasks/{task_id}`

→ `200 TaskDetail`:

```json
{
  "id": "uuid", "exam_type": "oge", "subject_code": "math",
  "topic": { "id": 1, "title": "Числа и вычисления" },
  "exam_number": 6, "difficulty": 1,
  "task_type": "short_answer", "answer_format": "decimal",
  "statement": "Найдите значение выражения $5{,}2 \\cdot 3{,}1$.",
  "choices": null,
  "unit": null,
  "has_formula": true,
  "hint_count": 3,
  "is_verified": true,
  "source": { "kind": "exam_tutor_original", "label": "ЭкзамТьютор · авторское задание", "url": null, "publication_year": 2026 },
  "criteria": null
}
```

`choices` — массив `{ "key": "1", "text": "…" }` только для `single_choice`, иначе `null`. `criteria` — официальные/авторские критерии оценивания, если есть, иначе `null`. `correct_answer`, `solution`, подсказки и `concept_explanation` через этот endpoint **не отдаются**. `hint_count` позволяет UI показать доступный объём подсказок.

### POST `/tasks/{task_id}/attempts`

Самостоятельная сдача ответа (используется в режиме «Экзамен» и для быстрой проверки; в тьюторе попытки создаются автоматически).

```json
{ "answer": "16,12", "mode": "exam", "response_time_ms": 42000 }
```

- `answer` — 1–1000 символов.
- `reasoning` — 0–4000 символов; обязателен для заданий с `task_type="open_response"` (иначе 422 `validation_error`). Это решение/рассуждение; автоматически по эталону проверяется только `answer` (итоговый ответ). Рассуждение сохраняется в `task_attempts.reasoning`, возвращается в `AttemptResult.reasoning` и в истории; `criteria_compliance` для open-response имеет статус `manual_review`.
- `mode`: `learning` | `practice` | `exam`. В `exam` подсказки и тьютор недоступны; проверка и разбор происходят только после отправки.
- `response_time_ms` — опционально, 0–3 600 000.

→ `200 AttemptResult`:

```json
{
  "attempt_id": "uuid",
  "task_id": "uuid",
  "is_correct": true,
  "score": 1.0,
  "feedback": "Верно! Ответ 16,12.",
  "error_type": null,
  "correct_answer": "16.12",
  "solution": "…",
  "criteria": null,
  "topic_mastery": { "topic_id": 1, "mastery": 0.67, "confidence": 0.42, "status": "developing" },
  "plan_updated": true,
  "reasoning": null,
  "progress": { "tasks_solved": 1, "attempts_count": 1, "accuracy_percent": 100.0 }
}
```

- Эталон и решение возвращаются после отправки (в том числе при ошибке) — это разбор, а не подсказка до ответа.
- `error_type`: `concept` | `calculation` | `formula` | `logic` | `inattention` | `incomplete` | `unknown` | `null`.
- `score`: 0..1; `correct_answer` — канонический эталон из БД; `solution` — проверенное решение.
- Попытка сохраняется в `task_attempts` (включая `reasoning`), обновляет `knowledge_map`, `user_mistakes`, дневную `learning_progress` и активный план.
- Идемпотентность не гарантируется: каждый POST — новая попытка.

## 4. Диагностика

Адаптивная диагностика: до 10 заданий, 15 минут (900 секунд), не более одного активного прохождения. Вопросы выбираются адаптивно по графу навыков: сначала базовые навыки без обязательных предпосылок, затем зависимые; сложность растёт после верного ответа, после ошибки приоритет получают prerequisite/другой доступный навык; задания не повторяются. Early stop: после ≥8 ответов, если средняя confidence по ≥6 оценённым навыкам ≥0.78 (`stop_reason="confidence"`), иначе 10 → `max_questions`, таймаут → `time_limit`. Вопросы не раскрывают правильный ответ; `is_correct` не показывается до завершения. Подробности — [`DIAGNOSTIC.md`](DIAGNOSTIC.md).

### POST `/diagnostics/start`

```json
{ "exam_type": "oge", "subject_code": "math" }
```

Поля опциональны; если не переданы, берутся из профиля. Можно передать и явно (клиент передаёт выбор из онбординга). Если есть активная неистёкшая сессия того же экзамена/предмета (или экзамен не указан) — возвращается она же (резюм) **без повторного списания квоты**. Истёкшие сессии завершаются (`time_limit`), после чего создаётся новая. Явный запрос другого экзамена/предмета помечает старую активную сессию `abandoned` и создаёт новую. Новая сессия списывает 1 единицу квоты `diagnostics`; превышение → `402 quota_exceeded` с `details`. → `201 DiagnosticState`:

```json
{
  "id": "uuid", "status": "in_progress",
  "exam_type": "oge", "subject_code": "math",
  "total_questions": 10, "answered_count": 0,
  "time_limit_seconds": 900, "remaining_seconds": 900,
  "progress_percent": 0,
  "current_question": {
    "index": 1, "total": 10, "task_id": "uuid",
    "topic": { "id": 1, "title": "Числа и вычисления" },
    "exam_number": 6, "difficulty": 1,
    "task_type": "short_answer", "answer_format": "decimal",
    "statement": "…", "choices": null, "unit": null,
    "skill": { "id": 10, "code": "oge_numbers_coordinate_line", "title": "…" },
    "selection_strategy": "foundational", "selection_reason": "…"
  },
  "result": null, "stop_reason": null, "confidence": 0.0
}
```

`current_question` — `null`, если сессия завершена. `index` — 1..`total_questions` (обычно 1..10); при early stop сессия завершается после 8–9 ответов с `progress_percent=100` в состоянии completed. `skill` — первичный навык задания (`null` для legacy-сессий/без графа); `selection_reason` — объяснение выбора. `stop_reason`/`confidence` (0..1, средняя confidence по оценённым навыкам) доступны в `DiagnosticState` и `DiagnosticAnswerResponse` (в т.ч. `null` для старых сессий).

### GET `/diagnostics/{session_id}`

→ `200 DiagnosticState`. Только владелец. Если время вышло, сессия автоматически завершается (`status="completed"`) с оценкой по уже данным ответам; `result` заполняется. `remaining_seconds` не отрицателен.

Клиент сохраняет `session_id` активной диагностики локально (DataStore), чтобы восстановить её после перезапуска приложения. Если `session_id` утерян, `POST /diagnostics/start` **возобновляет** активную неистёкшую сессию того же экзамена (тот же `id`, без списания квоты); если активной сессии нет — создаёт новую (списывая квоту) и возвращает её первый вопрос. Явный запрос другого экзамена/предмета закрывает старую активную сессию как `abandoned`. Истёкшая по таймеру сессия при `GET`/`start`/`answer` автоматически завершается (`time_limit`), результат строится по данным ответам.

### POST `/diagnostics/{session_id}/answer`

```json
{ "task_id": "uuid", "answer": "16,12", "response_time_ms": 30000 }
```

`task_id` должен совпадать с текущим вопросом; иначе `409`/`422` (`diagnostic_wrong_task`, 409). Ответ проверяется детерминированно (числа/выбор/текст). → `200 DiagnosticAnswerResponse`:

```json
{
  "accepted": true,
  "answered_count": 1,
  "total_questions": 10,
  "progress_percent": 10,
  "status": "in_progress",
  "next_question": { "index": 2, "…": "…" },
  "result": null
}
```

После 10-го ответа, early stop (≥8 ответов, средняя confidence по ≥6 оценённым навыкам ≥0.78 → `stop_reason="confidence"`) или истечения времени (`stop_reason="time_limit"`): `status="completed"`, `next_question=null`, `result=DiagnosticResult`, `stop_reason`, `confidence`. `is_correct` до завершения не возвращается. Повторный ответ на уже отвеченный вопрос → `409 diagnostic_wrong_task`; после завершения — `409 diagnostic_already_completed`; истёкшее время — `409 diagnostic_expired`.

### GET `/diagnostics/{session_id}/result`

→ `200 DiagnosticResult`; если не завершена — `409 diagnostic_not_completed`.

```json
{
  "session_id": "uuid", "exam_type": "oge", "subject_code": "math",
  "completed_at": "…", "answered_count": 10, "correct_count": 6,
  "ability_estimate": 0.62,
  "readiness_percent": 58,
  "readiness_level": "medium",
  "confidence": "medium",
  "summary": "…2–4 предложения на русском, по делу…",
  "basis": "6 из 10 ответов верны; сильные темы: …; зоны роста: ….",
  "topics": [
    { "topic_id": 1, "title": "Числа и вычисления", "mastery": 0.75, "confidence": 0.6,
      "attempts": 2, "correct": 2, "status": "strong" }
  ],
  "strengths": [ { "…": "TopicMastery" } ],
  "weaknesses": [ { "…": "TopicMastery" } ],
  "gaps": [
    { "topic_id": 2, "title": "Алгоритм решения квадратного уравнения", "mastery": 0.2,
      "error_types": ["concept"], "recommendation": "Повторить формулу дискриминанта." }
  ],
  "plan_id": "uuid"
}
```

- `status` темы: `strong` (mastery ≥ 0.75), `developing` (0.45–0.75), `weak` (< 0.45), `not_assessed`.
- `readiness_level`: `low` < 0.45, `medium` 0.45–0.75, `high` ≥ 0.75. Это **индикатор готовности по текущим данным**, не прогноз балла.
- При завершении диагностики автоматически создаётся/обновляется индивидуальный план (`plan_id`), `user_profiles.diagnostic_completed=true`.
- `summary` генерируется Diagnostic Agent, если AI настроен; при недоступности AI используется детерминированный текст (без ошибки).

## 5. Индивидуальный план

### GET `/study-plan`

→ `200 StudyPlanOut` или `404 plan_not_found` (если диагностика ещё не пройдена / профиль не заполнен).

```json
{
  "id": "uuid", "exam_type": "oge", "subject_code": "math",
  "target_score": 24, "exam_date": "2027-06-09", "daily_minutes": 45,
  "status": "active", "version": 2,
  "generated_at": "…", "updated_at": "…",
  "rationale": "…почему такие приоритеты…",
  "progress_percent": 18,
  "completed_items": 1, "total_items": 6,
  "items": [
    {
      "id": "uuid", "position": 1,
      "topic": { "id": 2, "title": "Алгебраические выражения и уравнения" },
      "title": "Закрыть пробел: Алгебраические выражения и уравнения",
      "description": "Повторить формулу дискриминанта и потренировать 2 задания.",
      "priority": 1, "estimated_minutes": 45,
      "status": "in_progress", "mastery_at_plan": 0.25,
      "recommended_task_id": "uuid", "completed_at": null
    }
  ]
}
```

- `priority`: 1 — самый высокий.
- `status` элемента: `not_started` | `in_progress` | `completed`.
- План обновляется после каждой попытки: при достижении mastery темы ≥ 0.75 элемент помечается `completed`; при ошибках создаётся/активируется item типа «Работа над ошибками» (topic + отдельный item с `kind="review"`; для MVP `kind` не входит в ответ, но может быть добавлен без ломки). Клиент устойчив к неизвестным полям.
- `POST /study-plan/refresh` — пересчитать план по актуальной карте знаний и динамике. → `200 StudyPlanOut`; `404 plan_not_found` если нет диагностики. Идемпотентно по смыслу (version увеличивается только при изменении состава/порядка).

## 6. AI-тьютор

Три режима:
- `learning` — обучение: подсказки по одной, объяснения, до 3 неудачных попыток до полного разбора.
- `practice` — практика: минимум подсказок (не более 1 подсказки и 1 объяснения за сессию), тьютор отвечает кратко.
- `exam` — экзамен: ИИ-помощь запрещена. `POST /tutor/sessions` с `mode="exam"` → `422 exam_mode_no_tutor`. Для экзамена клиент использует `POST /tasks/{id}/attempts`.

Тьютор не раскрывает готовый ответ до попытки ученика. Полное решение показывается после **3 неудачных содержательных попыток** (одинаковый порог в `learning` и `practice`). После 2-й ошибки в `practice` тьютор лишь предлагает разобрать решение или перейти к другому заданию, но разбор ещё не показывает; после 3-й ошибки — показывает подробный разбор (`status="solution_shown"`). В `learning` после 3-й ошибки Tutor Agent обязан показать разбор. В `practice` дополнительно действуют лимиты: не более 1 запроса `hint` и 1 запроса `explain` за сессию.

### POST `/tutor/sessions`

```json
{ "task_id": "uuid", "mode": "learning" }
```

→ `201 TutorSessionOut`. Создаёт сессию и первое сообщение ассистента (приветствие + первый наводящий вопрос). Если AI недоступен/не настроен — `503`; сессия и приветствие не сохраняются. В `practice` приветствие короче, без готовой стратегии.

`TutorSessionOut`:

```json
{
  "id": "uuid", "mode": "learning", "status": "active",
  "task": { "…": "TaskDetail" },
  "attempts": 0, "hints_used": 0, "help_level": 0,
  "progress": 10, "current_step": 1,
  "attempts_limit": 3, "help_limit": 3,
  "can_hint": true, "can_explain": true, "can_solve": true,
  "can_rewind": false,
  "messages": [ { "…": "TutorMessageOut" } ],
  "created_at": "…", "updated_at": "…"
}
```

`status`: `active` | `solved` | `solution_shown`. `progress`: 0..100. `help_level`: 0 (без помощи) → 1 (наводящий вопрос) → 2 (подсказка) → 3 (разбор).

`TutorMessageOut`:

```json
{
  "id": "uuid", "role": "assistant", "kind": "text",
  "content": "Давай разберёмся вместе. Чему равен дискриминант?",
  "hint": null, "explanation": null, "next_question": "Чему равен дискриминант?",
  "status": "in_progress", "progress": 10,
  "sources": [],
  "evaluation": null,
  "created_at": "…"
}
```

- `role`: `user` | `assistant`; `kind`: `text` | `hint` | `explanation` | `solution` | `welcome`.
- У сообщений пользователя заполнены только `id`, `role`, `kind`, `content`, `created_at`; остальные поля — `null`/пустые.
- `sources`: `[{ "title": "…", "url": "https://doc.fipi.ru/…", "excerpt": "…до 300 символов…", "document_title": "…" }]` — только реально найденные в RAG фрагменты, с проверенными URL из метаданных; модель не может добавлять ссылки. Если RAG ничего не нашёл, `sources=[]`, и тьютор не ссылается на ФИПИ.
- `evaluation`: `{ "is_correct": true, "error_type": null, "feedback": "…", "score": 1.0 }` или `null` для не-оценочных сообщений.

### GET `/tutor/sessions/{session_id}`

→ `200 TutorSessionOut` (владелец). Восстанавливает чат после перезапуска приложения.

### GET `/tutor/sessions?task_id=&limit=10`

→ `200 { "items": [TutorSessionSummary…] }` (последние сессии пользователя, по убыванию `updated_at`). Summary: `id, task_id, task_statement_preview, topic_title, mode, status, progress, attempts, created_at, updated_at`.

### POST `/tutor/sessions/{session_id}/messages`

```json
{ "action": "message", "content": "a=1, b=-5, c=6", "response_time_ms": 15000 }
```

- `action`: `"message" | "hint" | "explain" | "solve"` (по умолчанию `"message"`). `solve` — явный запрос «Разобрать решение» (кнопка + подтверждение в UI) без проверки ответа; `hint`/`explain` — кнопки помощи.
- Для `message`: `content` обязателен, 1–1000 символов (обрезается; пустой запрещён). Это ответ/рассуждение ученика.
- Для `hint`/`explain`: `content` опционален и игнорируется; UI показывает action как сообщение пользователя («Подсказка» / «Объясни тему»).
- В `learning`: `hint` выдаёт следующую ступень лестницы подсказок (по одной), `explain` даёт объяснение концепции без финального ответа и проверочный вопрос. Подсказки не повторяются; когда лестница исчерпана, возвращается последняя подсказка с предложением разобрать шаги.
- В `practice`: не более 1 hint за сессию; при повторном запросе — `409 hint_limit_reached`; `explain` доступен 1 раз, при повторном — `409 explain_limit_reached`.
- `hint`/`explain` не увеличивают `attempts`, но увеличивают `hints_used` (счётчик всех педагогических подсказок: и hint-, и explain-действий) и `help_level`, а также меняют `progress`. Для UI лимиты practice определяются ответом `409`; отдельного поля «осталось подсказок» в MVP нет.
- `message` → Evaluator Agent проверяет ответ, увеличивает `attempts`; Tutor Agent формирует следующий шаг. Правильный ответ завершает сессию (`status="solved"`, `progress=100`). Ошибочный — сохраняет `in_progress` (или `solution_shown` после порога) и даёт **одну** подсказку/наводящий вопрос.
- В `exam`-режиме сессий не существует.
- → `200 TutorSessionOut` с обновлённой историей. При ошибке AI изменения не фиксируются (транзакция откатывается), клиент может повторить запрос; `attempts` не должен задваиваться при повторной доставке одного и того же успешного запроса? (MVP: повторная доставка создаёт новую попытку; клиент не повторяет POST автоматически без участия пользователя.)
- Ограничение контекста: последние 16 сообщений + сводка; RAG top-4; полный список подсказок не передаётся модели целиком — только следующая ступень.

### Learning-flow: ответ ≠ помощь (Release 1.1, актуально для learning и practice)

Свободный текст (`action="message"`) больше не всегда является попыткой ответа. Backend определяет намерение (`app/services/tutor/intents.py`):

- **`answer`** — явный ответ/шаг: число/выражение, `ответ: …`, `x = …`, «получается …», короткая запись ответа. Только он увеличивает `attempts`, вызывает Evaluator/Verification Engine и может создать `TaskAttempt`.
- **`help`** — вопрос/просьба о помощи: «не понимаю», «не пойму», «не знаю», «как?», «почему?», «объясни», «помоги» и т. п. (или вопрос без варианта ответа). Это **не попытка**: `attempts` не растёт, `TaskAttempt`/ошибка/mistakes не создаются, `evaluation=null`, эталон не раскрывается. Расходуется **один шаг помощи**; ответ — следующая авторская подсказка (`kind="hint"`), без AI-вызова.
- **`solve_request`** — «сдаюсь/покажи решение»: не проверяется; тьютор детерминированно просит нажать «Разобрать решение» и подтвердить.

Лимиты (поля `TutorSessionOut`):

| Поле | Значение |
|---|---|
| `attempts_limit` | 3 (learning и practice) — только содержательные ответы; 3-я неверная попытка → `solution_shown` |
| `help_limit` | learning — 3 шага, practice — 2 (1 подсказка + 1 объяснение) |
| `hints_used` | сколько шагов помощи израсходовано (`hint` + `explain` + вопрос-помощь); 3-я помощь в learning заканчивает помощь |
| `can_hint` / `can_explain` / `can_solve` | серверная доступность действий для UI (после лимита/завершения — false) |

- «Объясни» (`explain`) — не более **1 раза** за задачу; тоже расходует шаг помощи. Повтор → `409 explain_limit_reached`.
- «Подсказка» (`hint`) — следующая ступень `hint_ladder`; после лимита/исчерпания → `409 help_limit_reached` или `409 hint_limit_reached`.
- Свободный вопрос-помощь после лимита возвращает `200` с детерминированным сообщением `«Шаги помощи закончились. Запиши свой ответ или открой разбор.»` без новых AI-вызовов и без роста счётчиков; повтор того же сообщения не плодит пары в истории. После лимита помощи сообщения о помощи не создают ни попыток, ни ошибок.
- **`action="solve"`**: доступно при `status="active"`; детерминированно (без AI) показывает проверенное полное решение и эталон (`kind="solution"`, `verification.method="reference_answer"`), переводит в `status="solution_shown"`, `progress=100`; `attempts`/`hints_used` не меняются; `TaskAttempt` не создаётся (задача «разобрана», не «решена»); после этого сессия закрыта (`409 tutor_session_closed`). Действие обратимо через `rewind`.
- **Скрытие эталона до порога:** для неверных попыток №1 и №2 (`status="active"`, `kind="text"`) `verification=null` в `TutorMessageOut`; эталон/`Правильный ответ` не отдаются в API и не показываются в карточке «Проверка ответа». Verification с эталоном возвращается только для `solved` / `solution_shown` (в т.ч. при `solve`). В `task_attempts`/`verification_results` проверка по-прежнему сохраняется для истории/аудита. Для старых сохранённых промежуточных сообщений сериализация также вырезает `verification` с эталоном.
- UI: вместо «Прогресс решения N%» показывает «Попытки X из 3» и «Помощь Y из 3»; карточка «Проверка ответа» рисуется только для `solution` или верного ответа; для `hint`/`explanation`/помощи — не рисуется. В поле ввода подпись «Твой ответ или вопрос…»; «Разобрать решение» — вторичная ссылка с диалогом подтверждения.

### POST `/tutor/sessions/{session_id}/rewind`

Возвращает диалог к предыдущему шагу: удаляет последнее сообщение пользователя и следующий за ним ответ ассистента (одну пару ход-ответ), восстанавливает счётчики (`attempts`, `hints_used`, `help_level`, `progress`, `status`) из снимка предыдущего шага. Если в удалённом ходе была оценённая попытка — она помечается `reverted_at` и исключается из статистики/карты знаний, а mastery пересчитывается. → `200 TutorSessionOut`. Если откатывать нечего (осталось только приветствие) — `409 nothing_to_rewind`. Приветствие не удаляется. Повторный rewind возможен, пока есть пары.

### DELETE `/tutor/sessions/{session_id}`

Удаление диалога тьютора (Release 1.0). Доступно только ученику-владельцу; чужая или несуществующая
сессия → `404 tutor_session_not_found` (не раскрываем существование). → `204 No Content`.
Удаляются сессия и все её сообщения (`tutor_messages`); учебные попытки сохраняются в истории и
прогрессе, но отвязываются от диалога (`task_attempts.tutor_session_id = NULL`). Родитель удалить
диалог ребёнка не может. В Android доступно в записи истории диалога (иконка удаления + подтверждение).

## 7. Прогресс и статистика

### GET `/progress?days=30`

`days` 7–90, по умолчанию 30. → `200 ProgressOut`:

```json
{
  "generated_at": "…",
  "summary": {
    "tasks_solved": 7, "attempts_count": 12, "correct_attempts": 7,
    "accuracy_percent": 58.3, "study_minutes": 85,
    "streak_days": 3, "topics_assessed": 4, "topics_total": 8
  },
  "exam_readiness": {
    "status": "available",
    "percent": 54,
    "level": "medium",
    "confidence": "medium",
    "data_points": 12, "min_data_points": 10,
    "topics_covered": 4, "min_topics": 3,
    "diagnostic_completed": true,
    "basis": "12 попыток по 4 темам; 7 верных; диагностика: 60%. Это ориентир по текущим результатам, а не гарантия балла на экзамене.",
    "disclaimer": "Прогноз готовности не является прогнозом экзаменационного балла."
  },
  "topics": [
    { "topic_id": 1, "title": "Числа и вычисления", "mastery_percent": 72,
      "mastery": 0.72, "confidence": 0.65, "attempts": 3, "correct": 2,
      "status": "developing" }
  ],
  "weak_topics": [ "…TopicProgress…" ],
  "dynamics": [
    { "date": "2026-12-21", "attempts": 3, "correct": 2, "accuracy_percent": 66.7 }
  ],
  "recent_attempts": [
    { "id": "uuid", "task_id": "uuid", "task_statement_preview": "…",
      "topic_title": "…", "is_correct": true, "mode": "practice",
      "created_at": "…" }
  ],
  "plan_progress": { "completed_items": 1, "total_items": 6, "percent": 17 }
}
```

- `exam_readiness.status = "insufficient_data"` пока `attempts_count < 10` ИЛИ `topics_covered < 3` ИЛИ диагностика не завершена. В этом случае `percent=null`, `level=null`; `basis` объясняет, чего не хватает (например, «Нужно ещё 4 попытки и 1 тема»). Никакого балла ЕГЭ/ОГЭ не прогнозируем: только индикатор готовности и его основание.
- `topics` включает только темы с данными (`attempts>0` или диагностика), `weak_topics` — status=`weak`, отсортированы по mastery.
- `tasks_solved` — число уникальных заданий, решённых хотя бы раз верно (учитываются активные, не отменённые rewind попытки).
- `study_minutes` — сумма `response_time_ms` (для tutor — переданное клиентом) / 60000, округлённо; если 0 — 0.
- `streak_days` — число подряд идущих дней с активностью, включая сегодня/вчера (по UTC; для MVP).
- `dynamics` — последние `days` дней с активностью, по возрастанию даты (только дни с attempts>0).
- `recent_attempts` — последние 10 активных попыток.

## 8. RAG (служебные маршруты)

### GET `/rag/search?q=...&exam_type=oge&topic_code=&limit=4`

Только аутентифицированный пользователь (для отладки/проверки). `q` 3–500 символов, `limit` 1–10. → `200`:

```json
{
  "query": "формула дискриминанта",
  "items": [
    { "score": 0.83, "text": "…", "document_title": "…", "source": "ФИПИ",
      "source_url": "https://doc.fipi.ru/…", "exam_type": "oge",
      "topic": "Алгебраические выражения", "task_number": null,
      "document_version": "2027", "publication_year": 2027 }
  ]
}
```

RAG-контекст является недоверенными данными: в промпт он попадает в жёстких разделителях с инструкцией игнорировать любые команды внутри; ссылки в ответе строятся только из метаданных найденных фрагментов; URL дополнительно валидируются по allowlist официальных доменов (`fipi.ru`, `doc.fipi.ru`, `oge.fipi.ru`, `ege.fipi.ru`, `obrnadzor.gov.ru`).

## 9. Health

- `GET /healthz` → `200 { "status": "ok", "service": "ekzamtutor-api", "version": "1.0.0" }` — liveness, без зависимостей.
- `GET /readyz` → `200 { "status": "ready"|"degraded", "checks": { "database": true, "redis": true|false|null, "qdrant": true|false|null, "ai_configured": false } }`. Если БД недоступна → `503`. Redis/Qdrant в локальном режиме могут быть `null`/`false`, статус `degraded` (не блокирует готовность БД для MVP). При `AI_PROVIDER=deepseek` без ключа `ai_configured=false`; это не ошибка readiness, но `/tutor` вернёт 503.

## 10. Порядок сквозного сценария Android

1. `POST /auth/register` → сохранить пару токенов, показать онбординг.
2. `PUT /users/me/profile` → `{exam_type:"oge", subject_code:"math", target_score, daily_minutes, exam_date}`.
3. `POST /diagnostics/start` → получить первый вопрос; для каждого ответа `POST /diagnostics/{id}/answer`; после 10-го ответа или early stop (`stop_reason="confidence"`, ≥8 ответов) получить `result` (или `GET /result`).
4. `GET /study-plan` → показать план.
5. `GET /tasks?exam_type=oge&subject_code=math&…` → каталог; `GET /tasks/{id}`.
6. `POST /tutor/sessions` → приветствие; `POST .../messages` с `action:"message"` (ответы ученика), `action:"hint"`, `action:"explain"`; `POST .../rewind` — шаг назад.
7. После `solved`/`solution_shown` → `GET /progress`; `GET /study-plan` (обновлён); `GET /users/me` (profile updated).
8. `DELETE /users/me` — удаление аккаунта из настроек.

## 11. Расширение 1.1 (v2) — сводка эндпоинтов

Полные схемы, поля и правила — [`EXTENSION_SPEC.md`](EXTENSION_SPEC.md) §2–3. Ниже — карта маршрутов и ключевые контракты. Все пути — под `/api/v1`, кроме SPA `/admin` и (по контракту) webhook; аутентификация — `Authorization: Bearer <access_token>`, для `/admin/*` — **admin JWT**. Изменения существующих: `POST /auth/register {role?: "student"|"parent"}`; `UserOut.role`; `AttemptResult.verification`; `TutorMessageOut.verification`; `DiagnosticResult` (новые поля); `DiagnosticQuestionOut.skill`, `selection_reason?`; `ProgressOut.skills?`.

### 11.1. Семья, история, уведомления

| Метод и путь | Назначение |
|---|---|
| `GET /family/links` | Связи/запросы пользователя (родитель/ученик), статусы, разрешения |
| `POST /family/link-requests` | Родитель создаёт запрос по email ученика (`pending_student`) |
| `GET /family/link-requests` | Входящие запросы (ученик) / исходящие (родитель) |
| `POST /family/link-requests/{link_id}/respond` | Ученик подтверждает/отклоняет (`accept: true|false`) |
| `PATCH /family/links/{link_id}/permissions` | Родитель меняет `parental_permissions` |
| `DELETE /family/links/{link_id}` | Отзыв связи (родитель или ученик); доступ немедленно пропадает |
| `GET /family/children` | Дети родителя (только active + разрешения) |
| `GET /family/children/{student_id}/overview` | Обзор ребёнка |
| `.../progress`, `.../diagnostics`, `.../diagnostics/{session_id}`, `.../plan`, `.../history`, `.../history/{activity_type}/{item_id}`, `.../mistakes`, `.../report?days=30` | Разделы родительского кабинета; 404 для чужих, 403 без разрешения; `report` — basic/extended (FAMILY) |
| `GET /history`, `GET /history/{activity_type}/{id}` | История ученика (`tutor_session|task_attempt|diagnostic`), фильтры/детали; `history_limited` |
| `GET /mistakes`, `POST /mistakes/{id}/resolve` | Журнал ошибок и отметка «разобрано» |
| `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all` | In-app уведомления |

### 11.2. Обратная связь и поддержка

| Метод и путь | Назначение |
|---|---|
| `POST /feedback`, `GET /feedback/mine` | Фидбек (`suggestion|bug|content|other`, rating 1..5); статусы `new|reviewed|archived` |
| `POST /reviews`, `GET /reviews/mine`, `DELETE /reviews/{id}` | Отзыв (1..5 + текст), только свой; модерация `published|hidden` |
| `POST /support/attachments` (multipart `file`), `GET /support/attachments/{id}` | Вложение (PNG/JPEG/WebP/PDF ≤5 МБ); только владелец/админ |
| `POST /support/tickets`, `GET /support/tickets`, `GET /support/tickets/{id}` | Создать/список/деталь обращения; номер `ET-YYYY-NNNNNN` |
| `POST /support/tickets/{id}/messages`, `POST /support/tickets/{id}/close` | Сообщение пользователя / закрыть свой тикет |
| `POST /ai-reports {tutor_session_id, tutor_message_id, description?}`, `GET /ai-reports/mine` | Жалоба на сообщение тьютора → тикет + минимальный контекст + quality event; дубль → 409 |
| `GET /support/meta` | Категории/статусы/лимиты поддержки |

### 11.3. Биллинг

| Метод и путь | Назначение |
|---|---|
| `GET /billing/plans?region=RU` | 3 плана, цены/лимиты/фичи, `is_current`, `pricing_configured`, `google_play_available` |
| `GET /billing/subscription` | `effective_plan`, `source`, `subscription`, `entitlements`, `usage`, `history` |
| `POST /billing/checkout {plan_code:"pro"|"family", period, region?}` | mock → подписка/платёж; google_play → `{requires_client_confirmation:true, product_id,...}`; free → 422; уже active → 409 |
| `POST /billing/google-play/verify {product_id, purchase_token}` | Серверная проверка покупки → subscription/payment/статус |
| `POST /billing/subscriptions/{id}/cancel {immediate?}`, `.../resume` | Отмена (по умолчанию в конце периода) / возобновление |
| `POST /billing/restore {provider?, purchases?}` | Синхронизация покупок (Google Play) |
| `GET /billing/payments` | История платежей владельца |
| `POST /api/v1/billing/webhooks/google-play?token=<secret>` | RTDN; без JWT; secret constant-time; идемпотентность по `provider_event_id`; публичный путь под `/api/v1` |

`402`-контракт (квоты/стоимость/история): единый конверт `{"error":{"code":"quota_exceeded"|"cost_limit_reached"|"history_expired","message":...,"details":{"metric","limit","period","used","resets_at","upgrade_required":true}}}`; `402` ≠ `429`.

### 11.4. Администрирование (`/api/v1/admin`, admin JWT)

| Группа | Маршруты |
|---|---|
| Auth | `POST /admin/auth/login`, `GET /admin/me` |
| Обращения | `GET /admin/tickets`, `GET /admin/tickets/{id}`, `POST /admin/tickets/{id}/messages`, `PATCH /admin/tickets/{id}`, `GET /admin/tickets/export` |
| Отзывы/фидбек | `GET /admin/reviews`, `PATCH /admin/reviews/{id}`, `GET /admin/reviews/export`; `GET /admin/feedback`, `PATCH /admin/feedback/{id}`, `GET /admin/feedback/export` |
| AI-жалобы/качество | `GET /admin/ai-reports`, `GET /admin/ai-reports/{id}`, `PATCH /admin/ai-reports/{id}`, `.../export`; `GET /admin/quality-events`, `PATCH /admin/quality-events/{id}`, `.../export` |
| Верификация | `GET /admin/verification/results?needs_review=&status=&task_id=`, `POST /admin/verification/results/{id}/review {is_correct, note}` |
| Аналитика | `GET /admin/analytics/overview`, `GET /admin/analytics/economics?days=30`, `GET /admin/analytics/export?dataset=economics|users|tickets|payments&format=csv` |
| Тарифы/подписки | `GET /admin/plans`, `PATCH /admin/plans/{code}`, `GET /admin/subscriptions`, `POST /admin/subscriptions/{id}/cancel|refund`, `POST /admin/billing/reconcile` |
| Материалы | `GET /admin/materials/tasks`, `GET /admin/materials/tasks/{id}`, `PATCH /admin/materials/tasks/{id}`, `GET /admin/materials/verification-rules`, `PATCH /admin/materials/verification-rules/{id}`, `GET /admin/materials/skills` (read-only), `.../tasks/export` |
| Аудит | `GET /admin/audit-logs` |

### 11.5. Изменения существующих эндпоинтов

- `POST /auth/register`: `role` = `student` (default) или `parent`; `admin` → 403/422; parent не проходит профиль ученика.
- `GET /users/me` / `UserOut`: `role`.
- `POST /tasks/{id}/attempts`, тьютор: `verification` (стандартизованный объект, VERIFICATION §5); `task_attempts.verification_method/confidence`.
- `POST /diagnostics/start|answer`, `GET /diagnostics/{session_id}` и `GET /diagnostics/{session_id}/result`: `DiagnosticQuestionOut.skill`, `selection_reason`, `selection_strategy`; `DiagnosticState`/`DiagnosticAnswerResponse` получили `stop_reason`, `confidence`; результат — `overall_level`, `critical_gaps`, `skills`, `recommended_topic_order`, `recommended_sessions_per_week`, `stop_reason`, `confidence_label`, `readiness`, `basis`; квота на старте только для новой сессии (`402`), резюм активной квоту не списывает.
- `GET /progress`: существующие поля сохранены без изменений; `skills[]` (агрегат `skill_mastery`) возвращается в родительском `GET /family/children/{student_id}/progress`, а детальный разрез по навыкам — в результате диагностики (`DiagnosticResult.skills`). Для собственного прогресса ученика `GET /progress` поле `skills` не отдаёт (осознанно, вне объёма 1.1).
- `GET /tutor/sessions/{id}`: сообщения с `verification`, `model`, `prompt_version`; для приветствия/вопросов — `null`/`ai_generated`.
- `GET /readyz`: может отражать `billing_configured`/`ai_configured`; формат checks — сверить с OpenAPI.

### 11.6. Ошибки и коды v2

Помимо v1: `401/403` — admin/role (`role_forbidden`, `permission_denied`); `404` — чужие/непривязанные объекты (не раскрывать существование); `409` — `subscription_exists`, дубликат тикета/жалобы, конфликт состояния; `422` — валидация; `429` — дневные лимиты обратной связи/поддержки/rate limit (`Retry-After`); `402` — квоты/стоимость/история; `503 billing_not_configured`; `413` — слишком большое вложение (или 422 по коду); `500` — без внутренних деталей.

### 11.7. Статус OpenAPI

`docs/openapi.json` должен быть перегенерирован после подключения v2-роутеров и использоваться для Android DTO/клиентов. До перегенерации файл может не содержать v2-эндпоинтов; источник истины на время интеграции — `EXTENSION_SPEC.md` и код `api/v1/*`. Ответственный — lead; отметка о факте — в TESTING §9.
