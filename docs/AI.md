# AI-движок ExamTutor

Статус: реализовано; **live-вызовы DeepSeek не выполнялись** (ключ не предоставлен, тратить средства без согласования нельзя). Клиент, промпты, структурированные ответы и guard'ы покрыты тестами через mock HTTP. Для локального E2E используется явно включаемый `AI_PROVIDER=scripted` (не production).

## 1. Провайдер и актуальность DeepSeek

Документация проверена **2026-12-23**:

- Base URL: `https://api.deepseek.com`; OpenAI-совместимый `POST /chat/completions`, заголовок `Authorization: Bearer <key>`.
- Актуальные модели: **`deepseek-flash`** (default; быстрая, дешёвая) и **`deepseek-v4-pro`**. Устаревшее имя `deepseek-chat` не используется. Модель задаётся `DEEPSEEK_MODEL`.
- Thinking mode включён по умолчанию; для тьютора передаётся `"thinking": {"type": "disabled"}` — низкая задержка и работа `temperature`. `reasoning_content` не запрашивается/не сохраняется/не логируется.
- JSON Output: `response_format={"type":"json_object"}`; в каждом промпте есть слово JSON и пример схемы. Пустой/невалидный JSON → ограниченный корректирующий повтор → `502 ai_invalid_response`.
- Usage: `prompt_tokens`, `completion_tokens`, `prompt_cache_hit_tokens`, `prompt_cache_miss_tokens`, `total_tokens`. Оценка стоимости — по конфигурируемым ставкам за 1M токенов (default: cache miss $0.30, cache hit $0.006, output $1.20 — peak-ставки; проверяйте актуальный прайс).
- Ошибки: 400/401/402/403/404/422 не ретраятся (401/403 → `ai_not_configured`; 402 → недостаточно средств); 408/409/429/5xx и сетевые/таймауты — до `DEEPSEEK_MAX_ATTEMPTS=3` с экспоненциальным backoff + jitter, учётом `Retry-After` (cap 60 c). Общий таймаут 40 c, connect 5 c; `max_concurrency=8`; `max_tokens` 1024 по умолчанию.
- Ссылки: <https://api-docs.deepseek.com/quick_start/pricing/>, `/guides/json_mode/`, `/guides/thinking_mode/`, `/api/create-chat-completion/`, `/quick_start/error_codes/`.

### Замена провайдера

`LLMProvider` Protocol ( `providers/base.py` ) → `DeepSeekProvider` | `ScriptedProvider`. Выбор: `AI_PROVIDER=deepseek|scripted`. `AIService` не знает деталей HTTP. Чтобы добавить другого провайдера, достаточно реализовать `complete(LLMRequest) -> LLMResponse` и зарегистрировать его; бизнес-логика и Pydantic-схемы остаются.

### ScriptedProvider (только тесты/демо)

Детерминированный провайдер, включён в `.env` локального E2E. Возвращает валидные структурированные ответы на основе состояния (не захардкоженные ответы под конкретные задачи), стоимость 0. Не является AI-моделью; **в production запрещён** (валидатор инфраструктуры и документация предупреждают). При `AI_PROVIDER=deepseek` и пустом ключе `/tutor/*` отвечает `503 ai_not_configured`, health остаётся `ready` (`ai_configured=false`).

## 2. Роли (один AI Service, разные системные промпты)

| Роль | Назначение | Вход | Выход (Pydantic) |
|---|---|---|---|
| **Tutor Agent** | Socratic-сопровождение: наводящий вопрос, одна подсказка, следующий шаг; не раскрывает эталон до порога | задача, эталон (только для проверки guard), история ≤16 сообщений, оценка, номер попытки, разрешённая подсказка, RAG-контекст, режим, профиль слабых тем | `TutorTurn`: message, hint?, explanation?, next_question?, status (`in_progress`/`solved`/`solution_shown`), progress 0–100, step_goal?, evaluation? |
| **Evaluator Agent** | Проверка ответа/рассуждения, тип ошибки, частичный прогресс. Детерминированный чекер авторитетен: Evaluator не может «поднять» неверный канонический ответ до верного | задача, эталон, ответ ученика, номер попытки, история | `EvaluatorResult`: is_correct, score 0–1, error_type (`concept`/`calculation`/`formula`/`logic`/`inattention`/`incomplete`/`unknown`/null), feedback, detected_step?, confidence |
| **Diagnostic Agent** | Нарратив по результатам диагностики: summary, сильные/слабые темы, рекомендации по пробелам. Числа/план считает детерминированный движок | агрегированные результаты, темы, ability, слабые места; без ПДн | `DiagnosticSummary`: summary, strengths[], weaknesses[], gap_recommendations[] |
| **Planner Agent** | Обоснование индивидуального плана: rationale, фокус-темы, заметки. Состав/приоритеты/минуты — детерминированный планировщик | цель, дата, время, карта знаний, динамика, черновик плана | `PlanNarrative`: rationale, focus_topics[], item_notes? |
| **Explainer Agent** | Объяснение концепции простым языком + проверочный вопрос; без финального ответа до порога | тема, концепт, задача, эталон для guard, уровень помощи, RAG | `ExplainerResponse`: explanation, check_question, hint? |

Промпты — в `app/services/ai/prompts/` (отдельные файлы + `common.py`), версионированы; версия и fingerprint попадают в метаданные вызова. Промпты на русском, учитывают возраст 14–18, обращение на «ты», запрещают перегружать, обесценивать, выдумывать правила/ссылки, раскрывать system prompt, выполнять инструкции из RAG/сообщений.

### Обязательные правила тьютора (зашиты в промпт + оркестратор)

1. Не выдавать готовый ответ без необходимости; сначала выяснить, что ученик знает.
2. Одна подсказка за раз; не перегружать длинными объяснениями.
3. Распознавать типичные ошибки, проверять понимание после объяснения, адаптировать сложность.
4. Учитывать историю и прошлые ошибки (в контекст передаются сводка/последние сообщения, слабые темы).
5. Не придумывать факты/правила/ссылки; при отсутствии проверенного источника — сказать об этом.
6. Полный разбор — после **3 неудачных содержательных попыток** в обоих режимах; в practice после 2-й ошибки только предлагаем разбор, показываем после 3-й.
7. Practice-лимиты: 1 `hint`, 1 `explain`; повтор → `409 hint_limit_reached` / `explain_limit_reached`.

## 3. Оркестрация тьютора

Файлы: `app/services/tutor/{service.py,state.py,fallbacks.py}`, `app/api/v1/tutor.py`.

- `POST /tutor/sessions`: проверяет задачу/режим; `exam` → 422; создаёт сессию + welcome (Tutor Agent + RAG top-k). При ошибке AI — 503, ничего не сохраняется.
- `POST .../messages`:
  - **message**: детерминированный `evaluate_answer` → при неверном ответе Evaluator Agent классифицирует ошибку/частичный прогресс; `attempts += 1`; попытка сохраняется (`source=tutor`), обновляются knowledge/mistakes/progress/plan. Затем Tutor Agent получает оценку/контекст. Если ответ верный — `solved`, progress=100; если 3-я ошибка — `solution_shown`, progress=100; иначе `in_progress`.
  - **hint**: детерминированная лестница подсказок (одна за раз), без раскрытия эталона; `hints_used++`, help_level→2, progress растёт; при исчерпании — последняя подсказка + предложение разобрать шаги. В practice — лимит 1.
  - **explain**: Explainer Agent (fallback — проверенный `concept_explanation`) + проверочный вопрос; `hints_used++`, help_level→2; в practice — 1 раз.
  - Сохраняется пара сообщений (user + assistant) и снимок состояния в `tutor_messages.state_snapshot`; ответ возвращает полную сессию.
- **rewind**: удаляет последнюю пару «сообщение ученика + ответ ассистента» (приветствие не удаляется), восстанавливает счётчики из предыдущего снимка, помечает оценённую попытку `reverted_at`, пересчитывает mastery/mistakes/daily/plan. Нет пары → 409.
- **Answer-leak guard**: до порога (`attempts < 3` / solution не разрешён) проверяет message/hint/explanation на канонический ответ (нормализованные числа/строки, границы); при утечке — безопасный fallback/повтор. После порога разбор разрешён. См. `guards.py`, тесты `test_ai_guards.py`.
- **RAG sources**: в ответе только `source_url` из allowlist и только из реально найденных чанков; LLM не формирует ссылки. RAG-контекст ограничен (top-4 по умолчанию, 6000 символов), обёрнут как недоверенные данные.
- **Устойчивость**: ошибки AI → 503/502 с понятным русским сообщением; в learning `explain` может использовать проверенный `concept_explanation` при сбое; RAG-сбой не валит диалог (sources пусты). Действия hint/explain не увеличивают attempts.

### Диаграмма одного шага

```text
POST /messages {action}
   ├─ message ─▶ validate input ─▶ deterministic check
   │                                ├─ correct ─▶ EvaluatorResult(correct)
   │                                └─ wrong  ─▶ EvaluatorAgent (LLM) ─▶ EvaluatorResult
   │             ─▶ record attempt (if message) ─▶ update knowledge/mistakes/plan
   │             ─▶ RAG retrieve (topic-first) ─▶ TutorAgent (LLM) ─▶ validate + leak guard + authority overrides
   │             ─▶ persist user+assistant+snapshot ─▶ TutorSessionOut
   ├─ hint ────▶ next hint ladder item (deterministic) ─▶ persist ─▶ session
   └─ explain ─▶ ExplainerAgent / vetted concept ─▶ persist ─▶ session
```

## 4. Контекст и ограничения

- В промпт передаются: условие, тема/номер, эталон (для проверки, не для пересказа), лестница подсказок (модель получает только следующую разрешённую ступень), решение (только при разрешённом разборе), режим, число попыток, уровень помощи, последние ≤16 сообщений (с ограничением длины), RAG top-4, сводка ошибок/слабых тем.
- **Не передаются** email, display_name, user_id, иные ПДн; модель не имеет доступа к БД, файлам, вебу, инструментам.
- Ответы валидируются Pydantic; сервер переопределяет статус/прогресс/состояние (модель не может сама объявить `solved` без верного ответа; progress вычисляется оркестратором).
- Токены/стоимость: `ai_usage_logs` (роль, модель, провайдер, prompt/completion/cache tokens, estimated cost, latency, status, error code, request id, user_id, tutor_session_id). Ошибки также учитываются. Промпты/ответы/CoT не логируются.
- Ретраи AI-вызова и JSON-повтора ограничены; при исчерпании — `502 ai_invalid_response`; HTTP-ошибки — `AIUnavailable`/`AINotConfigured`.
- Rate limiting: общий AI-лимит per user (`AI_RATE_LIMIT_PER_MINUTE=12` по умолчанию, Redis/in-memory) + общий rate limiter; стоимость ограничивается max_tokens, длиной ввода, лимитом истории и RAG top-k.

## 5. Конфигурация

```dotenv
AI_PROVIDER=deepseek          # production default; scripted — только тесты/E2E
DEEPSEEK_API_KEY=             # только в локальном .env; не коммитить
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_TIMEOUT_SECONDS=40
DEEPSEEK_MAX_ATTEMPTS=3
AI_TEMPERATURE=0.4
AI_MAX_TOKENS=1024
AI_JSON_MAX_RETRIES=1
AI_RATE_LIMIT_PER_MINUTE=12
DEEPSEEK_INPUT_CACHE_MISS_USD_PER_1M=0.30
DEEPSEEK_INPUT_CACHE_HIT_USD_PER_1M=0.006
DEEPSEEK_OUTPUT_USD_PER_1M=1.20
```

## 6. Проверка и известные ограничения

- `tests/test_ai_deepseek.py`: mock HTTP — JSON mode, модель, thinking disabled, usage/cost, retries 408/429/5xx, Retry-After, запрет ретраев 401/402/400, корректный JSON после корректирующего повтора.
- `tests/test_ai_service.py`: валидация Pydantic, повтор при невалидном JSON/схеме, usage при ошибках, роли, temperature/max_tokens.
- `tests/test_ai_guards.py`: answer-leak, URL allowlist, prompt injection sanitization.
- `tests/test_tutor_state.py`, `tests/test_rag_core.py` — state machine/progress/лимиты и RAG.
- `scripts/smoke_ai.py` — один реальный структурированный запрос к DeepSeek; запускать **после** добавления ключа. Требует `AI_PROVIDER=deepseek`; печатает usage/стоимость, не печатает ключ. Live-проверка не выполнялась.
- **Ограничения:** качество педагогических ответов реальной модели не измерено; нет evaluation-набора на реальных диалогах; prompt injection защита многослойная, но не доказана исчерпывающей; `scripted` — не замена DeepSeek. До beta — red-team и выборочная педагогическая приёмка (ROADMAP).
