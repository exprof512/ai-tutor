# Verification Engine — проверка ответов и качество объяснений

- **Статус:** контракт и дизайн Release 1.1; реализация — в текущей итерации; финальная проверка — [`TESTING.md`](TESTING.md) §9.
- **Дата:** 2026-12-23. **Контракт:** [`EXTENSION_SPEC.md`](EXTENSION_SPEC.md) §2.6, §3; ADR [0013](adr/0013-verification-engine.md); [`AI.md`](AI.md).
- **Принцип:** эталон — авторитет; SymPy и правила — независимая детерминированная проверка; AI — вспомогательная оценка с честной пометкой; человек — финальная инстанция. **«100% проверено» без основания — запрещено.**

## 1. Проблема

LLM-тьютор может ошибаться в математике, соглашаться с неверным ответом или выдавать объяснение, которое выглядит убедительно, но не проверено. При этом ученик и родитель должны понимать, **что именно и как проверено**: ответ, объяснение, критерии — разные оси. Verification Engine отделяет:

1. **Правильность ответа** — детерминированно, где возможно (эталон, SymPy, правила), с указанием метода и уверенности.
2. **Качество объяснения** — проверено ли оно эталоном/правилом/экспертом или это AI-текст без независимой проверки.
3. **Соответствие критериям** — выполнены ли формальные критерии задания (например, «оба корня», «формат ответа», ограничения корней).

## 2. Иерархия уровней

| Уровень | Метод (`verification_method`) | Что это | Авторитет | Типичная уверенность | Статус-лейбл |
|---|---|---|---|---|---|
| **1** | `official_reference` / `reference_answer` | Официальный/проверенный эталон из контента (`task_answers`); `official` — если источник официальный | Высший для ответа | 0.95–1.0 | «Проверено по эталонному ответу» |
| **2** | `programmatic` (SymPy) | Подстановка корней, тождество, вычисление, ограничения `config.constraints` | Независимая детерминированная проверка | 0.97 при успешной проверке | «Проверено программно» |
| **3** | `rule_based` / `rag_source` | Структурированные `verification_rules` + `criteria`; подтверждение учебным источником | Правило/источник, не AI | по правилу (обычно 0.8–0.95) | «Подтверждено учебным источником» |
| **4** | `ai_review` | Отдельный провайдер/модель (`VERIFIER_PROVIDER`/`VERIFIER_MODEL`) | Вспомогательная оценка | ≤0.55, если модель та же; иначе — по политике, но не «истина» | «Оценено AI» |
| **5** | `manual_review` | Эксперт в админке | Финальная инстанция для спорного случая | 1.0 (уверенность эксперта, не «100% истина») | «Проверено экспертом» |
| — | `unverified` | Проверка не выполнялась/недоступна | Нет | низкая | «Требует дополнительной проверки» |

**Независимость AI-проверки:** отдельный провайдер/модель (`VERIFIER_PROVIDER`, `VERIFIER_MODEL`). Повторный вызов **того же** DeepSeek (та же модель/провайдер) не считается независимым: помечается `independent=false`, `confidence ≤ 0.55`, `method='ai_review'`, создаётся `ai_quality_events`. Нельзя выдавать «проверено AI» за независимую экспертизу.

## 3. Правила SymPy

`verification_rules`: `code` unique, `task_id` nullable, `subject_code`, `rule_type`, `expression`, `variable`, `expected` JSONB, `config` JSONB, `description`, `source` (`authored|official|admin`), `is_active`, timestamps. Индексы `task_id/is_active`.

| `rule_type` | Назначение | Что проверяется | Пример |
|---|---|---|---|
| `sympy_expression` | Вычисление/сравнение выражения | Значение/эквивалентность выражения | `12*3 + 4` vs ответ `40` |
| `equation_roots` | Корни уравнения | Подстановка корней, полнота множества, формат | `x**2 - 5*x + 6`, ожидаемые `{2, 3}` |
| `symbolic_equivalence` | Тождественность выражений | `simplify(a − b) == 0`, допустимые формы | `(x−1)(x−2)` ≡ `x²−3x+2` |
| `numeric_tolerance` | Численный ответ | `|a − b| ≤ tol` (абсолютный/относительный) | `3.14` vs `π` с допуском |
| `criteria_check` | Формальные критерии | Наличие шагов/условий/формата по `criteria` | «оба корня», «указано ОДЗ» |
| `domain_check` | Числовые ограничения ответа | `positive`, `non_negative`, `integer`, `not_zero`, `min`/`max` (включая exclusive), `allowed_values`, `forbidden_values` | например, ответ должен быть целым > 0 |

**Реализация (принципы):**

- Парсинг ответа — нормализация (разделители, запятая как десятичный знак, пробелы, `x=`/`y=`), затем **безопасный** разбор SymPy (`parse_expr` с ограниченным набором символов/функций; без `eval`, без выполнения пользовательского кода; лимит длины/сложности; таймаут). Недопустимый/непарсимый ответ → не «неверно» автоматически, а `unverified`/`manual_review`/warning (по заданию).
- `equation_roots`: извлечь корни из ответа (например, `2;3`, `2; 3`, `3;2`, `x=2; x=3`, по допустимым формам); `sympy.solve(expression, variable)`; проверить: (а) каждый предложенный корень подставляется в исходное уравнение (с учётом ОДЗ), (б) множество корней совпадает с полным (нет пропущенных/лишних), (в) формат допустим; вернуть `warnings` при нарушении.
- **Эквивалентные формы** допускаются, если правило/`config` это разрешает (`allowed_forms`); порядок и дубликаты — по `config` (`require_ascending`, `allow_duplicates`). Для `oge-quadratic-roots` порядок обязателен по возрастанию, дубликаты допускаются с предупреждением.
- **Лишние корни** (например, после возведения в квадрат) — warning/`is_correct=false` с объяснением; проверка подстановкой в исходное уравнение, а не только в преобразованное.
- **ОДЗ/ограничения корней:** в `equation_roots` задаются через `config.constraints` — например, `["x > 5"]` для `oge-algebra-02` (корень 2 исключается, остаётся 15). `domain_check` — **не** про ОДЗ выражений: он проверяет числовые ограничения ответа (`positive`, `non_negative`, `integer`, `not_zero`, `min`/`max` с exclusive, `allowed_values`, `forbidden_values`).
- **Численные допуски** — из `config` (`tolerance`, `abs/rel`); не «примерно равно» без правила.
- **Критерии** (`criteria_check`) — не заменяют проверку ответа; статус `criteria_compliance` отдельный.
- **Ограничения SymPy:** символьное упрощение не всегда доказывает эквивалентность (тригонометрия/радикалы/области определения); возможны зависания; нужны таймауты и лимиты; формулы с параметрами/текстовые ответы не покрываются; правило проверяет только то, что в нём описано.

## 4. Разбор примера: `x² − 5x + 6 = 0`

**Задание:** `oge-quadratic-roots` (фактическая запись в `backend/content/tasks.json`; `answer_format` — только `integer|decimal|text|choice`).

```json
{
  "slug": "oge-quadratic-roots",
  "statement": "Решите уравнение $x^2 - 5x + 6 = 0$. В ответе запишите корни в порядке возрастания через точку с запятой.",
  "answer_format": "text",
  "correct_answer": "2;3",
  "criteria": null
}
```

У задания 3 подсказки; `criteria` не заданы (поэтому `criteria_compliance` = `not_applicable`).

**Правило `verification_rules` (фактическое на 2026-12-23 — `backend/content/verification_rules.json`):**

```json
{
  "code": "oge-quadratic-roots.equation",
  "task_slug": "oge-quadratic-roots",
  "subject_code": "math",
  "rule_type": "equation_roots",
  "expression": "x**2 - 5*x + 6",
  "variable": "x",
  "expected": {"roots": ["2", "3"]},
  "config": {
    "domain": "real",
    "requires_all_roots": true,
    "require_ascending": true,
    "allow_duplicates": true,
    "tolerance": 1e-09
  },
  "source": "authored",
  "is_active": true
}
```

> В конфигурации **требуется возрастание корней** (`require_ascending: true`), дубликаты допускаются с предупреждением. Это правило конкретного задания; для других заданий порядок/дубликаты могут не требоваться (см. `config` правила).

**Шаги проверки для ответа `«2; 3»`:**

1. Нормализация: `2; 3` → список `["2", "3"]`. Парсер учитывает неоднозначность запятой: для ответа `2,3` при ожидании двух корней рассматриваются альтернативы `[2, 3]` и `[2.3]`; подтверждается та, что проходит проверку (см. тест `test_parse_root_set_handles_comma_ambiguity_and_labels`).
2. Символьное решение: `sympy.solve(x**2 - 5*x + 6, x)` → `[2, 3]`.
3. Подстановка каждого корня в **исходное** выражение: `2² − 5·2 + 6 = 0`, `3² − 5·3 + 6 = 0` — оба обращают уравнение в 0.
4. Полнота: множество ответов `{2, 3}` совпадает с полным множеством решений; пропущенных/лишних нет.
5. Формат: `2; 3` соответствует допустимой форме; **порядок должен возрастать** (`require_ascending: true` в правиле).
6. Результат: `is_correct=true`, `verification_method='programmatic'`, `verification_level=2`, `confidence=0.97`, `status_label='Проверено программно'`, `requires_manual_review=false`.

**Пример результата (сокращённо):**

```json
{
  "is_correct": true,
  "confidence": 0.97,
  "verification_method": "programmatic",
  "verification_level": 2,
  "reference_answer": "2;3",
  "explanation": "Корни уравнения: 2, 3. Каждый корень из ответа ученика подставлен в уравнение и обращает его в ноль; все допустимые корни найдены.",
  "sources": [
    {"kind": "reference_answer", "label": "Эталонный ответ задания", "url": null},
    {"kind": "sympy", "label": "SymPy · oge-quadratic-roots.equation", "url": null}
  ],
  "warnings": [],
  "status_label": "Проверено программно",
  "requires_manual_review": false,
  "dimensions": {
    "answer_correctness": {
      "is_correct": true,
      "confidence": 0.97,
      "method": "programmatic",
      "label": "Проверено программно"
    },
    "explanation_quality": {
      "status": "not_assessed",
      "confidence": null,
      "method": null,
      "note": "Объяснение не оценивалось."
    },
    "criteria_compliance": {
      "status": "not_applicable",
      "criteria": null,
      "note": "Формальные критерии для задания не заданы."
    }
  }
}
```

**Что означает уверенность 0.97:** это уверенность метода в рамках правила (детерминированная проверка + подстановка), **не** статистическая вероятность «истины» и не «100%». В этом примере (проверка попытки/движком) качество объяснения — `not_assessed`. Для сообщения тьютора с AI-объяснением `with_explanation_quality_dict` помечает его `ai_generated` (confidence ≤ 0.6) — оно не считается проверенным. `sources` для квадратного уравнения содержат записи `reference_answer` и `sympy` (формат `{kind,label,url}`); пустой список — не признак «проверено».

### 4.1. Матрица исходов (пример)

| Ответ | Ожидаемо | Результат | Пояснение |
|---|---|---|---|
| `2; 3` | ✅ | `is_correct=true`, programmatic, 0.97 | полное множество, формат ок |
| `3; 2` | ❌ (по правилу `require_ascending: true`) | `false` + warning «нарушен требуемый порядок возрастания» | корни верны, но формат не принят; ручная проверка/переформулировка |
| `2; 2; 3` | ✅ (дубликаты допускаются) | `true` + warning «повторяющиеся корни учтены один раз» | `allow_duplicates: true` |
| `2` | ❌ | `false` / warning «не все корни» | пропущен корень 3 |
| `2; 3; 4` | ❌ | `false` + warning «лишний корень» | 4 не подставляется: 16−20+6=2 ≠ 0 |
| `2,3` / `2, 3` | ✅ | `true` | парсер рассматривает и `[2,3]`, и `[2.3]`; подтверждается корректная альтернатива |
| `2,5` | ❌ | `false` + warning «не найден корень» | трактуется как десятичная дробь 2.5; корни 2 и 3 не найдены |
| `2 3`; `2;`; `2;;3`; `abc` | ❌ | `false` + warning «не удалось разобрать»; движок с эталоном → `reference_answer`, 0.95 | не распознано как набор корней |
| `2; 2` | ❌ | `false` + warning | неполное множество (нет 3); дубликат не спасает |
| пустой ответ (если дошёл до движка) / `x²−5x+6=0` | ❌ | `is_correct=false`, `verification_method='reference_answer'`, confidence 0.95 | неполный/неверный ответ; пустой ответ обычно отсекается валидацией API. `unverified` — только когда нет эталона и нет убедительного правила/AI |
| `(x−2)(x−3)=0` | ❌/⚠️ | ожидается `false` + warning «не удалось разобрать» (проверить тестом) | это уравнение, а не набор корней; правило не принимает разложение |
| `2; 3` при эталоне `2; 3`, но SymPy-ошибка/конфликт | ⚠️ | `is_correct=true`, `needs_review`, `requires_manual_review=true`, событие `verification_conflict` | эталон авторитетен; конфликт не скрывается |
| «нет решений» | ❌ | `false` | противоречит эталону и solve |

> Поведение соответствует `services/verification/sympy_checker.py` и `verification_rules.json` на 2026-12-23; точные тексты `warnings` и обработка эквивалентных форм — в коде/тестах. Для других заданий `config` может отличаться (например, без `require_ascending`).

## 5. Стандартизованный результат

`VerificationResultOut` (ответ API и JSONB в сообщениях/попытках):

| Поле | Тип | Смысл |
|---|---|---|
| `is_correct` | bool | Итоговая правильность ответа (с учётом контракта конфликтов) |
| `confidence` | 0..1 | Уверенность **метода**, не «вероятность истины» |
| `verification_method` | enum | `official_reference|reference_answer|programmatic|rule_based|rag_source|ai_review|manual_review|unverified` |
| `verification_level` | 1..5 / null | Уровень иерархии |
| `reference_answer` | string/null | Эталон (после попытки) |
| `explanation` | string | Проверочное объяснение/разбор |
| `sources` | list | Записи `{kind,label,url}`: `reference_answer`/`official_reference`, `sympy`, `criteria`, `ai_review`, `rag_source` и др. Для `oge-quadratic-roots` — эталон + SymPy; `url` обычно `null`; внешние URL — по allowlist |
| `warnings` | list | Предупреждения: формат, лишний/пропущенный корень, порядок, дубликат, ограничения, конфликт |
| `status_label` | string | Человекочитаемый статус из метода (см. §2) |
| `requires_manual_review` | bool | Нужна ли ручная проверка |
| `dimensions.answer_correctness` | object | `{is_correct, confidence, method, label}` |
| `dimensions.explanation_quality` | object | `{status: verified_by_reference|ai_generated|not_assessed|manual_review, confidence, method, note}` |
| `dimensions.criteria_compliance` | object | `{status: not_applicable|matches|manual_review, criteria, note}` |

**Хранение:** `verification_results` (user, task, attempt, tutor_session, tutor_message, answer_text, is_correct, confidence, method, level, reference_answer, explanation, sources, warnings, dimensions, requires_manual_review, status (`confirmed|needs_review|overridden`), reviewed_by_admin_id, reviewed_at, review_note); `task_attempts.verification_method/confidence`; JSONB `tutor_messages.verification`; `verification_status` в `tutor_sessions`; `AttemptResult.verification`; `TutorMessageOut.verification` (для оценки/решения/подсказки; у приветствия/вопросов — `null` или `ai_generated`). **Публичный API до попытки эталон не отдаёт** — как и раньше.

**Где в коде:** `VerificationResultOut` — `app.schemas.verification`; ручная проверка — `apply_manual_review` в `app.services.verification.quality`; для сообщений тьютора — `persist_message_verification`, `with_explanation_quality_dict` (выставляют `explanation_quality` по происхождению текста; AI-объяснение → `ai_generated`, confidence ≤ 0.6, не «проверено»).

**Три оси не смешиваются:** правильный ответ с непроверенным объяснением — это `is_correct=true` + `explanation_quality='ai_generated'`/`not_assessed`; нельзя писать «решение проверено», если проверен только ответ. И наоборот: красивое объяснение не делает неверный ответ верным.

## 6. Конфликты и ручная проверка

**Порядок и комбинирование:**

1. **Reference** (эталон) авторитетен для ответа. **Programmatic** (SymPy) может независимо подтвердить или опровергнуть.
2. `reference=False`, `programmatic=True` (symbolic/equation) → `is_correct=True`, `method='programmatic'`, `confidence=0.97`, **warning о расхождении** (эталон/правило могли устареть — сигнал). Это не «молчаливая победа» SymPy: расхождение видно в `warnings`/качестве.
3. `reference=True`, `programmatic=False` → `is_correct=True` (эталон авторитетен), `status='needs_review'`, warning, `requires_manual_review=True`, quality event **`verification_conflict`**. Нельзя просто оставить «верно» без флага.
4. **Evaluator (AI) vs reference**: AI-оценка не может переопределить эталон; расхождение → `evaluator_conflict`, приоритет у reference; при необходимости — manual review.
5. **AI-верификатор vs reference/programmatic:** расхождение → конфликт/`needs_review`; AI не переопределяет эталон; при same-model — независимость не заявляется.
6. **Нет правила и нет AI-проверки:** для эталонных задач — `result` из reference: `method='reference_answer'`, `confidence=0.95`, `explanation_quality='not_assessed'`/`ai_generated`; для задач без эталона — `unverified`/`manual_review`. Не выдумывать уверенность.
7. **Ручная проверка:** `POST /admin/verification/results/{id}/review {is_correct, note}` → `method='manual_review'`, `level=5`, `confidence=1.0`, `status='overridden'` (если изменено) или `confirmed`, `reviewed_by_admin_id`, `reviewed_at`, `review_note`; audit; quality event `manual_review` (или фиксация в details). Эксперт может подтвердить/опровергнуть ответ и отметить качество объяснения. Ручная проверка — финальная для отображения, но **не удаляет** историю конфликта/предыдущие данные; аудит сохраняется.
8. **Повторная проверка** после исправления правила/эталона — новая запись/пересчёт с версионированием; старые результаты не переписываются молча.

**Очередь:** `GET /admin/verification/results?needs_review=&status=&task_id=&limit=&offset=`; админ видит ответ, эталон, правило, warning, dimensions, AI-review; после review — статус, кто/когда, note.

## 7. События качества (`ai_quality_events`)

| `event_type` | Когда | Severity (ориентир) |
|---|---|---|
| `answer_leak_guard` | Guard обнаружил потенциальную утечку эталона/решения раньше порога | high |
| `evaluator_conflict` | AI-evaluator разошёлся с эталоном/детерминированной проверкой | medium/high |
| `verification_conflict` | reference vs SymPy/правило разошлись; ручной review | medium/high |
| `invalid_ai_response` | Модель вернула невалидный JSON/структуру после повторов | medium |
| `hallucinated_source` | RAG/ответ содержит источник вне allowlist/выдуманный URL | high |
| `manual_review` | Результат отправлен/проверен экспертом | low/medium |
| `other` | Прочие события; жалоба пользователя (`details.source='user_report'`) | по ситуации |

Поля: `user_id`, `tutor_session_id`, `tutor_message_id`, `task_id`, `provider`, `model`, `prompt_version`, `details` JSONB, `severity` (`low|medium|high`), `status` (`open|reviewed|resolved`), `resolved_at`. Запись — через helper `record_quality_event`; **сбой записи не должен ронять основной запрос** (логируется). События видны админу, фильтруются, статус меняется, экспортируются. `ai_error_reports` создают событие (тип `other` + `details.source='user_report'` или `user_report` — по фактическому enum) и тикет.

**Метрики качества (ориентир):** доля `invalid_ai_response`/`evaluator_conflict`/`verification_conflict` на 1000 ответов; время до разбора; доля ручных review; доля жалоб; повторяемость по заданию/модели/версии промпта. В 1.1 — сбор и админ-просмотр; дашборды/алерты — 1.3.

## 8. Политика качества объяснений

- Объяснение **всегда** имеет статус: `verified_by_reference` (сверено с эталонным разбором/правилом), `ai_generated` (сгенерировано AI, не проверялось независимо), `not_assessed` (не оценивалось), `manual_review` (проверено экспертом). Нельзя показывать «проверено» без основания.
- **Ответ и объяснение — разные статусы.** Для большинства заданий ответ проверяется эталоном/SymPy, а объяснение — AI-генерация: UI/API должны отражать это раздельно.
- **Не заявлять** «решение проверено экспертом», если эксперта не было; «проверено по эталону» — если сверялся только краткий ответ, а не разбор.
- `criteria_compliance` — отдельно: `not_applicable` (нет критериев), `matches` (формальные критерии выполнены), `manual_review` (нужна оценка человеком).
- **Уверенность** не округлять до 100%; `confidence=1.0` допустима только для manual review (как уверенность эксперта) и не должна отображаться как «100% гарантия».
- **Версионирование:** изменения правил/промптов/модели — фиксировать `prompt_version`, `model`, `calibration_version`; старые результаты сохраняют контекст.

## 9. Покрытие и ограничения

**Пилот (фактически 7 правил на 2026-12-23, минимум по контракту — 4–6):** `oge-numbers-01.expression`, `oge-probability-01.numeric`, `oge-practice-01.tariff`, `oge-geometry-02.trapezoid`, `oge-algebra-01.equation`, `oge-algebra-02.equation`, `oge-quadratic-roots.equation` (файл `backend/content/verification_rules.json`). Остальные задания (24 из 31):
- эталонные — `reference_answer` (уверенность 0.95 по эталону);
- без эталона/правила — `unverified`/AI-review/manual по политике;
- AI-проверка — только если настроен `VERIFIER_PROVIDER`/`VERIFIER_MODEL`; иначе — не вызывать и честно помечать.

**Ограничения (честно):**

1. **Правила покрывают подмножество** (единицы заданий); «Verified» не означает «все задания проверены программно».
2. **SymPy не всесилен:** эквивалентность с ОДЗ, параметрами, тригонометрией, текстовыми/развёрнутыми ответами; парсинг русских форматов; таймауты; опасность неограниченного упрощения.
3. **AI-проверка не независима при той же модели** (`independent=false`, confidence ≤0.55); даже другой модели нельзя доверять как эталону; AI не отменяет reference.
4. **Нет формального доказательства/сертификации**; уверенность — эвристика метода, не калиброванная вероятность.
5. **Качество объяснений** в основном не проверяется автоматически; human review — выборочный, не 100% покрытие.
6. **Нет валидации на реальных работах/экспертной выборке** в 1.1; согласие проверок не измерено; precision/recall не заявляются.
7. **Ручная проверка** масштабируется плохо; очередь может расти; SLA не обещается.
8. **Ошибки в эталоне/правиле** возможны; конфликт — сигнал, а не автоматическое «правильно»; нужен процесс исправления контента (админка + аудит + версия).
9. **Сложные/творческие задачи** (доказательства, развёрнутые решения) не покрываются SymPy; для них — criteria/manual/AI с честной пометкой.

## 10. Тесты и приёмка

- `x²−5x+6=0`: корни `2;3` → `programmatic`, level 2, is_correct=true; эквивалентные формы; `3;2`; `x=2; x=3` (если разрешено).
- Неверные: пропущенный корень (`2`), лишний (`2;3;4`), неверный формат (`2 3`, `2;`, `2;;3`), не ответ, `2,5` (как 2.5); `3;2` — порядок; `2;3;3` — дубликат с warning; `warnings`/`is_correct` соответствуют §4.1. `2,3`/`2, 3` принимаются (см. тест).
- Правила: `sympy_expression`, `numeric_tolerance`, `criteria_check`, `domain_check` — позитив/негатив; небезопасный/непарсимый ввод не выполняется; таймаут.
- Конфликты: reference=false + programmatic=true → programmatic, 0.97, warning; reference=true + programmatic=false → needs_review, requires_manual_review, `verification_conflict`; evaluator vs reference → `evaluator_conflict`.
- Manual review: `POST /admin/verification/results/{id}/review` → manual, level 5, confidence 1.0, status, audit; повторная попытка/чужой админ/студенческий токен → отказ.
- AI-review: same-model → `independent=false`, confidence ≤0.55, quality event; отдельный провайдер — по политике; нет верификатора → fallback/reference/unverified.
- Статусы: ни один результат не показывает «100% проверено» без основания; `status_label` соответствует методу; оси не смешиваются; `explanation_quality` честный.
- Интеграция: `AttemptResult.verification`, `TutorMessageOut.verification`, `tutor_messages.verification` JSONB, `verification_results` (attempt_id/tutor_message_id), `task_attempts.verification_method/confidence`; приветствие/вопросы — не «проверено».
- Качество: `ai_error_reports` → тикет + quality event; `answer_leak_guard`, `invalid_ai_response`, `hallucinated_source` создаются и видны в админке; сбой записи события не ломает ответ.
- Регрессия: 137 backend + 13 Android; E2E v1; существующие `AttemptResult` поля обратно совместимы.

**Факт (2026-12-23):** `backend/tests/test_verification.py` — **103 passed** по отчёту backend-verification (покрыты SymPy-чекер, матрица корней/форматов, `domain_check`/`numeric_tolerance`/`criteria_check`, конфликты, manual review, AI-review, quality events, интеграция с попытками/тьютором). Лог/повторный прогон — QA/lead; до этого счётчик считать подтверждённым отчётом владельца тестов, а не независимым прогоном.
