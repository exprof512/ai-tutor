# Architecture Decision Records — ExamTutor

ADR фиксируют значимые решения MVP и их последствия. Формат: **Контекст → Решение → Последствия → Альтернативы**; статусы: `предложено` / `принято` / `заменено` / `устарело`. Решение, реализация которого ещё не завершена, помечается «реализация в работе» — это не отчёт о готовности. Изменение ранее принятого решения — новым ADR со ссылкой на заменяемый; молчаливое расхождение кода с ADR недопустимо.

| ADR | Решение | Статус (2026-12-23) |
|---|---|---|
| [0001](0001-monorepo.md) | Монорепозиторий `exam-tutor`: backend, Android, docs, scripts, infrastructure; контракт в репозитории, сырьё/секреты — вне | принято |
| [0002](0002-fastapi-postgres-sqlalchemy-alembic.md) | FastAPI + PostgreSQL + SQLAlchemy 2 + Alembic; Pydantic-контракт, единый конверт ошибок, сервисный слой, тесты на реальном PostgreSQL | принято; MVP реализован; v2 — миграция `0002` |
| [0003](0003-ai-provider-abstraction-deepseek.md) | AI-провайдер за интерфейсом: DeepSeek через httpx (JSON-режим, ретраи, usage), scripted — только тесты/E2E; без ключа — 503, не подмена | принято; MVP реализован; live smoke DeepSeek выполнен 2026-12-23, полный live E2E — в работе |
| [0004](0004-rag-qdrant-fastembed.md) | RAG: Qdrant + fastembed, официальные чанки ФИПИ 2027, top-4, цитаты только из метаданных, allowlist URL, защита от prompt injection | принято; MVP реализован |
| [0005](0005-android-modules-compose-katex-webview.md) | Android: `:app/:core/:domain/:data/:feature`, Compose M3; формулы — KaTeX в offline WebView с local assets и fallback | принято; MVP реализован; Android v2 — в работе |
| [0006](0006-auth-jwt-argon2-refresh-rotation.md) | Auth: email+пароль, Argon2id, JWT HS256 access 60 мин, refresh 30 дней с ротацией и отзывом jti, единый ответ об ошибке входа | принято; MVP реализован; роли/семья — v2 |
| [0007](0007-local-dev-fallback.md) | Локальный E2E без Docker: pgserver + Qdrant local + in-memory Redis + `AI_PROVIDER=scripted`; Compose готовится, но не запущен; scripted — не production | принято; используется локально; Docker установлен, compose v2 — финальная проверка |
| [0008](0008-content-provenance-fipi-2027.md) | Происхождение контента: `official_fipi` только при дословной сверке, авторские — с явной маркировкой; sha256/URL/версия; RAG без «банка ответов» | принято; контент MVP готов; v2 — `oge-quadratic-roots` |
| [0009](0009-readiness-without-score-forecast.md) | Готовность без прогноза балла: предварительный ориентир диагностики, gated `exam_readiness` (10 попыток / 3 темы / диагностика), `insufficient_data` без 0% и без числа | принято; MVP реализован; v2 сохраняет запрет прогноза балла |
| [0010](0010-family-privacy.md) | Семейный доступ: привязка «запрос родителя → явное подтверждение ученика», версионируемые согласия, гранулярные разрешения, немедленный отзыв, 404 для чужих, минимизация ПДн; юридическая экспертиза — 1.2 | принято; реализация в работе |
| [0011](0011-subscriptions-entitlements.md) | Тарифы FREE/PRO/FAMILY как данные; effective plan = максимум по рангу своей подписки и подписок родителей; квоты `402`; `PaymentProvider` (mock / Google Play / manual), серверная проверка, RTDN с идемпотентностью; цены — placeholder | принято; реализация в работе; реальный Play — 1.2 |
| [0012](0012-adaptive-diagnostics.md) | Диагностика на графе навыков: Elo-ability + Bayesian mastery (slip/guess), адаптивный выбор, early stop 8/0.78/6, critical gaps; без полной IRT и без прогноза балла | принято; реализация в работе |
| [0013](0013-verification-engine.md) | Verification Engine: 5 уровней (эталон → SymPy → правила → независимый AI → эксперт), три оси результата, конфликты → manual review, quality events; «100% проверено» запрещено | принято; реализация в работе |
| [0014](0014-admin-support.md) | Админ-плоскость: `admin_users` + отдельный JWT, SPA `/admin`, тикеты/отзывы/фидбек/AI-жалобы/quality events, ручная верификация, аудит; RBAC-детализация — долг 1.2 | принято; реализация в работе |

## Связанные документы

- Контракты: [`API.md`](../API.md), [`EXTENSION_SPEC.md`](../EXTENSION_SPEC.md), [`CONTENT.md`](../CONTENT.md), [`openapi.json`](../openapi.json) (генерируется).
- Архитектура/данные: [`ARCHITECTURE.md`](../ARCHITECTURE.md), [`DATABASE.md`](../DATABASE.md), [`AI.md`](../AI.md), [`RAG.md`](../RAG.md).
- Продукт/UX: [`PRODUCT.md`](../PRODUCT.md), [`ROADMAP.md`](../ROADMAP.md), [`MASTER_PROMPT_V2.md`](../MASTER_PROMPT_V2.md), [`RELEASE_PLAN.md`](../RELEASE_PLAN.md), [`USER_FLOWS.md`](../USER_FLOWS.md), [`DESIGN_SYSTEM.md`](../DESIGN_SYSTEM.md), [`SCREENS.md`](../SCREENS.md).
- Расширение v2: [`FAMILY_PRIVACY.md`](../FAMILY_PRIVACY.md), [`BILLING.md`](../BILLING.md), [`ECONOMICS.md`](../ECONOMICS.md), [`DIAGNOSTIC.md`](../DIAGNOSTIC.md), [`VERIFICATION.md`](../VERIFICATION.md), [`FEEDBACK_SUPPORT.md`](../FEEDBACK_SUPPORT.md), [`ADMIN_PANEL.md`](../ADMIN_PANEL.md).
- Безопасность/среда: [`SECURITY.md`](../SECURITY.md), [`ENVIRONMENT.md`](../ENVIRONMENT.md), [`DEPLOYMENT.md`](../DEPLOYMENT.md), [`TESTING.md`](../TESTING.md).

## Как добавить ADR

1. Следующий номер — `NNNN-краткое-имя.md` (латиница, дефисы), не переиспользовать номера.
2. Структура: заголовок, статус/дата/контекст, **Контекст**, **Решение**, **Последствия** (положительные/отрицательные/риски/меры), **Альтернативы** (почему отклонены), **Что не входит**.
3. Ссылки на API/CONTENT/ADR; не выдавать план за факт: писать «принято/в работе/не проверено».
4. Обновить таблицу выше и, при необходимости, ROADMAP/TASKS (TASKS — зона lead).
