# Android extension v2 — UI smoke evidence (emulator-5556)

APK: `dist/Examtutor-debug.apk` (debug, 21 MB). Package `ru.examtutor.app`.
Backend: local Docker Compose stack on `http://127.0.0.1:8000` (extension v2, 106 paths; AI = live DeepSeek `deepseek-flash`, scripted only where configured).
Device: emulator-5556, Android 15, 1080×2400, dark theme.

## Local test data (created through the app UI; safe to reuse)

| Role | Name | Email | Password |
|---|---|---|---|
| Student | Student Ext | `ext.student.2312@example.com` | `Student12345` |
| Parent | Parent Ext | `ext.parent.2312@example.com` | `Parent12345` |

State after the smoke run:
- Student: OGE profile (target 24, exam 23.06.2027, 45 min/day), diagnostic started then exited (active/incomplete), 2 wrong attempts on `oge-practice-01`, 1 tutor session (welcome + wrong answer + hint, model `deepseek-flash`, prompt `1.0.0`), 1 mistake, AI report → ticket `ET-2026-000007`, 1 five-star review, 1 feedback idea.
- Parent: registered as `parent`, sent link request to the student, student accepted with history sharing on (then parent revoked the link at the end). Parent also did mock PRO checkout (7-day trial, price null → "Цена не настроена"), cancel and resume. Subscription history shows Pro trial; payments empty because trial applied.
- Diagnostic completed/result: NOT produced in this run (started via UI, exited to save time); result screen new fields (critical gaps/recommended order/sessions per week) are covered by compilation + domain tests only, not runtime-verified.

## Verified via UI (new APK, new backend)

1. Student registration with «Я ученик» → onboarding (exam/subject/goal) → diagnostic intro → diagnostic Q1 (adaptive, timer) → exit with confirmation.
2. Task attempt with wrong answer → attempt result: «Пока неверно», correct answer, **verification card** («Проверено по эталонному ответу · 95%», explanation, dimensions, warnings/disclaimer) → screenshot `v2-05-attempt-verification.png`.
3. AI tutor on live DeepSeek: welcome with verification, wrong answer → hint; verification details + model/prompt version + «Сообщить об ошибке». `v2-06/07`.
4. AI report: preview dialog lists **exactly** the selected assistant message, sources, model `deepseek-flash`, prompt `1.0.0`, provider, message time, task id, session id; optional description; POST `/ai-reports` → ticket `ET-2026-000007`. `v2-08`, `v2-09`.
5. «История занятий»: 3 entries (tutor + 2 attempts), type/result/period chips, search; tutor detail with chronological messages, sources, model/prompt/provider, attempts, 36 s duration, verification. `v2-10`, `v2-11`.
6. «Мои ошибки»: 1 open mistake (topic, error type, wrong count, recommendation), «Повторить задание», «Отметить исправленной». `v2-12`.
7. «Обратная связь»: ticket list includes AI report ticket; ticket detail shows linked AI context (description, answer text, sources, model/prompt, time, task/session ids) and reply/close form. `v2-13`, `v2-16`.
8. «Мои отзывы»: 5★ + text → published; list + delete action. `v2-14`.
9. «Идея»: suggestion category → feedback submitted; appears in list. `v2-15`.
10. Parent registration «Я родитель» → parent cabinet empty state with 4-tab bar (Дети / Подписка / Поддержка / Профиль). `v2-17`.
11. Parent «Добавить ребёнка» by email → pending request card with «Ждёт подтверждения ученика», cancel action. `v2-18`.
12. Student Home: prominent pending-parent banner «Parent Ext хочет видеть твой прогресс» + «Открыть». `v2-19`.
13. Student Profile «Семья и доступ»: request with history-sharing switch, Принять/Отклонить; after accepting → linked parent, history toggle, «Отозвать доступ». `v2-20b`, `v2-21`.
14. Parent Home after acceptance: child card (readiness, attempts, weak topic, last activity, unread badge), notification «Привязка подтверждена», «Прочитать все». `v2-22`.
15. Parent child detail: tabs Обзор/История/Диагностика/План/Ошибки/Отчёт. Overview with readiness, stats, weak topics, plan. `v2-23`.
16. Parent child history list + filters; tutor detail (no AI-report button for parent; info banner + «В поддержку»; full dialog/hints/attempts/sources/model versions). `v2-24`, `v2-25`.
17. Parent report (30 days): basic/extended badge, readiness, stats, weak topics (sections below fold), recommendations. `v2-26`.
18. Parent Profile: family links, history-share status, revoke with confirm dialog → link removed. `v2-27`, `v2-28`.
19. Subscription screen (parent tab; same composable as student): current plan, usage bars with reset times, plan cards with features/limits, «Цена не настроена» placeholder note, 7-day trial, mock checkout PRO → usage limits 300/20/200, Pro trial active, cancel (cancel_at_period_end) → resume, subscription history, payments empty state, restore button. `v2-29`…`v2-34`.

## Not runtime-verified (honest list)

- Full tutor cycle correct→solved and hint/explain buttons after the first hint (live AI call twice; only wrong→hint tested).
- Diagnostic completion + result screen new blocks (critical gaps, recommended topic order, sessions/week, stop reason) — no completed diagnostic in this run.
- Review deletion confirm; ticket reply send and close (UI present, not exercised); feedback/review mine after app restart.
- Student subscription standalone route from Profile (same `BillingScreen` composable as the parent tab verified in `v2-29…34`; only entry route differs).
- Revoked access denial (403 permission_denied) screen after revoke (link was revoked; parent child screen not reopened).
- Google Play provider notice (not available locally; mock path verified).
- Diagnostic 402 quota path; AI 402 quota CTA (implemented, not triggered because limits not exhausted).
- Light theme; fontScale 1.5–2.0 for new screens.
- Mistake resolve click (button visible; not tapped).

## Files

- Screenshots: `qa/android/screens/v2-*.png` (35), best set in `docs/assets/v2-*.png` (25).
- Driver helpers (test-only, read-only DB lookup for diagnostic): `qa/android/ext/ui.py`, `qa/android/ext/quiz_helper.py`.
- Raw UI dumps: `qa/android/ext/*.xml`.
- Domain unit tests: `android/domain/src/test/kotlin/ru/examtutor/domain/model/ExtensionRulesTest.kt` (16 tests; total 29 with existing RulesTest; 0 failures).
- New routes: student `history`, `history/{type}/{id}`, `mistakes`, `support`, `support/new`, `support/ticket/{id}`, `billing`; parent `parent_home`, `parent_billing`, `parent_support`, `parent_profile`, `parent/child/{studentId}`, `parent/child/{studentId}/history/{type}/{id}`.

## Known issues / notes

- Verification card: fixed after lead review — for `is_correct=false` the badge is red/error and reads «Ответ неверный · Проверено по эталонному ответу · 95%»; duplicate dimension notes and duplicated method line removed.
- Billing: free plan now shows «Бесплатно» (no placeholder note); removed duplicate «Пробный период.» text in Pro trial.
- Parent child overview shows a plan block «0 из 0» when the student has no generated plan (`plan_progress` default); cosmetic, not blocking.
- AI-report preview dedupes sources by title/url.
- No backend bugs and no DTO mismatches found in the exercised paths.
