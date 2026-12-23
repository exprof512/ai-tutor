# Architecture Decision Records — ExamTutor

ADR фиксируют значимые решения MVP и их последствия. Формат: **Контекст → Решение → Последствия → Альтернативы**; статусы: `предложено` / `принято` / `заменено` / `устарело`. Решение, реализация которого ещё не завершена, помечается «реализация в работе» — это не отчёт о готовности. Изменение ранее принятого решения — новым ADR со ссылкой на заменяемый; молчаливое расхождение кода с ADR недопустимо.

| ADR | Решение | Статус (2026-12-23) |
|---|---|---|
| [0001](0001-monorepo.md) | Монорепозиторий `exam-tutor`: backend, Android, docs, scripts, infrastructure; контракт в репозитории, сырьё/секреты — вне | принято |
| [0002](0002-fastapi-postgres-sqlalchemy-alembic.md) | FastAPI + PostgreSQL + SQLAlchemy 2 + Alembic; Pydantic-контракт, единый конверт ошибок, сервисный слой, тесты на реальном PostgreSQL | принято; реализация в работе |
| [0003](0003-ai-provider-abstraction-deepseek.md) | AI-провайдер за интерфейсом: DeepSeek через httpx (JSON-режим, ретраи, usage), scripted — только тесты/E2E; без ключа — 503, не подмена | принято; live-проверка заблокирована (нет ключа) |
| [0004](0004-rag-qdrant-fastembed.md) | RAG: Qdrant + fastembed, официальные чанки ФИПИ 2027, top-4, цитаты только из метаданных, allowlist URL, защита от prompt injection | принято; реализация в работе |
| [0005](0005-android-modules-compose-katex-webview.md) | Android: `:app/:core/:domain/:data/:feature`, Compose M3; формулы — KaTeX в offline WebView с local assets и fallback | принято; реализация в работе |
| [0006](0006-auth-jwt-argon2-refresh-rotation.md) | Auth: email+пароль, Argon2id, JWT HS256 access 60 мин, refresh 30 дней с ротацией и отзывом jti, единый ответ об ошибке входа | принято; реализация в работе |
| [0007](0007-local-dev-fallback.md) | Локальный E2E без Docker: pgserver + Qdrant local + in-memory Redis + `AI_PROVIDER=scripted`; Compose готовится, но не запущен; scripted — не production | принято; используется локально |
| [0008](0008-content-provenance-fipi-2027.md) | Происхождение контента: `official_fipi` только при дословной сверке, авторские — с явной маркировкой; sha256/URL/версия; RAG без «банка ответов» | принято; контент готовится |
| [0009](0009-readiness-without-score-forecast.md) | Готовность без прогноза балла: предварительный ориентир диагностики, gated `exam_readiness` (10 попыток / 3 темы / диагностика), `insufficient_data` без 0% и без числа | принято; API зафиксирован, UI/логика реализуются |

## Связанные документы

- Контракты: [`API.md`](../API.md), [`CONTENT.md`](../CONTENT.md), [`openapi.json`](../openapi.json) (генерируется).
- Архитектура/данные: [`ARCHITECTURE.md`](../ARCHITECTURE.md), [`DATABASE.md`](../DATABASE.md), [`AI.md`](../AI.md), [`RAG.md`](../RAG.md).
- Продукт/UX: [`PRODUCT.md`](../PRODUCT.md), [`ROADMAP.md`](../ROADMAP.md), [`USER_FLOWS.md`](../USER_FLOWS.md), [`DESIGN_SYSTEM.md`](../DESIGN_SYSTEM.md), [`SCREENS.md`](../SCREENS.md).
- Безопасность/среда: [`SECURITY.md`](../SECURITY.md), [`ENVIRONMENT.md`](../ENVIRONMENT.md), [`DEPLOYMENT.md`](../DEPLOYMENT.md), [`TESTING.md`](../TESTING.md).

## Как добавить ADR

1. Следующий номер — `NNNN-краткое-имя.md` (латиница, дефисы), не переиспользовать номера.
2. Структура: заголовок, статус/дата/контекст, **Контекст**, **Решение**, **Последствия** (положительные/отрицательные/риски/меры), **Альтернативы** (почему отклонены), **Что не входит**.
3. Ссылки на API/CONTENT/ADR; не выдавать план за факт: писать «принято/в работе/не проверено».
4. Обновить таблицу выше и, при необходимости, ROADMAP/TASKS (TASKS — зона lead).
