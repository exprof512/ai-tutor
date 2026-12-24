# Модель данных ExamTutor

СУБД: **PostgreSQL 16** (production/Compose), SQLAlchemy 2 async + Alembic. Миграции: [`backend/migrations/versions/0001_initial.py`](../backend/migrations/versions/0001_initial.py) (MVP, 22 таблицы), [`backend/migrations/versions/0002_extension_v2.py`](../backend/migrations/versions/0002_extension_v2.py) (расширение 1.1: **30 новых таблиц** → 52 по миграциям; поля существующих таблиц) и [`backend/migrations/versions/0003_attempt_reasoning.py`](../backend/migrations/versions/0003_attempt_reasoning.py) (`task_attempts.reasoning` для open-response; актуальный head — `0003_attempt_reasoning`). Для unit-тестов допустим SQLite (`aiosqlite`), но интеграционный/локальный запуск проверен на PostgreSQL.

- 52 таблицы по миграциям (22 базовых + 30 новых; фактическое число в живой БД подтвердить `alembic current`/`\dt` — за lead). Все PK — UUID (кроме справочников `subjects`, `exams`, `topics`, `skill_nodes`, у них integer identity).
- Время — `TIMESTAMPTZ` (UTC). JSON-поля — `JSONB` (совместимый variant для SQLite).
- Email хранится в lower-case; пароль — только Argon2id-хеш.
- Каскады: пользовательские таблицы ссылаются на `users.id` с `ON DELETE CASCADE`; контент (subjects/tasks/topics/skills) — глобальный, не удаляется с пользователем; family link/child — CASCADE (см. §6).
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
| `diagnostic_sessions` | id UUID, user_id FK CASCADE, exam_type, subject_code, status (in_progress/completed/abandoned), total_questions=10, answered_count, correct_count, current_task_id, asked_task_ids JSONB, ability_estimate, stop_reason, confidence, started_at, completed_at, time_limit_seconds, expires_at, readiness_percent, result; + Extension v2: stop_reason/confidence | Один активный поток на пользователя: `POST /start` возобновляет активную неистёкшую сессию того же экзамена (без списания квоты); `abandoned` — при явном запросе другого экзамена/предмета; таймер 900 с. |
| `diagnostic_answers` | id, session_id FK CASCADE, task_id FK, position, answer, normalized_answer, is_correct, score, error_type, response_time_ms, created_at | Уникальность (session_id, position) / task. `ability_before/after` — в `diagnostic_question_history`. |
| `knowledge_map` | id, user_id FK CASCADE, topic_id FK, mastery NUMERIC/float, confidence, attempts_count, correct_count, updated_at, unique(user_id, topic_id) | Агрегат mastery; пересчитывается из активных попыток. |
| `task_attempts` | id UUID, user_id FK CASCADE, task_id FK, tutor_session_id FK nullable, answer, reasoning (nullable), normalized_answer, is_correct, score, error_type, mode (learning/practice/exam), source (standalone/tutor), feedback, response_time_ms, feed/reverted_at?, created_at | Активные = `reverted_at IS NULL`. Rewind помечает `reverted_at` и пересчитывает агрегаты. Индексы user_id/created_at, task_id, tutor_session_id. `reasoning` — решение/рассуждение для open-response (миграция 0003), не участвует в автопроверке. |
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

### 5.1. Расширение v2 (в работе; финальная проверка — TESTING §9)

- Миграция `0002_extension_v2` (down_revision `0001`) создаёт 30 таблиц и расширяет `users`, `tutor_sessions`, `tutor_messages`, `task_attempts`, `diagnostic_sessions`; batch-режим для совместимости SQLite/PG. **Применение на PostgreSQL и число таблиц (52) подтвердить в TESTING §9.**
- Миграция `0003_attempt_reasoning` (down_revision `0002_extension_v2`) добавляет nullable `task_attempts.reasoning`; обратимо удаляется в downgrade. Применена на ВМ (`alembic current` → `0003_attempt_reasoning (head)`), upgrade/downgrade 0003→0002→0001→head покрыт тестом `test_migration_0002_upgrade_downgrade_upgrade` (имя историческое).
- Seed: планы (3; существующие строки не перезаписываются), граф навыков (31 навык/6 доменов/28 зависимостей), правила верификации (фактически 7 на 2026-12-23), задания (31, включая `oge-quadratic-roots`), администратор из env. Точные счётчики — по логу seed.
- `users.role`: CHECK в миграции допускает `('student','parent','admin')`, и тест `test_user_role_check_allows_parent_and_admin` это **явно фиксирует**, тогда как `EXTENSION_SPEC` §1 и публичная регистрация/`roles.py` разрешают только `student|parent`. **Расхождение контракта и БД:** API-путь `role='admin'` закрыт (регистрация → 403/422), admin-доступ идёт через `admin_users`; но строка `users.role='admin'` технически возможна. Требует решения lead/архитектора: ужесточить CHECK до `student|parent` (поправив тест) **или** явно разрешить `admin` в контракте/ADR как legacy-значение без API-доступа. Не оставлять недокументированным (см. SECURITY §12.1 #14).

## 6. Расширение 1.1 (v2): новые сущности

Источник — [`EXTENSION_SPEC.md`](EXTENSION_SPEC.md) §2; модели — `app/models/extension.py` + правки базовых моделей. Все новые таблицы с `created_at/updated_at` (UTC), если не указано иное; FK — UUID (кроме `skill_nodes`/`topics` int); индексы по user/status/created_at/FK; пользовательские данные — CASCADE/SET NULL, контент — RESTRICT/SET NULL по смыслу.

### 6.1. Семья и приватность

| Таблица | Ключевые поля | Связи/индексы |
|---|---|---|
| `family_groups` | id, owner_user_id FK users CASCADE, name(60) | индекс owner |
| `family_members` | id, family_group_id FK CASCADE, user_id FK CASCADE, member_role (`parent|child`), joined_at, unique(group,user) | индексы group/user |
| `parent_student_links` | id, parent_user_id, student_user_id, family_group_id SET NULL, status (`pending_student|active|rejected|revoked`), requested_at, accepted_at, rejected_at, revoked_at, revoked_by_user_id, parent_consent_accepted_at/version, student_consent_accepted_at/version, share_history, created_at/updated_at | partial unique `(parent,student) WHERE status IN ('pending_student','active')`; CHECK parent ≠ student |
| `parental_permissions` | id, link_id FK CASCADE unique, view_progress, view_diagnostics, view_plan, view_tutor_history, view_statistics, receive_notifications, updated_at, updated_by_user_id | 1:1 к связи |
| `family_link_events` | id, link_id FK CASCADE, actor_user_id, event (`requested|accepted|rejected|revoked|permissions_changed`), details JSONB, created_at | аудит согласий/доступа |
| `notifications` | id, user_id FK CASCADE, type (40), title(160), body, data JSONB, read_at, created_at | индекс `(user_id, read_at, created_at)` |

Доступ и согласия — приложение: parent видит только active-связь + разрешение; 404/403; `share_history` — приоритет ученика; отзыв немедленный. События `family_link_events` — журнал.

### 6.2. Обратная связь, поддержка, качество

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `feedback` | id, user_id FK CASCADE, category (`suggestion|bug|content|other`), message, rating 1..5 nullable, attachment_id SET NULL, status (`new|reviewed|archived`), admin_note, timestamps | CHECK rating; индексы status, user+created |
| `support_attachments` | id, user_id FK CASCADE, filename(255), content_type(64), size_bytes, storage_key(500 unique), created_at | файл вне webroot (`UPLOAD_DIR`); доступ владелец/админ |
| `support_tickets` | id, user_id FK CASCADE, ticket_number(24 unique, `ET-YYYY-NNNNNN`), category, subject(160), status (`new|in_progress|waiting_user|resolved|closed`), priority, task_id SET NULL, tutor_session_id SET NULL, ai_error_report_id, created_at/updated_at, last_message_at, closed_at | индексы status/category/task/user; номер человекочитаемый |
| `support_messages` | id, ticket_id FK CASCADE, author_role (`user|admin`), author_user_id SET NULL, author_admin_id SET NULL, body, is_internal_note, attachment_ids JSONB, created_at | индекс `(ticket_id, created_at)`; internal notes не видны пользователю |
| `app_reviews` | id, user_id FK CASCADE, rating 1..5, text, status (`published|hidden`), moderation_note, timestamps | индекс `(status, created_at)` |
| `ai_error_reports` | id, user_id FK CASCADE, ticket_id SET NULL, tutor_session_id SET NULL, tutor_message_id SET NULL, task_id SET NULL, description, message_text, sources JSONB, model, prompt_version, provider, message_created_at, context_version, status (`new|reviewed|resolved|dismissed`), admin_note, timestamps | минимальный контекст; без полного диалога/ПДн |
| `ai_quality_events` | id, event_type (`answer_leak_guard|evaluator_conflict|verification_conflict|invalid_ai_response|hallucinated_source|manual_review|other`), severity (`low|medium|high`), user_id/session/message/task SET NULL, provider, model, prompt_version, details JSONB, status (`open|reviewed|resolved`), resolved_at, created_at | индексы status+created, task |

Удаление пользователя: FK CASCADE удаляет строки; **файлы вложений на диске** требуют отдельной очистки (открытый пункт 1.1 → 1.2, см. FAMILY_PRIVACY §8). `support_tickets.ai_error_report_id` — без жёсткого FK или SET NULL (по контракту); порядок создания/удаления проверить.

### 6.3. Биллинг

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `subscription_plans` | id, code unique (`free|pro|family`), name, description, sort_order, is_active, currency, price_monthly_cents, price_yearly_cents (nullable), trial_days, features JSONB, limits JSONB, region_prices JSONB, google_play_product_monthly/yearly, is_placeholder_pricing, timestamps | цены `null`/placeholder; правки из админки, seed не перезаписывает существующие |
| `subscriptions` | id, user_id FK CASCADE, plan_id RESTRICT, status (`trialing|active|past_due|canceled|expired`), billing_period, provider (`mock|google_play|manual`), provider_subscription_id, period_start/end, trial_end, cancel_at_period_end, canceled_at, ended_at, auto_renew, last_payment_status, timestamps | индексы `(user_id,status)`, `(provider,provider_subscription_id)` |
| `payments` | id, user_id FK CASCADE, subscription_id SET NULL, provider, provider_payment_id, amount_cents, currency, status (`pending|succeeded|failed|refunded`), period_start/end, failure_reason, receipt JSONB, timestamps | unique `(provider,provider_payment_id)` where not null; `receipt` без карт |
| `user_entitlements` | id, user_id FK CASCADE, plan_code, source (`free|subscription|admin_grant`), subscription_id SET NULL, valid_from/until, features_override, limits_override, is_active, timestamps | история/производная; истина — подписка+план |
| `usage_counters` | id, user_id FK CASCADE, metric (`ai_messages|diagnostics|catalog_attempts`), period (`day|month`), period_start DATE, used, updated_at | unique `(user_id,metric,period,period_start)`; атомарный инкремент |
| `billing_events` | id, user_id, subscription_id, provider, event_type(48), provider_event_id, payload JSONB, created_at | unique `(provider,provider_event_id)` для идемпотентности (webhook), аудит |

### 6.4. Граф навыков и диагностика

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `skill_nodes` | id serial, code unique(80), subject_code, exam_type (`oge|ege|null`), parent_id SET NULL, topic_id SET NULL, title, description, difficulty 1..5, kind (`domain|skill`), mastery_criteria JSONB, order_index, is_active, timestamps | 6 доменов + 31 навык; иерархия/тема |
| `skill_dependencies` | id, skill_id FK CASCADE, prerequisite_id FK CASCADE, strength (`required|recommended`), unique(skill,prereq), CHECK ≠ | 28 зависимостей; валидировать циклы |
| `task_skill_links` | id, task_id FK CASCADE, skill_id FK CASCADE, weight, is_primary, unique(task,skill) | 31 slug заданий |
| `question_calibrations` | task_id PK FK CASCADE, difficulty_b, discrimination_a, guessing_c, attempts_count, correct_count, avg_time_ms, calibration_version (`elo-v1`), updated_at | онлайн-калибровка; a/c — стартовые |
| `skill_mastery` | id, user_id FK CASCADE, skill_id FK CASCADE, mastery 0..1, confidence 0..1, attempts, correct, last_assessed_at, updated_at, unique(user,skill) | текущее состояние; 0..1 CHECK |
| `skill_mastery_history` | id, user_id, skill_id, mastery, confidence, source (`diagnostic|attempt|manual`), created_at | индекс `(user_id, skill_id, created_at)` |
| `diagnostic_question_history` | id, session_id FK CASCADE, task_id FK CASCADE, skill_id SET NULL, order_index, selection_strategy(48), selection_reason, predicted_correct_prob, info_gain, ability_before/after, served_at, answered_at, response_time_ms, is_correct, evidence_weight, unique(session,task) | объяснимость/воспроизводимость |

### 6.5. Verification Engine

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `verification_rules` | id, code unique(80), task_id FK CASCADE nullable, subject_code, rule_type (`sympy_expression|equation_roots|symbolic_equivalence|numeric_tolerance|criteria_check|domain_check`), expression, variable, expected JSONB, config JSONB, description, source (`authored|official|admin`), is_active, timestamps | индексы task_id/is_active; сидер + админка |
| `verification_results` | id, user_id FK CASCADE, task_id FK CASCADE nullable, attempt_id FK SET NULL, tutor_session_id SET NULL, tutor_message_id SET NULL, answer_text, is_correct, confidence 0..1, verification_method, verification_level 1..5 nullable, reference_answer, explanation, sources JSONB, warnings JSONB, dimensions JSONB, requires_manual_review, status (`confirmed|needs_review|overridden`), reviewed_by_admin_id SET NULL, reviewed_at, review_note, timestamps | индексы `(task_id,created_at)`, `(user_id,created_at)`, status; ручная проверка |

### 6.6. Администрирование и аудит

| Таблица | Ключевые поля | Примечания |
|---|---|---|
| `admin_users` | id, email unique(254), password_hash, display_name(60), role (`superadmin|support|analyst|content_manager`), is_active, last_login_at, timestamps | отдельно от `users`; Argon2id; seed из env |
| `admin_audit_logs` | id, admin_id FK SET NULL, admin_email, action(80), entity_type(64), entity_id(64 nullable), details JSONB, ip_address(64), created_at | индексы `(admin_id,created_at)`, `(entity_type,entity_id)`; только чтение через API |

### 6.7. Расширения существующих таблиц

| Таблица | Новые поля | Назначение |
|---|---|---|
| `users` | CHECK role (см. §5.1) | `student|parent|admin` в БД; API — только student/parent |
| `tutor_sessions` | `duration_ms` (default 0), `last_activity_at`, `verification_status` | длительность, активность, сводка верификации |
| `tutor_messages` | `provider`, `model`, `prompt_version`, `prompt_tokens`, `completion_tokens`, `cost_usd`, `response_time_ms`, `verification` JSONB | атрибуция/стоимость/верификация |
| `task_attempts` | `verification_method`, `verification_confidence`, `duration_ms`, `reasoning` | метод/уверенность проверки; решение open-response (0003) |
| `diagnostic_sessions` | `stop_reason`, `confidence` | early stop, уверенность |

### 6.8. Индексы, ограничения, каскады (v2)

- Уникальные: `users.email` (базово), `family_members(group,user)`, partial unique `parent_student_links(parent,student)` для активных/ожидающих, `parental_permissions.link_id`, `support_attachments.storage_key`, `support_tickets.ticket_number`, `subscription_plans.code`, `payments(provider,provider_payment_id)` (where not null), `usage_counters(user,metric,period,period_start)`, `billing_events(provider,provider_event_id)`, `skill_nodes.code`, `skill_dependencies(skill,prereq)`, `task_skill_links(task,skill)`, `skill_mastery(user,skill)`, `diagnostic_question_history(session,task)`, `verification_rules.code`, `admin_users.email`.
- Индексы под выборки: `notifications(user_id,read_at,created_at)`, `feedback(status)`, `feedback(user_id,created_at)`, `support_tickets(status|category|task_id|user_id,last_message_at)`, `support_messages(ticket_id,created_at)`, `app_reviews(status,created_at)`, `ai_quality_events(status,created_at)`, `subscriptions(user_id,status)`, `subscriptions(provider,provider_subscription_id)`, `payments(user_id,created_at)`, `payments(status)`, `user_entitlements(user_id,is_active)`, `skill_mastery_history(user_id,skill_id,created_at)`, `verification_results(task_id,created_at)`, `verification_results(user_id,created_at)`, `verification_results(status)`, `admin_audit_logs(admin_id,created_at)`, `admin_audit_logs(entity_type,entity_id)`.
- CHECK: rating 1..5, mastery/confidence 0..1, verification_level 1..5, parent ≠ student, skill ≠ prerequisite, stop_reason, role; `verification_confidence` 0..1; `duration_ms` ≥0; токены/стоимость ≥0.
- Каскады: `users` → связи/разрешения/события, уведомления, фидбек/тикеты/сообщения/отзывы/AI-жалобы, подписки/платежи/entitlements/usage, mastery/history, verification_results, вложения — CASCADE; `tasks` → task_skill_links CASCADE, verification_rules CASCADE, verification_results CASCADE (nullable task_id); `support_tickets` → messages CASCADE, `ai_error_reports.ticket_id` SET NULL; `tutor_sessions/messages` → AI report/quality event SET NULL; `family_groups` → parent link SET NULL; `admin_users` → audit SET NULL; `subscription_plans` → subscriptions RESTRICT; `subscriptions` → payments SET NULL, entitlements SET NULL. **Проверить фактическую реализацию FK в миграции** (часть полей — SET NULL/без FK по контракту).
- Retention: учебные данные — по `history_days`; логи/тикеты/вложения/аудит — целевые сроки в FAMILY_PRIVACY §8 (1.2); удаление из бэкапов — 1.2.

### 6.9. ER v2 (фрагмент)

```mermaid
erDiagram
    USERS ||--o{ PARENT_STUDENT_LINKS : "parent"
    USERS ||--o{ PARENT_STUDENT_LINKS : "student"
    PARENT_STUDENT_LINKS ||--|| PARENTAL_PERMISSIONS : has
    PARENT_STUDENT_LINKS ||--o{ FAMILY_LINK_EVENTS : audit
    USERS ||--o{ NOTIFICATIONS : receives
    USERS ||--o{ SUPPORT_TICKETS : opens
    SUPPORT_TICKETS ||--o{ SUPPORT_MESSAGES : contains
    USERS ||--o{ SUPPORT_ATTACHMENTS : uploads
    USERS ||--o{ AI_ERROR_REPORTS : reports
    USERS ||--o{ APP_REVIEWS : writes
    USERS ||--o{ FEEDBACK : sends
    USERS ||--o{ SUBSCRIPTIONS : owns
    SUBSCRIPTION_PLANS ||--o{ SUBSCRIPTIONS : defines
    SUBSCRIPTIONS ||--o{ PAYMENTS : paid_by
    USERS ||--o{ USER_ENTITLEMENTS : history
    USERS ||--o{ USAGE_COUNTERS : usage
    USERS ||--o{ SKILL_MASTERY : has
    SKILL_NODES ||--o{ SKILL_MASTERY : measured_by
    SKILL_NODES ||--o{ SKILL_DEPENDENCIES : requires
    TASKS ||--o{ TASK_SKILL_LINKS : covers
    SKILL_NODES ||--o{ TASK_SKILL_LINKS : linked
    TASKS ||--|| QUESTION_CALIBRATIONS : calibrated
    TASKS ||--o{ VERIFICATION_RULES : checked_by
    USERS ||--o{ VERIFICATION_RESULTS : results
    TASKS ||--o{ VERIFICATION_RESULTS : verifies
    ADMIN_USERS ||--o{ ADMIN_AUDIT_LOGS : acts
```

### 6.10. Проверка v2

- `alembic upgrade head` → 52 таблицы (53 с `alembic_version`), head `0003_attempt_reasoning`; повторный seed идемпотентен; FK/CHECK/индексы — по миграциям `0002`/`0003`.
- Тесты: `test_extension_schema.py`, `test_family_history.py`, `test_feedback_admin.py` и др. — счётчики/покрытие в [`TESTING.md`](TESTING.md) §9 (не выдумывать).
- Открытые вопросы: CHECK `users.role` (см. §5.1), удаление файлов вложений, retention, `support_tickets.ai_error_report_id` FK, каскад DELETE для новых таблиц (добавить подсчёт строк), фактическое число таблиц.
