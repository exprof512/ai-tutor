# Карта обработки персональных данных (PRIVACY_DATA_MAP) — ЧЕРНОВИК

> **ЧЕРНОВИК ДЛЯ ЮРИДИЧЕСКОЙ ПРОВЕРКИ; не является юридическим заключением.**
>
> Версия: `draft-0.1` от 2026-12-24. Техническая карта фактических потоков данных в **Release 1.0** сервиса **«ЭкзамТьютор — подготовка к ОГЭ и ЕГЭ»**. Документ дополняет [`PRIVACY_POLICY_DRAFT.md`](PRIVACY_POLICY_DRAFT.md) и [`ACCOUNT_DELETION.md`](ACCOUNT_DELETION.md); при расхождении с кодом приоритет имеет код, а карту нужно обновить.
>
> **Технические идентификаторы:** package `ru.examtutor.app`, backend-имя `exam-tutor`, slug-и и имена таблиц сохранены; это **не** публичный бренд. Пользовательское имя — «ЭкзамТьютор», полное — «ЭкзамТьютор — подготовка к ОГЭ и ЕГЭ».
>
> **Дата среза:** 2026-12-24, рабочая копия. В Release 1.0 параллельно выполнялись P0-3/P0-4 (free-mode и удаление billing UI) — перед публикацией перепроверить итоговое состояние release-ветки и production-env.

## 0. Что нужно проверить/закрыть

| ID | Вопрос | Почему важно | Статус |
|---|---|---|---|
| M-01 | Оператор, хостинг, ЦОД, домен, email | Без них карта и Политика неполны; неизвестно, куда физически попадают данные | Не решено |
| M-02 | DeepSeek: DPA, страна обработки, хранение/обучение, субподрядчики | Трансграничная передача; ст. 12 152-ФЗ; риск | Не решено |
| M-03 | Уведомление РКН (обработка, трансграничная передача, инциденты) | Обязанности оператора; в репозитории подтверждения нет | Не решено |
| M-04 | Локализация БД в РФ | Требование ч. 5 ст. 18 152-ФЗ; staging IP требует подтверждения | Не решено |
| M-05 | Retention, бэкапы, удаление из бэкапов/логов/файлов | Сейчас данных «до удаления аккаунта»; файлы/логи/аудит остаются | Не решено |
| M-06 | Согласия и возраст | Нет сбора согласий при регистрации, нет age gate; в БД только семейные версии `v1` | Не решено |
| M-07 | Проверка, что email/имя/контакты не уходят в DeepSeek, на релизной сборке | По коду не уходят, но нужен тест/аудит промптов | Требует подтверждения |
| M-08 | Проверка, что платёжные таблицы пусты в 1.0 (кроме допустимых тестовых данных стенда) | В схеме dormant-таблицы; staging мог содержать mock-данные | Требует проверки |
| M-09 | Проверка, что admin RBAC/аудит соответствует коду (SECURITY.md устарел) | В коде RBAC есть; в SECURITY.md местами написано, что нет; нельзя ссылаться на устаревшее | Требует синхронизации |
| M-10 | 2FA админки, ограничение `/admin`, аудит чтения | Админы видят email/имена/переписку; доступ к `/admin` на staging публичный по HTTP | Не решено |
| M-11 | Экспорт DSAR/удаление без доступа | Не реализовано; см. `ACCOUNT_DELETION.md` | Не решено |
| M-12 | Удаление отдельных диалогов тьютора/тикетов | На 2026-12-24 нет; P0-8 в плане | В работе |

## 1. Как читать карту

- **Реализовано** — есть в коде на дату среза; **Частично** — реализовано с оговоркой/пробелом; **Dormant** — код/таблицы есть, но в 1.0 не используются; **План/TODO** — не реализовано.
- «Доступ» перечисляет роли, которые могут получить данные через API/админку; **доступ на уровне БД/инфраструктуры** (владелец, DBA, хостинг) есть у всех данных и отдельно не повторяется. Администраторы с ролью `superadmin` имеют полный доступ; `support` — обращения/отзывы/фидбек/AI-жалобы/quality events; `analyst` — аналитика/выгрузки/аудит; `content_manager` — материалы и ручная верификация. Факты чтения (GET) не аудируются; вход и мутации — аудируются.
- «Передача» — только внешним получателям/другим субъектам; внутри Оператора доступ по ролям.
- **Родитель** — только при `active`-связи и разрешении; **ученик** — владелец своих данных. Подробная матрица — раздел 5.
- **DeepSeek** — внешний AI-провайдер; получает текст промпта (см. раздел 4), но не имеет доступа к БД.

## 2. Схема потоков (as implemented, 2026-12-24)

```mermaid
flowchart LR
  A["Android-приложение<br/>DataStore+Keystore, настройки"] -->|"HTTPS (production); HTTP — staging"| B["FastAPI backend<br/>JWT, rate limit, ownership"]
  B --> C[("PostgreSQL<br/>основные данные")]
  B --> D[("Redis<br/>rate limit, короткий TTL")]
  B --> E[("Qdrant<br/>только RAG-контент")]
  B --> F["UPLOAD_DIR<br/>вложения поддержки"]
  B -->|"учебный контекст, сообщения, ответы;<br/>без email/имени/user_id"| G["DeepSeek API<br/>внешний AI"]
  B -->|"stdout Docker"| H["Логи<br/>IP, user_id, путь, статус"]
  B -->|"CSV/админка"| I["Администраторы<br/>support/analyst/content/superadmin"]
  B -->|"API + разрешения"| J["Родитель<br/>active-связь"]
  K["Владелец / DBA / хостинг"] -.-> C
  K -.-> D
  K -.-> E
  K -.-> F
  K -.-> H
  L["Бэкапы<br/>ПЛАН; сейчас не настроены"] -.-> C
```

## 3. Основные таблицы данных

### 3.1. Аккаунт, обучение, ИИ, семья

| ID | Категория и примеры | Источник / как собирается | Где хранится (модель / таблица / поля) | Кто может получить доступ | Передача | Срок / удаление | Защита / статус |
|---|---|---|---|---|---|---|---|
| U-01 | **Учётные данные:** email, отображаемое имя, роль (`student`/`parent`), хеш пароля Argon2id, `is_active`, даты | `POST /auth/register`, `PATCH /users/me`; форма входа | `users`: `email` (unique), `display_name`, `password_hash`, `role`, `is_active`, `created_at/updated_at`; Android: роль в prefs, email/имя в памяти | Субъект; `support` — через тикеты/отзывы/фидбек/AI-жалобы; `analyst` — через users/tickets CSV; родитель/ученик — email/имя в карточке связи; DBA/хостинг | DeepSeek — **нет**; родителю — email/имя (по связи); админам — да; третьим лицам — нет | До удаления аккаунта (hard delete); остатки — аудит/логи; email освобождается | Argon2id; JWT; TLS только production; на staging HTTP; email не подтверждается; **согласие/возраст не хранятся**; реализовано |
| U-02 | **Токены и сессии:** access/refresh JWT, `jti`, SHA-256-хеш refresh, срок, отзыв, замена; admin JWT | `/auth/login`, `/auth/refresh`; admin login | `refresh_tokens`: `user_id`, `jti`, `token_hash`, `expires_at`, `revoked_at`, `replaced_by_jti`; Android `TokenStore` (AES-256-GCM, Keystore) + DataStore; admin SPA `sessionStorage` | Субъект/устройство; backend; DBA; админы НЕ видят пользовательские токены; admin-токен — только браузер админа | DeepSeek — нет; третьим лицам — нет | Access — 60 мин (default), refresh — 30 дней; отозванные записи refresh остаются до удаления аккаунта; при удалении — CASCADE; на устройстве — logout/delete | Хеш refresh; ротация; Keystore; `allowBackup=false`; redaction; admin JWT 8 ч; 2FA нет; реализовано |
| U-03 | **Профиль подготовки:** ОГЭ/ЕГЭ, предмет, целевой балл, дата экзамена, минуты/день, флаги онбординга/диагностики | Онбординг, `PUT /users/me/profile` | `user_profiles`: `user_id` (PK/FK), `exam_type`, `subject_code`, `target_score`, `exam_date`, `daily_minutes`, `onboarding_completed`, `diagnostic_completed` | Субъект; родитель — `view_progress` (overview); DBA | DeepSeek — да: профиль-строка тьютора, контекст плана, тип/предмет диагностики; родителю — по разрешению; админам — через связанные данные/выгрузки | CASCADE при удалении; до удаления | Ownership; `role=student` для профиля; TLS prod; реализовано |
| U-04 | **Диагностика:** сессии, ответы/баллы/типы ошибок/время, `ability_estimate`, готовность, сильные/слабые темы, рекомендации, история подбора, mastery | Прохождение диагностики (`/diagnostics/*`) | `diagnostic_sessions` (`result` JSON, `asked_task_ids`, `readiness_percent`, `confidence`, `stop_reason`); `diagnostic_answers` (`answer`, `normalized_answer`, `score`, `error_type`, `response_time_ms`); `diagnostic_question_history`; `skill_mastery(_history)`; `knowledge_map` | Субъект; родитель — `view_diagnostics`/`view_progress`; DBA; админы — не через отдельный пользовательский API | DeepSeek — **агрегаты**: темы, mastery, пробелы, counts, readiness (резюме); **сырые ответы в резюме не уходят**; родителю — по разрешению; админам — нет | CASCADE (сессии/ответы/история/mastery) при удалении; `history_days` — видимость, не удаление | Ownership 404; RBAC; защищённые поля; реализовано |
| U-05 | **Попытки и учебная активность:** ответ, рассуждение, нормализованный ответ, оценка, ошибка, время, feedback, верификация; карта знаний; дневной прогресс; ошибки; mastery | `POST /tasks/{id}/attempts`, тьютор, диагностика | `task_attempts` (`answer`, `reasoning`, `normalized_answer`, `score`, `error_type`, `mode`, `response_time_ms`, `source`, `feedback`, `reverted_at`, `verification_*`); `knowledge_map`; `learning_progress`; `user_mistakes`; `skill_mastery(_history)` | Субъект; родитель — `view_progress`/`view_statistics`/`view_tutor_history`; DBA; админы — через тикеты/верификацию; не публично | DeepSeek — да: ответ ученика в Evaluator (для неверных) и в Tutor; условие/эталон/решение; опциональный верификатор; родителю — по разрешению; админам — через верификацию/жалобы | CASCADE; `reverted_at` — rewind помечает, не удаляет; до удаления аккаунта | Ownership; guard'ы; TLS prod; `reasoning` может содержать ПДн; реализовано |
| U-06 | **Учебный план:** цель, дата, нагрузка, rationale, темы/шаги, статусы, архивы | `POST /study-plan/generate`, обновления | `study_plans` (`exam_type`, `subject_code`, `target_score`, `exam_date`, `daily_minutes`, `status`, `version`, `rationale`, `items_signature`); `study_plan_items` (`title`, `description`, `priority`, `status`, `mastery_at_plan`, `completed_at`) | Субъект; родитель — `view_plan`; DBA | DeepSeek — да: обоснование (пункты плана, слабые темы, профиль); родителю — по разрешению; админам — нет | CASCADE; архивы остаются до удаления аккаунта | Ownership; RBAC; реализовано |
| U-07 | **ИИ-тьютор:** сессии, сообщения, подсказки, объяснения, разбор, источники, оценка, снимки состояния, provider/model/prompt, токены, стоимость, верификация | `POST /tutor/sessions`, сообщения тьютору | `tutor_sessions` (`task_id`, `mode`, `status`, `attempts`, `hints_used`, `help_level`, `progress`, `snapshot`, `duration_ms`, `verification_status`); `tutor_messages` (`role`, `kind`, `content`, `hint`, `explanation`, `next_question`, `sources`, `evaluation`, `snapshot`, `provider`, `model`, `prompt_version`, `prompt_tokens`, `completion_tokens`, `cost_usd`, `response_time_ms`, `verification`) | Субъект; родитель — `view_tutor_history` **и** `share_history`; админы — снимок сообщения через AI-жалобу/тикет; DBA; DeepSeek — получает контекст | DeepSeek — да: условие/эталон/решение (в предусмотренных сценариях), ответ ученика, последние ≤16 сообщений (каждое ~700 симв.), профиль, слабые темы, RAG; **email/имя/user_id — нет**; родителю — по разрешению; админам — через жалобу/тикет; **не** используется для обучения модели нами | CASCADE (сессии/сообщения) при удалении; до удаления аккаунта; `history_days` — видимость | Ownership; answer-leak guard; проверка источников; redaction; без шифрования БД; реализовано |
| U-08 | **AI-телеметрия:** роль, провайдер, модель, токены, стоимость, latency, статус, код ошибки, request_id, user_id, session_id | Каждый вызов AI (`AIService`) | `ai_usage_logs`: `user_id`, `tutor_session_id`, `request_id`, `role`, `provider`, `model`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `estimated_cost_usd`, `latency_ms`, `status`, `error_code`, `created_at` | Админ-аналитик (агрегаты/выгрузка), backend, DBA; субъекту отдельно не отдаётся | DeepSeek — нет (получает запрос, не лог); админам — да (аналитика); родителю — нет | CASCADE по user_id; строки с `user_id=NULL` (если появятся) остаются; до удаления; целевой retention 12 мес. — не реализован | Нет содержимого промптов/ответов; реализовано |
| U-09 | **Верификация:** ответ ученика, эталон, объяснение, источники, предупреждения, метод/уверенность/уровень, статус, ручное ревью, заметка эксперта | Проверка ответов (`VerificationEngine`), ручное ревью в админке | `verification_results`: `user_id` CASCADE, `task_id`, `attempt_id`/`tutor_session_id`/`tutor_message_id` SET NULL, `answer_text`, `is_correct`, `confidence`, `verification_method`, `reference_answer`, `explanation`, `sources`, `warnings`, `dimensions`, `requires_manual_review`, `status`, `reviewed_by_admin_id`, `review_note`; `verification_rules` (глобальные) | Субъект (история/детали); родитель — с историей/разрешениями; `content_manager`/superadmin — ревью; DBA | DeepSeek — да: ответ/условие/эталон при включённом `VERIFIER_*`; в Evaluator — ответ; родителю — по разрешению; админам — ревью | CASCADE по user_id; при удалении; до удаления | Ownership; ручной ревью; guard'ы; реализовано |
| U-10 | **Семья:** email/имя участников, связи, статусы, даты, согласия (`v1`), разрешения, `share_history`, события, группы/участники | `POST /family/link-requests`, `respond`, `PATCH permissions`, `DELETE link` | `parent_student_links` (`parent_user_id`, `student_user_id`, `status`, `share_history`, `parent_consent_*`, `student_consent_*`, `revoked_*`); `parental_permissions` (6 флагов); `family_link_events` (`event`, `details`); `family_groups`; `family_members` | Участники связи; родитель — данные ребёнка по разрешениям; ученик — видит связь/разрешения/события; админы — отдельного family-интерфейса нет; DBA | DeepSeek — нет; родителю — через API по разрешениям; админам — no UI; третьим лицам — нет | CASCADE при удалении любой стороны; `revoked` — доступ сразу, события остаются до удаления; согласия `v1`; у второй стороны могут остаться свои уведомления (см. `ACCOUNT_DELETION.md`) | Ownership 404/403; active + permission; student-only permissions; revoke; **согласия без текста/чекбокса**; реализовано частично |
| U-11 | **Уведомления:** тип, заголовок, текст, `data` (link_id, child_id, session_id, ticket_number и т.п.), время прочтения | События диагностики, тьютора, поддержки, семьи | `notifications`: `user_id`, `type`, `title`, `body`, `data`, `read_at`, `created_at` | Субъект; родитель — уведомления о ребёнке при `receive_notifications`; DBA | DeepSeek — нет; родителю — по разрешению; третьим лицам — нет | CASCADE по user_id; у второй стороны семьи остаются её уведомления (с именем удалённого) | Ownership; in-app only; email/push нет; реализовано |

### 3.2. Поддержка, отзывы, админка, логи, инфраструктура

| ID | Категория и примеры | Источник / как собирается | Где хранится (модель / таблица / поля) | Кто может получить доступ | Передача | Срок / удаление | Защита / статус |
|---|---|---|---|---|---|---|---|
| S-01 | **Обращения поддержки:** номер, категория, тема, статус, приоритет, ссылки на задание/сессию, сообщения, внутренние заметки, ответы админов | `POST /support/tickets`, сообщения, админ-ответы | `support_tickets` (`ticket_number`, `category`, `subject`, `status`, `priority`, `task_id`, `tutor_session_id`, `ai_error_report_id`, `closed_at`); `support_messages` (`author_role`, `author_user_id`, `author_admin_id`, `body`, `is_internal_note`, `attachment_ids`) | Владелец; `support`/`superadmin` (включая internal notes); `analyst` — CSV; DBA. **Родитель — нет** | DeepSeek — **нет**; админам — да; родителю — нет; третьим лицам — нет | CASCADE (тикет/сообщения) при удалении; до этого — до удаления аккаунта; retention 12 мес. — не реализован | Ownership 404; internal notes скрыты от пользователя; attachments вне webroot; антивируса/EXIF нет; реализовано |
| S-02 | **Вложения поддержки:** файл + метаданные (имя, тип, размер, `storage_key`) | `POST /support/attachments`; до 3/сообщение, ≤5 МБ, PNG/JPEG/WebP/PDF (magic bytes) | `support_attachments` (`user_id`, `filename`, `content_type`, `size_bytes`, `storage_key`); файл — `UPLOAD_DIR` (Docker volume `uploads`) | Владелец; `support`/`superadmin`; DBA/хостинг. Родитель — нет | DeepSeek — нет; админам — да; родителю — нет | **Строки — CASCADE; файлы на диске — НЕ удаляются** (открытый дефект); retention 6–12 мес. — не реализован | Вне webroot; случайный ключ; 403/404; нет антивируса/EXIF/шифрования; **частично** |
| S-03 | **Обратная связь и отзывы:** категория, текст, оценка 1–5, статус, `admin_note`/`moderation_note`, имя автора отзыва | `POST /feedback`, `POST /reviews` | `feedback` (`category`, `message`, `rating`, `attachment_id`, `status`, `admin_note`); `app_reviews` (`rating`, `text`, `status`, `moderation_note`) | Владелец (свои); `support`/`superadmin` — админка/CSV; `analyst` — только tickets/users в analytics export (не отзывы/фидбек); DBA; отзыв может отображаться под именем (по UI) | DeepSeek — нет; админам — да; другим пользователям — отзыв (если публичный показ реализован; **отдельного публичного API в коде не найдено**); родителю — нет | `DELETE /reviews/{id}` — удаление своего отзыва; аккаунт — CASCADE; фидбек — CASCADE; до удаления; retention — не реализован | ownership; модерация; в UI предупреждение о ПДн; согласие E отсутствует; реализовано частично |
| S-04 | **Жалобы на AI:** описание, текст ответа тьютора, источники, модель/провайдер/версия, время, ссылки, статус, `admin_note` | `POST /ai-reports` (создаёт тикет + quality event) | `ai_error_reports` (`user_id`, `ticket_id`, `tutor_session_id`, `tutor_message_id`, `task_id`, `description`, `message_text`, `sources`, `model`, `prompt_version`, `provider`, `message_created_at`, `context_version`, `status`, `admin_note`) | Владелец; `support`/`superadmin`; `analyst` — только сводные счётчики/агрегаты (не текст жалоб); DBA; родителю — нет | DeepSeek — нет (это снимок; в промпты не подмешивается); админам — да; родителю — нет | CASCADE по user_id; `ai_quality_events` остаётся; до удаления | Ownership 404; минимальный контекст (не полный диалог, не email); реализовано |
| S-05 | **События качества AI:** тип, severity, статус, provider/model/prompt, `details` (может содержать фрагменты ответа/описания), ссылки на сессию/сообщение/задачу | Автоматически (guard/конфликты/ревью) + AI-жалоба | `ai_quality_events`: `user_id`, `tutor_session_id`, `tutor_message_id`, `task_id` — **SET NULL**; `details`, `status`, `resolved_at` | `support`/`superadmin` — админка/CSV; `analyst` — только сводные счётчики в аналитике; DBA | DeepSeek — нет; админам — да; родителю — нет | **Не удаляется при удалении аккаунта** (`user_id` → NULL); `details` может сохранять текст; срок не установлен | Минимизировать `details`; retention — TODO; **частично** |
| S-06 | **Администраторы и аудит:** email/имя/роль/хеш пароля/последний вход; действия, сущность, `details`, IP | `admin_users`; вход и mutate-действия | `admin_users`; `admin_audit_logs` (`admin_id`, `admin_email`, `action`, `entity_type`, `entity_id`, `details`, `ip_address`, `created_at`) | `superadmin`; `analyst` — аудит; DBA; сами администраторы — свои данные | DeepSeek — нет; третьим лицам — нет | **Не удаляется при удалении пользователя**; срок 12–24 мес. — не реализован; audit чтения не ведётся | Пароли Argon2id; 2FA нет; admin JWT 8 ч; RBAC; реализовано частично |
| S-07 | **Серверные логи:** `request_id`, method, path, status, duration, `client_ip`, `user_id`, время; события (регистрация, вход, удаление, семья, ошибки, AI-метаданные); traceback | Автоматически, `RequestContextMiddleware` + логгеры | stdout (Docker json-file; хостинг); **не** БД. В логах: `http_request` (IP/user_id/путь/статус/длительность), `account_deleted`, `user_registered`, `user_logged_in`, `family_link_*`, `ai ok/error` (метаданные) | Эксплуатация/хостинг/DBA; доступ по инфраструктуре | DeepSeek — нет (но сообщение ошибки провайдера может попасть в наш лог — см. раздел 9); третьим лицам — нет | **Retention не настроен**; Docker logging limits в compose не заданы; после удаления аккаунта логи остаются | Redaction JWT/паролей/ключей; email маскируется; тела/заголовки не логируются; **возможен текст ошибки провайдера до 300 симв.**; IP в логах; **частично** |
| S-08 | **Rate limiting / Redis:** ключи `ratelimit:ip:<IP>:<bucket>`, `ratelimit:user:<uuid>:<bucket>`, AI-лимит; счётчики | Каждый запрос / AI-вызов | Redis (или память процесса в dev); TTL — окно + 1 с (default 60 с); AI — 12/мин default | Эксплуатация/хостинг | DeepSeek — нет | Автоистечение (TTL); после удаления аккаунта ключи истекают; долгосрочно не хранятся | Короткий TTL; Redis не публикуется; в production обязателен; реализовано |
| S-09 | **Бэкапы (ПЛАН):** копии PostgreSQL, volume `uploads`, возможно Redis/Qdrant; логи | Пока не настроены | **Нет** в compose; целевые: БД, uploads; хранение — `[ХРАНИЛИЩЕ БЭКАПОВ]` | Эксплуатация/хостинг | DeepSeek — нет | **Не реализовано**; целевой срок 14–30 дней — ориентир; удаление из бэкапов не реализовано | Требует настройки, шифрования/доступа, restore-теста; **ПЛАН** |
| S-10 | **Биллинг (DORMANT):** тарифы, подписки, платежи, entitlements, usage counters, billing events, provider ids; **данные карт не собираются** | В 1.0 платёжный UI/маршруты отключены (`BILLING_ENABLED=false`; в dev/test возможно `true`); таблицы сохранены | `subscription_plans`, `subscriptions`, `payments`, `user_entitlements`, `usage_counters`, `billing_events`; `payments.receipt` (JSON), `provider_payment_id`, `failure_reason`; `billing_events.payload` | В 1.0 не используются; `billing_events` в БД — DBA; при включении — billing-админ/analyst | В 1.0 — нет; в будущем — платёжный провайдер (Google Play/RuStore) — только после отдельного решения и обновления документов | В 1.0 не наполняется; **dormant**; тестовые записи стенда не переносить; `billing_events` при удалении — `user_id` SET NULL (остаётся) | Не использовать в 1.0; проверить пустоту production; **DORMANT** |
| S-11 | **Данные на устройстве:** зашифрованные токены, тема, онбординг, роль, активный ID диагностики; HTTP-метаданные в debug | Android DataStore/Keystore; OkHttp debug BASIC | `examtutor_session` (encrypted tokens), `examtutor_prefs` (theme/onboarding/role/active diagnostic); память — профиль/история; локальной БД/кэша истории нет | Пользователь; приложение; при debug — logcat (метаданные) | DeepSeek — нет; третьим лицам — нет | Logout/delete: токены + настройки очищаются; `allowBackup=false`; системные логи/скриншоты — вне контроля | Keystore AES-256-GCM; нет analytics SDK; permissions INTERNET/ACCESS_NETWORK_STATE; реализовано |
| S-12 | **RAG/Qdrant:** документы/чанки ФИПИ/авторские, источники, эмбеддинги; **пользовательские запросы не сохраняются** | Импорт RAG; поиск по запросу | `rag_documents`, `rag_chunks`; Qdrant collection; эмбеддинги локально (hash/fastembed) | Аутентифицированные пользователи — через ответы/источники; DBA | DeepSeek — получает RAG-фрагменты в промпте; третьим лицам — нет | Глобальный контент; не удаляется с аккаунтом; пользовательские запросы не хранятся в Qdrant | Источник-allowlist; недоверенные данные в промпте; реализовано |
| S-13 | **CSV-выгрузки админов:** users (email, имя, роль, активность, тариф), tickets, reviews, feedback, AI reports, quality events, economics | `GET /admin/.../export`, `/admin/analytics/export` | Не хранятся приложением; скачиваются админом; файл — на устройстве админа | `support` — tickets/reviews/feedback/AI reports/quality events; `analyst` — users/tickets/payments/economics; `superadmin` — всё; DBA | Третьим лицам — нет (кроме действий админа); DeepSeek — нет | **Не контролируется приложением**; регламент/удаление у админа — TODO; аудит выгрузки — по коду не везде | Содержат email/имя/тексты; минимизировать; **частично** |
| S-14 | **Агрегаты калибровки:** сложность/дискриминация/доля угадывания, counts, время по заданию | Пересчёт из попыток/диагностики | `question_calibrations` (task_id PK; нет user_id) | backend/аналитик; DBA | нет | Не удаляется с аккаунтом; агрегированные, не идентифицируют | Не ПДн при проверке; зафиксировать; реализовано |

### 3.3. Общие/глобальные данные (не ПДн пользователей)

`subjects`, `exams`, `topics`, `tasks`, `task_answers`, `task_sources`, `rag_documents`, `rag_chunks`, `skill_nodes`, `skill_dependencies`, `task_skill_links`, `verification_rules`, `subscription_plans` — общий контент/справочники. Не удаляются при удалении аккаунта. Могут содержать источники ФИПИ/авторские материалы. Доступ — аутентифицированные пользователи (контент), редакторы/админы (изменение), DBA. Не являются персональными данными, если не содержат пользовательских вставок (не содержат по коду).

## 4. Что уходит в DeepSeek (детально)

| Сценарий | Код | Отправляемые данные | Не отправляется | Примечания |
|---|---|---|---|---|
| Приветствие тьютора | `TutorAgent.welcome` (`tutor/service.py` create_session) | условие, тема, тип/формат, эталон, критерии, проверенное примечание, профиль-строка (экзамен/предмет/цель/дата/минуты), слабые темы, RAG-блок, `mode` | email, display_name, user_id, пароль/токены, контакты родителя, поддержка, отзывы, платежи | История на welcome — «нет предыдущих сообщений» |
| Ход тьютора | `TutorAgent.respond` | то же + последние ≤16 сообщений (content ≤700 симв. каждое), текущий ответ (≤1000), оценка Evaluator, следующая подсказка/решение (в разрешённых статусах), RAG; при `solved`/`solution_shown` — решение/эталон | то же | `format_history` ограничивает и санитизирует (`<`/`>` экранируются, control chars удаляются) |
| Оценка неверного ответа | `EvaluatorAgent.evaluate` | задание, эталон, решение, ответ ученика (≤1200), детерминированный блок, формат, режим, номер попытки | email/имя/токены; верный ответ не отправляется | AI не может поднять неверный ответ (guard) |
| Резюме диагностики | `DiagnosticAgent.summarize` (`integration.generate_diagnostic_summary`) | exam_type, subject_code, correct/answered, ability, readiness, overall, confidence_label, stop_reason, strengths/weaknesses (title, mastery), gaps, critical_gaps, skills, recommended_topic_order[:5], basis | сырые ответы, email, имя, контакты, user_id | `ReportContext.summary_payload()` |
| Обоснование плана | `PlannerAgent.narrative` (`integration.generate_plan_rationale`) | exam_type, subject, target_score, exam_date, daily_minutes, items (position/title/topic/priority/mastery), weak_topics | email/имя, ответы, диалог | `_rationale_context()` |
| Объяснение темы | `ExplainerAgent.explain` | тема, условие, тип/формат, проверенное примечание, следующая подсказка, история (≤16), RAG | email/имя/токены | — |
| Независимая AI-проверка (опционально) | `_http_ai_verifier` (`verification/engine.py`) | task slug/statement/answer_format/reference_answer, student_answer, reference_is_correct, programmatic rules/evidence, instruction | email/имя/токены | Включается только `VERIFIER_PROVIDER`/`VERIFIER_MODEL`; по умолчанию пусто; может быть DeepSeek/OpenAI/совместимый; **отдельное раскрытие/согласие** |

**Инварианты минимизации (обязательны к сохранению):**
1. В промпты **не** включаются email, `display_name`, `user_id`, пароль/токены, контакты родителя, переписка с поддержкой, отзывы, платёжные данные. По коду на 2026-12-24 это так; нужен автоматический тест/аудит, чтобы изменения промптов не нарушили правило.
2. Пользовательский текст (сообщения, ответы, рассуждения, задание) может содержать ПДн; он уходит в DeepSeek и хранится в БД. Предупреждение в UI и запрет в Условиях обязательны.
3. История — только последние 16 сообщений; RAG — top-4 (default); `sanitize_untrusted` ограничивает длину и экранирует угловые скобки.
4. Провайдер-клиент не логирует промпты/ответы; AI-сервис не логирует содержимое. **Исключение:** при HTTP-ошибке DeepSeek в warning-лог может попасть `detail` с сообщением ошибки провайдера (до 300 симв.) — теоретически может содержать фрагменты запроса; проверить/минимизировать. `reasoning_content` не сохраняется.
5. DeepSeek не получает доступа к БД/файлам; RAG-эмбеддинги локальны; других внешних AI/embedding-сервисов по умолчанию нет.
6. DeepSeek может обрабатывать/хранить запросы по своим правилам; DPA/страна/сроки не подтверждены. Это **не** означает, что провайдер обучается на данных; это нужно проверить, а не предполагать.
7. При отказе от DeepSeek ИИ-функции должны быть недоступны/отключены; сейчас отдельного переключателя нет (C-02/C-04).

## 5. Доступ: матрица ролей

### 5.1. Пользовательские роли

| Данные | Ученик (владелец) | Родитель (active + разрешение) | Другой пользователь | Админ |
|---|---|---|---|---|
| Профиль/цель | ✅ | `view_progress` (overview) | ❌ | через связанные данные/выгрузки |
| Прогресс, статистика, ошибки, отчёт | ✅ | `view_progress`, `view_statistics` | ❌ | аналитика/выгрузки (агрегаты/CSV) |
| Диагностика | ✅ | `view_diagnostics` | ❌ | нет отдельного API |
| План | ✅ | `view_plan` | ❌ | нет отдельного API |
| История тьютора и детали | ✅ | `view_tutor_history` **и** `share_history` | ❌ | снимок сообщения через AI-жалобу/тикет; полный доступ — БД |
| Попытки/ответы/рассуждения | ✅ | через историю/ошибки/прогресс | ❌ | верификация (content_manager), тикеты |
| Семейные связи/события | ✅ (свои; видит родителя/разрешения) | ✅ (своя связь) | ❌ | нет family-UI |
| Поддержка/вложения | ✅ (свои) | ❌ (ребёнка); свои — ✅ | ❌ | `support`/`superadmin` |
| Отзывы/фидбек | ✅ (свои) | свои — ✅; ребёнка — ❌ | отзыв — по UI; фидбек — нет | `support`/`superadmin` (аналитик — только сводки) |
| AI-жалобы | ✅ (свои) | ❌ (ребёнка); свои — ✅ | ❌ | `support`/`superadmin` |
| Пароль/токены | ✅ (свои) | ❌ | ❌ | ❌ (админ не видит пользовательские токены) |
| Платёжные данные | — (в 1.0 нет) | — | — | dormant |
| Уведомления | ✅ (свои) | уведомления о ребёнке при `receive_notifications` | ❌ | — |
| Admin-аудит | ❌ | ❌ | ❌ | `superadmin`/`analyst` |

### 5.2. Административные роли (по коду `admin.py`)

| Роль | Доступ | Примечание |
|---|---|---|
| `superadmin` | Все разделы и мутации | Полный доступ; 2FA нет; действия аудируются (кроме чтения) |
| `support` | Обращения, отзывы, фидбек, AI-жалобы, quality events; вложения; email/имя пользователей | Видит переписку/вложения; не видит пользовательские токены; семейные связи — нет отдельного UI |
| `analyst` | Аналитика, выгрузки (users/tickets/payments и др.), подписки, аудит | CSV users содержит email/имя; выгрузки не контролируются приложением |
| `content_manager` | Материалы, правила, навыки, ручная верификация | Видит ответы учеников/эталоны в verification results; не видит переписку поддержки |
| Владелец/DBA/хостинг | Всё в БД/файлах/логах/Redis | Технический доступ; договоры/регламент обязательны |
| DeepSeek | Только текст промпта (см. раздел 4) | Не имеет доступа к БД; DPA/страна не подтверждены |

**Примечание по SECURITY.md:** в документе встречаются утверждения, что RBAC не реализован; в коде на 2026-12-24 `require_roles` и роли в `admin.py` есть. Считать актуальным код; документацию синхронизировать. Аудит чтения (GET) по коду не ведётся; 2FA, IP-allowlist и ограничение `/admin` на staging — открытые риски.

## 6. Удаление и остаточные данные

Кратко (подробно — [`ACCOUNT_DELETION.md`](ACCOUNT_DELETION.md)):

| При удалении аккаунта | Что происходит |
|---|---|
| `users`, `user_profiles`, `refresh_tokens` | Удаляются (CASCADE) |
| Диагностика, попытки, план, тьютор, прогресс, ошибки, mastery, верификация | Удаляются (CASCADE/через родителей) |
| Семья: связи, разрешения, события, группы (где owner) | Удаляются; ребёнок удаляется из `family_members`; у второй стороны остаются её уведомления |
| Поддержка: тикеты, сообщения, жалобы, фидбек, отзывы, метаданные вложений | Удаляются; **файлы вложений — остаются** |
| `ai_usage_logs` | Удаляются строки с `user_id`; NULL-строки остаются |
| `admin_audit_logs` | **Остаются** (нет FK; email админа, детали, IP) |
| `ai_quality_events` | **Остаются**; `user_id` → NULL; `details` может содержать текст |
| `billing_events` | **Остаются**; `user_id` → NULL; в 1.0 не должны наполняться |
| `question_calibrations` | **Остаются** (агрегат по заданиям, без user_id) |
| Логи, бэкапы, DeepSeek/провайдер | **Не удаляются** с аккаунтом; регламент/DPA — TODO |
| Android | Токены и prefs очищаются; системные логи/скриншоты — вне контроля |

## 7. Хранение, локализация, сроки (факт vs план)

| Аспект | Факт на 2026-12-24 | План/требование |
|---|---|---|
| Основная БД | PostgreSQL на ВМ; staging IP `185.37.228.128`; volume `pgdata` | Production — БД в РФ (ч. 5 ст. 18), подтверждение ЦОД/договора; бэкапы/доступ |
| Файлы | `UPLOAD_DIR` (Docker volume `uploads`), вне webroot; без шифрования | Удаление файлов при удалении аккаунта; retention; антивирус/EXIF; доступ |
| Qdrant | Глобальный RAG-контент; пользовательские запросы не хранятся | Не содержит ПДн |
| Redis | Rate limit, короткий TTL; production обязателен | Не публиковать; TTL; доступ |
| Логи | stdout Docker; на staging rotation/retention не настроены | Срок, ротация, доступ, минимизация IP/user_id; не логировать тела/промпты |
| Бэкапы | **Не настроены** | Настроить; срок 14–30 дней (ориентир); шифрование; restore-тест; удаление по запросу |
| Retention | **Не реализован**; данные — до удаления аккаунта | Утвердить сроки: учебные, AI usage (12 мес.), тикеты/вложения (12/6–12 мес.), аудит (12–24 мес.), quality events (12 мес.), логи (30–90 дней), бэкапы (14–30 дней) — **ориентиры, не реализованы** |
| `history_days` | Ограничивает **видимость** истории (в free-режиме 1.0 default 3650 дней; env); не удаляет | Не путать с retention; после удаления аккаунта неактуально |
| Локализация | Не подтверждена; staging IP; production-домена нет | Подтвердить РФ; HTTPS; release APK HTTPS-only |
| Согласия | Нет общего/DeepSeek/возраста; family `v1`; нет текста/чекбокса | Таблица согласий, версии, отзыв; см. `PERSONAL_DATA_CONSENT_DRAFT.md` |
| Безопасность | Argon2id, JWT/refresh, Keystore, RBAC, guard'ы, redaction, rate limit; staging HTTP; нет шифрования БД/бэкапов; нет 2FA; нет антивируса; пентест не проводился | Шифрование дисков/бэкапов, 2FA, ограничение админки, пентест/red-team, мониторинг инцидентов |

## 8. Реализовано vs план/TODO

| Возможность | Статус | Комментарий/доказательство |
|---|---|---|
| Каскадное удаление аккаунта (БД) | ✅ Реализовано | `DELETE /users/me`; FK CASCADE/SET NULL; E2E по удалению; полный подсчёт строк — TODO |
| Удаление файлов вложений | ❌ Не реализовано | Строки удаляются, файлы остаются; `path.unlink()` только при ошибке сохранения |
| Удаление из логов/бэкапов | ❌ Не реализовано | Retention/бэкапы не настроены |
| Удаление `admin_audit_logs`/`ai_quality_events`/`billing_events` | ❌ Не реализовано | SET NULL/без FK; остаются |
| Семейный доступ + отзыв + разрешения | ✅ Реализовано | active + permissions; student-only changes; revoke; 404/403; события |
| Согласия семейные | ⚠️ Частично | Версии `v1`/время/события; нет текста/чекбокса |
| Согласие на обработку при регистрации | ❌ Не реализовано | Нет полей/экрана/фиксации |
| Согласие на DeepSeek / отказ от ИИ | ❌ Не реализовано | Нет отдельного согласия/переключателя |
| Возрастной gate / <14 | ❌ Не реализовано | Возраст не собирается |
| Минимизация DeepSeek (email/имя/user_id не уходят) | ✅ По коду; ⚠️ тест/аудит | См. раздел 4; нужен автотест/релизная проверка |
| AI usage без содержимого | ✅ Реализовано | `ai_usage_logs` — метаданные; AI-сервис не логирует контент |
| Redaction логов | ✅ Реализовано | JWT/пароли/ключи/email; исключение — сообщение ошибки провайдера |
| Rate limiting | ✅ Реализовано | Redis + in-memory fallback; ключи с IP/user_id; TTL |
| Шифрование токенов на устройстве | ✅ Реализовано | Keystore AES-256-GCM; `allowBackup=false` |
| HTTPS в production | ⚠️ Требование/план | Staging HTTP; release требует HTTPS; домена нет |
| Локализация БД в РФ | ⚠️ Не подтверждено | Staging IP; production — TODO |
| DPA/юрисдикция DeepSeek | ❌ Не подтверждено | В репозитории нет; P-06 |
| Уведомление РКН | ❓ Не подтверждено | P-14; подтверждения нет |
| 2FA админки / аудит чтения | ❌ Не реализовано | 2FA нет; GET не аудируются; `/admin` на staging публично по HTTP |
| RBAC админки | ✅ Реализовано | `require_roles`; роли; суперадмин — всё; SECURITY.md устарел |
| Retention-задачи | ❌ Не реализовано | Нет заданий очистки |
| Бэкапы | ❌ Не настроены | Нет сервиса в compose; production-план |
| DSAR-экспорт | ❌ Не реализовано | Только админские CSV; ручная процедура — TODO |
| Подтверждение email / восстановление пароля | ❌ Не реализовано | Нет полей/эндпоинтов; риск потери доступа |
| Удаление диалога тьютора | ✅ Реализовано (2026-12-24) | `DELETE /api/v1/tutor/sessions/{id}` (владелец, ученик): удаляются `tutor_sessions` + `tutor_messages`; `task_attempts.tutor_session_id` → NULL (попытки остаются в прогрессе). UI: удаление в истории диалога. Тикеты/диагностика отдельно не удаляются |
| Платёжный контур в 1.0 | ✅ Отключён (backend), UI удалён | `BILLING_ENABLED`; middleware; UI без billing; dormant-код/таблицы остаются; проверить release-env |
| Платёжные данные | ✅ Не собираются в 1.0 | Dormant-таблицы; в 1.0 пусты (проверить) |
| Антивирус/EXIF/шифрование вложений | ❌ Нет | Только magic bytes/размер; открытый риск |
| Пентест/red-team | ❌ Не проводились | См. SECURITY.md |

## 9. События и журналы (что именно пишется)

- **HTTP access:** `request_id`, `method`, `path`, `status`, `duration_ms`, `client_ip`, `user_id` (если авторизован). Без тел и заголовков. `X-Request-ID` может прийти от клиента (ограничен regex).
- **События приложения:** `user_registered`, `user_logged_in`, `user_logged_out`, `token_refreshed`, `account_deleted` (user_id), `family_link_requested/answered/revoked`, `family_permissions_changed`, `support_attachment_saved`, `support_ticket_created`, `ai_error_report_created`, `ai ok/error` (role/provider/model/version/tokens/cost/latency), `billing_disabled`, ошибки AI/вебхуков и т.п. — без содержимого сообщений/промптов.
- **AI-сервис:** `logger.info("AI ok ...")` — метаданные; `logger.warning` — код/детали ошибки (detail может содержать сообщение провайдера до 300 симв.); `JSON validation` — сводка ошибок без значений? Проверить; `record_quality_event` — `details` (может содержать ответ). 
- **Админ-аудит:** `admin_audit_logs` — `admin_email`, `action`, `entity_type`, `entity_id`, `details`, `ip_address`; пишется на login и mutate; GET не аудируется (по коду). `details` может включать превью сообщения, заметки, статусы, email администратора.
- **Логи не являются местом для ПДн:** запрещено логировать тела, токены, пароли, ключи, промпты/ответы; при добавлении новых логов — проверять redaction и минимизацию. IP пользователя в access-логах может рассматриваться как ПДн; срок — в политике.

## 10. Открытые вопросы для юриста/архитектора

1. **DeepSeek:** оператор/обработчик? страна? договор/DPA? хранение/обучение? сроки? Можно ли использовать один DeepSeek для 14–18 без отдельного согласия? Какие альтернативы?
2. **Возраст/согласия:** как совместить 14–18 (<14), отсутствие age gate и сбор согласий? Нужно ли согласие законного представителя на DeepSeek для 14–18? Где хранить доказательства?
3. **Локализация/РКН:** какие уведомления и в какие сроки; достаточно ли ВМ в РФ; что с бэкапами/логами; кто ответственный?
4. **Retention:** утвердить сроки по каждой категории; как удалять из бэкапов/логов/аудита/quality events; что делать с файлами вложений.
5. **Права субъектов:** как реализовать экспорт/удаление без доступа; как обрабатывать запросы родителей/законных представителей; сроки; минимальные подтверждения.
6. **Админы:** допустим ли доступ support к переписке/вложениям; нужен ли аудит чтения; 2FA; ограничение `/admin`; кто владелец БД/логов.
7. **Аналитика:** можно ли обрабатывать AI usage с `user_id` и выгрузки с email/именем на законном интересе/согласии; как минимизировать CSV.
8. **ФИПИ/контент:** достаточно ли атрибуции; можно ли хранить/обрабатывать официальные материалы; не является ли использование товарного знака/названия ФИПИ нарушением.
9. **Отзывы:** где видны, нужно ли согласие на публикацию, можно ли ссылаться на «публикацию» в UI.
10. **Платёжные dormant-таблицы:** удалять/очищать тестовые данные; что с `billing_events`; не создают ли они риск при будущем включении.

## 11. Источники и методика

Проверено по рабочей копии 2026-12-24 (без изменения кода):

- **API и сервисы:** `backend/app/api/v1/{auth,users,family,tutor,diagnostics,attempts,history,support,feedback,reviews,ai_reports,admin}.py`; `backend/app/services/{auth,users,family,tutor/service,diagnostics,planner,feedback,admin_support,verification/engine,ai/agents,ai/service,ai/providers/deepseek}.py`.
- **Модели:** `backend/app/models/{user,learning,tutor,study_plan,diagnostics,extension,ai_usage,rag}.py`.
- **Конфиг/инфра:** `backend/app/core/{config,middleware,logging,rate_limit}.py`; `backend/app/main.py`; `docker-compose.yml`; `.env.example`.
- **Android:** `android/feature/.../{auth/AuthScreen,profile/ProfileScreen,parent/ParentProfileScreen,support/SupportScreen,tutor/TutorScreen,history/HistoryDetailScreen,family/FamilySection}.kt`; `android/data/.../{local/TokenStore,repository/RepositoriesImpl}.kt`; `android/app/src/main/AndroidManifest.xml`.
- **Документы (для сверки, часть устарела):** `docs/FAMILY_PRIVACY.md`, `SECURITY.md`, `DATABASE.md`, `FEEDBACK_SUPPORT.md`, `RELEASE_1_0_PLAN.md`, `AI.md`.
- **Не проверялось:** реальные production-данные, прод-БД, DPA/договоры, реальный трафик DeepSeek, логи staging (кроме описания кода), бэкапы (отсутствуют), пентест. Суммы/сроки/страны, помеченные `[...]`, — плейсхолдеры.

## 12. Расхождения с существующей документацией (найдены при сверке)

| Документ | Утверждение в документе | Факт по коду на 2026-12-24 |
|---|---|---|
| `docs/SECURITY.md` §12.1/§12.3/§12.7 | «RBAC не реализован; любой активный админ = полный доступ» | В `admin.py` есть `require_roles`, роли `support`/`analyst`/`content_manager` и `superadmin`; RBAC реализован. Остаются риски: 2FA нет, аудит чтения не ведётся, суперадмин всесилен. Документ устарел. |
| `docs/FAMILY_PRIVACY.md` §3.2 | Разрешения меняет «родитель (PATCH)» | В коде `PATCH /family/links/{id}/permissions` требует `require_student`; родитель не может менять разрешения — только ученик. Родитель может отозвать связь. |
| `docs/FAMILY_PRIVACY.md` §3.1 | Родитель видит «данные ребёнка» в рамках разрешений | Дополнительно родитель видит email и display_name ребёнка в карточке связи (и ученик — email/имя родителя); это не описано в матрице. |
| `docs/FAMILY_PRIVACY.md` §5.1 | Согласие на обработку ПДн при регистрации — «вне расширения, зона 1.2» | В коде согласия при регистрации нет; текстов/полей/версий нет — блокер P-04/C-01. |
| `docs/FAMILY_PRIVACY.md` §8.1 | Файлы вложений «должны быть удалены отдельной процедурой (в 1.1 — проверить)» | Не реализовано: `path.unlink()` только при ошибке сохранения; при удалении аккаунта файлы остаются. |
| `docs/SECURITY.md` §12.1 #10 | CSV-выгрузки с PII-минимизацией | Экспорт users содержит email/display_name; tickets/reviews/feedback/AI reports — email/name и содержимое; минимизация не реализована. |
| `docs/DEPLOYMENT.md` / `VM_DEPLOYMENT.md` | Staging — HTTP, тестовый; production требует HTTPS/домен | Подтверждено; production-домена/HTTPS нет; наш документ это отражает. |
| `docs/SECURITY.md` §12.5 | Retention/DSAR/бэкапы/файлы вложений — открытые пункты | Подтверждено: не реализованы; наш документ фиксирует как блокеры. |
| `docs/SECURITY.md` §8 | «В MVP согласие родителей не запрашивается» | Для 1.0 тексты согласий/возрастной политики всё ещё не реализованы — блокер; нельзя запускать публично. |
| `docs/RELEASE_1_0_PLAN.md` | Free-mode и удаление billing UI — P0-3/P0-4 | В коде на 2026-12-24: флаг/guard и удаление UI из навигации/профиля есть; dormant-код/таблицы сохранены; проверить итоговую release-сборку/env. |
| `docs/RELEASE_1_0_PLAN.md` | P0-8 — удаление диалога тьютора | Реализовано 2026-12-24: `DELETE /tutor/sessions/{id}`, UI в истории; тест `test_delete_tutor_session_owner_only_and_detaches_attempts`. |

## 13. Изменения карты

| Версия | Дата | Изменение |
|---|---|---|
| draft-0.1 | 2026-12-24 | Первая редакция: таблицы, DeepSeek-потоки, доступ, удаление, retention, статусы; зафиксированы блокеры и расхождения. |

**Ещё раз: это черновик; он не является юридическим заключением.**
