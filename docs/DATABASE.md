# Модель данных ExamTutor

СУБД: **PostgreSQL 16** (production/Compose), SQLAlchemy 2 async + Alembic. Миграция: [`backend/migrations/versions/0001_initial.py`](../backend/migrations/versions/0001_initial.py). Для unit-тестов допустим SQLite (`aiosqlite`), но интеграционный/локальный запуск проверен на PostgreSQL.

- 22 таблицы; все PK — UUID (кроме справочников `subjects`, `exams`, `topics`, у них integer identity) или integer для справочников.
- Время — `TIMESTAMPTZ` (UTC). JSON-поля — `JSONB` (совместимый variant для SQLite).
- Email хранится в lower-case; пароль — только Argon2id-хеш.
- Каскады: пользовательские таблицы ссылаются на `users.id` с `ON DELETE CASCADE`; контент (subjects/tasks/topics) — глобальный, не удаляется с пользователем.
- Имена ограничений/индексов заданы naming convention в `app/db/base.py`.

## 1. ER-диаграмма (основные связи)

```mermaid
erDiagram
    USERS ||--|| USER_PROFILES : has
    USERS ||--o{ REFRESH_TOKENS : owns
    USERS ||--o{ DIAGNOSTIC_SESSIONS : takes
    USERS ||--o{ STUDY_PLANS : has
    USERS ||--o{ TUTOR_SESSIONS : opens
    USERS ||--o{ TASK_ATTEMPTS : makes
    USERS ||--o{ KNOWLEDGE_MAP : accumulates
    USERS ||--o{ LEARNING_PROGRESS : daily
    USERS ||--o{ USER_MISTAKES : has

    SUBJECTS ||--o{ EXAMS : offers
    SUBJECTS ||--o{ TOPICS : includes
    EXAMS ||--o{ TOPICS : exam_topics
    SUBJECTS ||--o{ TASKS : contains
    TOPICS ||--o{ TASKS : groups
    TASKS ||--|| TASK_ANSWERS : reference
    TASKS ||--o{ TASK_SOURCES : provenance
    TASKS ||--o{ TASK_ATTEMPTS : attempted
    TASKS ||--o{ USER_MISTAKES : mistakes

    DIAGNOSTIC_SESSIONS ||--o{ DIAGNOSTIC_ANSWERS : contains
    STUDY_PLANS ||--o{ STUDY_PLAN_ITEMS : contains
    TOPICS ||--o{ STUDY_PLAN_ITEMS : planned
    TUTOR_SESSIONS ||--o{ TUTOR_MESSAGES : contains
    TUTOR_SESSIONS ||--o{ TASK_ATTEMPTS : recorded
    RAG_DOCUMENTS ||--o{ RAG_CHUNKS : contains

    USERS ||--o{ AI_USAGE_LOGS : usage
    TUTOR_SESSIONS ||--o{ AI_USAGE_LOGS : usage
```

Qdrant хранит векторы RAG-чанков; PostgreSQL `rag_documents`/`rag_chunks` — метаданные и текст для воспроизводимости. Id чанка в Qdrant — детерминированный UUID5 от `document_slug:chunk_index`, совпадает с `rag_chunks.id`.

## 2. Таблицы

### Пользователи и доступ

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `users` | id UUID PK, email unique (lower), password_hash, display_name, role, is_active, created_at, updated_at, last_login_at | Минимум ПДн. Пароль/токены не логируются. |
| `user_profiles` | user_id PK/FK→users CASCADE, exam_type (oge/ege), subject_id FK, target_score, exam_date nullable, daily_minutes, onboarding_completed, diagnostic_completed, timestamps | 1:1. Check-constraints на target_score/daily_minutes. При смене экзамена диагностика сбрасывается/план архивируется. |
| `refresh_tokens` | id, user_id FK CASCADE, jti unique, expires_at, revoked_at, created_at | Ротация: старый отзывается; повторное использование → 401. |

### Каталог и контент

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `subjects` | id, code unique (`math`), name, description, is_active | Расширяемо: русский/физика/… |
| `exams` | id, subject_id FK, code unique (`oge_math`, `ege_math`), exam_type, title, max_primary_score, duration_minutes, is_active | ОГЭ 31 балл, ЕГЭ профиль 32; 235 мин. |
| `topics` | id, subject_id FK, exam_type, code unique в рамках экзамена, title, description, order_index | 7 ОГЭ + 8 ЕГЭ тем в seed. |
| `tasks` | id UUID, subject_id, exam_type, topic_id, exam_number, difficulty 1–5, task_type, answer_format, statement, choices JSONB, correct_answer (ETL/эталон), tolerance, unit, hint_ladder JSONB, concept_explanation, solution, criteria JSONB, is_verified, content_kind/source_kind, timestamps | В публичных схемах `correct_answer`, `solution`, `hint_ladder`, `concept_explanation` не отдаются. `tasks` — проверенные задания; `is_verified` фильтрует каталог. |
| `task_answers` | id, task_id FK CASCADE, answer_text, is_canonical, criteria JSONB, explanation, source_id nullable | Эталон(ы) и критерии; канонический ответ один на задание (уникальность/валидация в seed). |
| `task_sources` | id, task_id FK CASCADE, title, url nullable, publisher, publication_year, document_version, kind | Провенанс. Для авторских — ExamTutor Original, url=null. |
| `rag_documents` | id UUID, slug unique, document_title, source, source_url, document_version, publication_year, exam_type, subject_id, document_kind, license_note, file_name, sha256, status, timestamps | 6 официальных документов ФИПИ 2027. |
| `rag_chunks` | id UUID, document_id FK CASCADE, chunk_index, text, token_count, topic, task_number, content_hash, embedding_id, unique(document_id, chunk_index) | 52 проверенных чанка; текст — очищенный официальный. |

### Диагностика и обучение

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `diagnostic_sessions` | id UUID, user_id FK CASCADE, exam_type, subject_id, status (in_progress/completed/abandoned), total_questions=10, answered_count, current_task_id, asked_task_ids JSONB, ability_theta, started_at, completed_at, time_limit_seconds, expires_at?, result_json? | Один активный поток на пользователя (старый помечается abandoned); таймер 900 с. |
| `diagnostic_answers` | id, session_id FK CASCADE, task_id FK, position, user_answer, normalized_answer, is_correct, score, error_type, response_time_ms, ability_before/after, created_at | Уникальность (session_id, position) / task. |
| `knowledge_map` | id, user_id FK CASCADE, topic_id FK, mastery NUMERIC/float, confidence, attempts_count, correct_count, updated_at, unique(user_id, topic_id) | Агрегат mastery; пересчитывается из активных попыток. |
| `task_attempts` | id UUID, user_id FK CASCADE, task_id FK, tutor_session_id FK nullable, answer, normalized_answer, is_correct, score, error_type, mode (learning/practice/exam), source (standalone/tutor), feedback, response_time_ms, feed/reverted_at?, created_at | Активные = `reverted_at IS NULL`. Rewind помечает `reverted_at` и пересчитывает агрегаты. Индексы user_id/created_at, task_id, tutor_session_id. |
| `learning_progress` | id, user_id FK CASCADE, activity_date DATE, attempts_count, correct_count, study_minutes, tasks_solved?, timestamps, unique(user_id, activity_date) | Дневная агрегация для streak/динамики. |
| `user_mistakes` | id, user_id FK CASCADE, task_id FK, topic_id FK, error_type, attempts_count, status (open/resolved), last_attempt_at, resolved_at, unique(user_id, task_id, error_type)? | Для повторных ошибок и плана. |
| `study_plans` | id UUID, user_id FK CASCADE, exam_type, subject_id, status (active/archived), target_score, exam_date, daily_minutes, version, rationale, plan_signature, generated_at, updated_at, unique partial active per user? | Активный план один; старые архивируются. |
| `study_plan_items` | id UUID, plan_id FK CASCADE, topic_id FK, position, kind (review/gap/practice), title, description, priority, estimated_minutes, status (not_started/in_progress/completed), mastery_at_plan, recommended_task_id nullable, completed_at, unique(plan_id, position)? | Позиции плана. |

### AI-тьютор и телеметрия

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `tutor_sessions` | id UUID, user_id FK CASCADE, task_id FK, mode (learning/practice), status (active/solved/solution_shown), attempts, hints_used, help_level 0–3, progress 0–100, current_step, hint_index, explain_count, hint_limit_hit?, explain_limit_hit?, created_at, updated_at, completed_at | Ownership по user_id. В exam сессии не создаются. |
| `tutor_messages` | id UUID, session_id FK CASCADE, role (user/assistant), kind (text/hint/explanation/solution/welcome), content, hint, explanation, next_question, status, progress, sources JSONB, evaluation JSONB, state_snapshot JSONB, turn_index, created_at | `state_snapshot` — для rewind; удалённые при откате сообщения удаляются; снимок предыдущего шага восстанавливает счётчики. |
| `ai_usage_logs` | id, user_id FK CASCADE nullable, tutor_session_id nullable, role, model, provider, prompt_tokens, completion_tokens, total_tokens, cache_hit/miss tokens, estimated_cost_usd, latency_ms, status, error_code, request_id, created_at | Без содержимого промптов/ответов. Используется для контроля стоимости. |

## 3. Индексы и ограничения

- Уникальные: `users.email`, `subjects.code`, `exams.code`, `refresh_tokens.jti`, `topics(exam_type, code)`, `topics(subject_id, code)` (по миграции), `rag_documents.slug`, `rag_chunks(document_id, chunk_index)`, `knowledge_map(user_id, topic_id)`, `learning_progress(user_id, activity_date)`, `diagnostic_answers(session_id, position)`.
- Индексы под выборки: `tasks(exam_type, subject_id, topic_id, difficulty, exam_number)`, `tasks(exam_type, exam_number)`, `task_attempts(user_id, created_at)`, `task_attempts(tutor_session_id)`, `diagnostic_sessions(user_id, status)`, `tutor_sessions(user_id, updated_at)`, `tutor_messages(session_id, turn_index)`, `study_plan_items(plan_id, position)`, `ai_usage_logs(user_id, created_at)`, `refresh_tokens(user_id, expires_at)`.
- Check constraints: сложность 1–5; progress 0–100; help_level 0–3; target_score/daily_minutes; количество вопросов; статусы enum/check. Валидация seed проверяет ссылочную целостность тем/заданий/чанков.
- `ON DELETE CASCADE` от `users` — во всех пользовательских таблицах (см. ER); от `tasks` — task_answers/sources/attempts/mistakes; от `diagnostic_sessions` — diagnostic_answers; от `study_plans` — items; от `tutor_sessions` — messages; от `rag_documents` — chunks.
- Для `tutor_sessions`/`diagnostic_sessions` доступ всегда фильтруется `user_id`; чужой id → 404 (не раскрываем существование).
- Seed: `tasks.id = uuid5(NAMESPACE_URL, "https://exam-tutor.local/tasks/{slug}")`, `rag_documents.id = uuid5(..., "/rag/{slug}")`; повторный запуск обновляет/создаёт без дублей.

## 4. Приватность и retention

- Храним: email, display_name, хеш пароля, учебные цели и результаты, диалоги/попытки, AI-метаданные. **Не храним**: ФИО, телефон, адрес, школу/класс, точную дату рождения, геолокацию, документы, фото, платёжные данные.
- `DELETE /users/me` каскадно удаляет все пользовательские строки, включая refresh-токены, сообщения, попытки, knowledge map, планы, прогресс, ошибки, AI usage с user_id. После удаления вход невозможен. Локальные токены/настройки Android очищаются.
- RAG-документы и задания — общие, не персональные. Диалоги тьютора могут содержать данные, введённые учеником; UI предупреждает не вводить личные данные; AI-логи не содержат содержимого сообщений. Бэкапы/ретенция логов — зона эксплуатации (DEPLOYMENT/RUNBOOK) и должна быть настроена до production.
- Приватность несовершеннолетних и правовые риски — [SECURITY.md](SECURITY.md) §8.

## 5. Проверка

- `alembic upgrade head` на чистой PostgreSQL 16 (pgserver) — проверено; миграция создаёт 22 таблицы.
- Seed: 1 предмет, 2 экзамена, 15 тем, 30 заданий, 30 эталонов, 30 источников, 6 RAG-документов, 52 чанка; idempotent повторный запуск.
- Тесты: `backend/tests/test_domain_*.py` (алгоритмы), `test_rag_core.py`, `test_ai_*.py`, `test_tutor_state.py`; HTTP E2E — `scripts/smoke_e2e.py`.
- Ограничение: автоматического теста полного каскада DELETE на уровне БД в pytest нет; каскад проверен в HTTP E2E (после удаления login → 401; повторный доступ невозможен) и структурно — в миграции/моделях. Рекомендуется добавить тест с подсчётом строк во всех таблицах (см. TESTING/ROADMAP).
