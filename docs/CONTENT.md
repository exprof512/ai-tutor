# Контент и происхождение данных

Этот документ — контракт между командой контента и backend-сидом. Файлы лежат в `backend/content/`.

## Принципы

1. **Никаких выдуманных материалов ФИПИ.** Всё, что помечено `official_fipi`, должно иметь реальный файл-первоисточник, скачанный с `fipi.ru`/`doc.fipi.ru`, и реальный URL. Авторские задания помечаются `exam_tutor_original` и не называются официальными.
2. **Проверенный эталон.** У каждого задания есть один канонический ответ и решение, проверенные вручную/автотестом.
3. **Последний официальный набор — 2027.** На 2026-12-23 ФИПИ опубликовал демоверсии/спецификации/кодификаторы 2027 года:
   - ОГЭ: `https://doc.fipi.ru/oge/demoversii-specifikacii-kodifikatory/2027/ma_9_2027.zip`
   - ЕГЭ (профиль, база): `https://doc.fipi.ru/ege/demoversii-specifikacii-kodifikatory/2027/ma_11_2027.zip`
   Скачанные исходники и извлечённый текст лежат вне репозитория в `D:\Github\exam-tutor-data\fipi_raw` и `D:\Github\exam-tutor-data\fipi_text`.
4. **Разделение типов контента**:
   - `official_fipi` — задания/тексты из официальных документов (только при дословной проверке; иначе не включать как задание).
   - `exam_tutor_original` — авторские задания, написанные командой ExamTutor в формате ОГЭ/ЕГЭ, с проверяемым ответом.
   - `ai_explanation` / `user_authored` — зарезервированы; в MVP-сиде отсутствуют.
   - RAG `document_kind`: `official_demo` | `official_specification` | `official_codifier` | `official_criteria` | `methodical_recommendation`. В MVP-индексе только официальные документы ФИПИ 2027 по математике + (опционально) методические рекомендации.

## `backend/content/topics.json`

Массив объектов:

```json
{
  "code": "oge_numbers",
  "exam_type": "oge",
  "subject_code": "math",
  "title": "Числа и вычисления",
  "description": "Действия с дробями, степенями и корнями; вычисления.",
  "order_index": 1
}
```

Требования: уникальные `code`; `exam_type` ∈ `oge|ege`; `subject_code="math"`. Минимум 6 тем на экзамен (в идеале 7–9). Темы должны соответствовать кодификатору 2027 (названия близко к официальным разделам).

## `backend/content/tasks.json`

Массив объектов (22–30 заданий; минимум 12 ОГЭ и 10 ЕГЭ, по 2–3 на тему, чтобы адаптивная диагностика могла покрыть темы):

```json
{
  "slug": "oge-numbers-01",
  "exam_type": "oge",
  "subject_code": "math",
  "topic_code": "oge_numbers",
  "exam_number": 6,
  "difficulty": 1,
  "task_type": "short_answer",
  "answer_format": "decimal",
  "statement": "Найдите значение выражения $5{,}2 \\cdot 3{,}1$.",
  "choices": null,
  "correct_answer": "16.12",
  "tolerance": 0.01,
  "unit": null,
  "hint_ladder": [
    "Вспомни, как умножать десятичные дроби: сначала умножь 52 на 31.",
    "В произведении 52 · 31 = 1612 отдели запятой две цифры справа.",
    "Сколько цифр после запятой в каждом множителе? Сложи их количество."
  ],
  "concept_explanation": "При умножении десятичных дробей ...",
  "solution": "5,2 · 3,1 = 16,12. ...",
  "criteria": null,
  "source": {
    "kind": "exam_tutor_original",
    "label": "ExamTutor · авторское задание",
    "url": null,
    "publisher": "ExamTutor",
    "publication_year": 2026,
    "document_version": "1.0"
  }
}
```

Правила полей:

- `slug` — уникальный, `^[a-z0-9]+(?:-[a-z0-9]+)*$`; по нему сид делает детерминированный UUID (`uuid5`).
- `exam_type` ∈ `oge|ege`; `subject_code` ∈ `math`; `topic_code` должен существовать в `topics.json` с тем же `exam_type`.
- `exam_number` — целое 1..25 (ОГЭ: 1–25; ЕГЭ профиль: 1–19). Должно соответствовать реальному номеру задания в демоверсии/спецификации 2027, если задание стилизовано под конкретную позицию.
- `difficulty` — 1..5 (1–2 базовый, 3 повышенный, 4–5 высокий).
- `task_type`: `short_answer` | `single_choice` | `open_response`. Для `single_choice` нужны `choices` (`[{"key":"1","text":"…"}]`, 2–6 вариантов) и `answer_format="choice"`, `correct_answer` = ключ. Для `short_answer` — `answer_format` ∈ `integer|decimal|text`; `choices=null`. Для `open_response` допускается короткий финальный ответ (`answer_format` как у short_answer) — тьютор оценивает рассуждение, а эталон проверяет финальный ответ; в `criteria` можно положить авторские критерии.
- `correct_answer` — строка. Для `decimal` — с точкой как разделителем, без пробелов и единиц; принимаются эквивалентные записи (`16,12`, `16.12`). Для `integer` — целое (допускается `−3`/`-3`). Для `text` — нормализованная строка (регистр/пробелы не важны; эталон в нижнем регистре). Для `choice` — ключ варианта (`"1"`).
- `tolerance` — число ≥0 или `null` (для decimal; по умолчанию 0.01; для integer/choice/text игнорируется).
- `unit` — строка или `null` (например `"%"`, `"см"`); ответ ученика может содержать единицу — нормализатор её отбросит, если она совпадает.
- `hint_ladder` — 3–4 подсказки, строго от общего к частному, **каждая следующая не должна содержать финальный ответ**; формулировки на русском, одна подсказка = один шаг. Последняя может быть почти алгоритмом, но без подстановки ответа.
- `concept_explanation` — 2–5 предложений теории/метода без финального ответа (для кнопки «Объясни»).
- `solution` — подробное проверенное решение с ответом (для разбора после попыток/экзамена).
- `criteria` — `null` или объект авторских критериев (например `{"max_score": 2, "levels":[{"score":2,"text":"…"},{"score":1,"text":"…"},{"score":0,"text":"…"}]}`).
- `source`: для оригинальных — как выше (`kind="exam_tutor_original"`, `url=null`, `publisher="ExamTutor"`, `publication_year=2026`, `document_version="1.0"`, `label` единый). Для официальных — `kind="official_fipi"`, реальный `url` (например PDF/zip на `doc.fipi.ru`), `publisher="ФГБНУ «ФИПИ»"`, `publication_year=2027`, `document_version="Демонстрационный вариант ОГЭ 2027"`.
- **Формулы** — в LaTeX в `$...$` (inline) или `$$...$$` (display). Экранирование JSON: `\\cdot`, `\\frac{...}{...}`, `\\sqrt{...}`, `\\angle`, `\\triangle`, `\\cdot`, `\\times`, `\\le`, `\\ge`. Русские десятичные дроби в тексте можно писать как `16,12`; формулы — `16{,}12`. Не используйте HTML.
- Формулировки на русском, дружелюбные, без обращения «ты» в официальных цитатах; в авторских можно нейтрально.
- Правильный ответ и решение не должны случайно попадать в `hint_ladder`/`concept_explanation`/`statement`.

## `backend/content/rag_documents.json`

Массив метаданных документов:

```json
{
  "slug": "fipi-oge-2027-demo",
  "document_title": "Демонстрационный вариант КИМ ОГЭ 2027 по математике",
  "source": "ФГБНУ «ФИПИ»",
  "source_url": "https://doc.fipi.ru/oge/demoversii-specifikacii-kodifikatory/2027/ma_9_2027.zip",
  "document_version": "2027",
  "publication_year": 2027,
  "exam_type": "oge",
  "subject_code": "math",
  "document_kind": "official_demo",
  "license_note": "Официально опубликованный ФИПИ демонстрационный вариант; используется с указанием источника. Полные PDF в репозиторий не коммитятся.",
  "file_name": "МА-9 ОГЭ 2027_ДЕМО.pdf",
  "sha256": "<sha256 исходного PDF>"
}
```

Документы (минимум): OGE demo, OGE spec, OGE codifier, EGE profile demo, EGE profile spec, EGE profile codifier. URL для всех — архивы 2027 (для EGE допустимо указать архив и в `file_name` конкретный PDF). SHA-256 считается от извлечённого PDF.

## `backend/content/rag_chunks.jsonl`

Каждая строка JSON:

```json
{"document_slug":"fipi-oge-2027-spec","chunk_index":0,"text":"…","topic":"Структура и содержание КИМ","task_number":null}
```

- Текст — **чистые, грамотные, проверенные** фрагменты официальных документов (не сырой мусор из PDF). Допускается ручная нормализация переносов/пробелов и формулировка заголовка; смысл и числа не менять. Не включать формулы в виде разрушенного текста; для RAG достаточно текстовых положений (структура работы, время, максимальные баллы, критерии, темы кодификатора, рекомендации).
- Минимум 30–60 чанков; каждый 300–1200 символов, самодостаточный; `topic` — читаемое название темы (может быть `null`), `task_number` — целое или `null`.
- Для каждого документа минимум 3 чанка. Для демо-варианта — пояснения/инструкция/критерии, но **не** полные условия заданий с ответами (чтобы RAG не превращался в банк ответов). Если хочется включить отдельные официальные задания — только в `tasks.json` с `official_fipi` и проверенным ответом.
- RAG-база — вспомогательный контекст, не источник правильных ответов. Проверенные ответы хранятся в `tasks.json`/`task_answers`.

## `backend/content/rag_manifest.json`

```json
{
  "generated_at": "2026-12-23",
  "official_pages": [
    "https://fipi.ru/oge/demoversii-specifikacii-kodifikatory",
    "https://fipi.ru/ege/demoversii-specifikacii-kodifikatory"
  ],
  "archives": [
    {"url": "https://doc.fipi.ru/oge/demoversii-specifikacii-kodifikatory/2027/ma_9_2027.zip", "sha256": "…", "files": ["…"]}
  ],
  "notes": "…"
}
```

## Проверка контента

- `python -m scripts.validate_content` (или тест `tests/test_content.py`) должен проверять схему, уникальность slug, темы, допустимые типы, наличие 3+ подсказок, отсутствие ответа в подсказках (для чисел/строк), корректность LaTeX-ограничителей, существование `document_slug`.
- Отдельный тест (`tests/test_task_answers.py`) независимо пересчитывает/проверяет ответы хотя бы для вычислимых заданий; для геометрии/текстовых — ручная пометка в `solution` и проверка вторым агентом.
- Все официальные `source_url` начинаются с `https://doc.fipi.ru/` или `https://fipi.ru/`; хэши соответствуют реальным скачанным файлам.
