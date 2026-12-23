# Android QA review (ручная приёмка Tech Lead)

Дата: 2026-12-23. Устройство: `emulator-5556`, AVD-копия `examTutorLead` (Android 15, API 35, 1080×2400), APK `dist/Examtutor-debug.apk` (20 028 009 байт; сборка 1м48с). Независимый android-qa субагент не завершился из-за лимита квоты провайдера; ниже — фактическая ручная проверка через adb/uiautomator + скриншоты. Подробный сценарий — [TESTING.md](TESTING.md) §4.

## Итог

- **P0:** не обнаружено.
- **P1:** не обнаружено в проверенном сценарии.
- **P2/P3:** найдены и исправлены по ходу (см. таблицу); часть косметических правок внесена после снятия скриншотов и не перепроверялась на устройстве.
- Пройдено: onboarding, регистрация, выбор ОГЭ/математики, цель/дата/время, диагностика 10 вопросов, результат, план, каталог, задание с KaTeX, тьютор (welcome → неверный ответ → hint → explain → rewind → верный ответ/solved), прогресс, профиль, переключение light/dark, home dark, сохранение сессии после перезапуска приложения.

## Находки

| ID | Severity | Область | Описание | Доказательство | Статус |
|---|---|---|---|---|---|
| A-01 | P1 (блокер сборки) | Gradle | Исходные экраны не компилировались: `union`, `sp`, `Radii`, `FullScreenLoading`, smart-cast, `containerColor` у DatePickerDialog, `vm` вне scope, opt-in FlowRow | вывод Gradle build2/build5 | fixed: сборка BUILD SUCCESSFUL |
| A-02 | P1 (блокер сборки) | Hilt | Новые ViewModel без `javax.inject.Inject` → KSP error | KSP сообщения | fixed |
| A-03 | P1 (блокер сборки) | Signing | `validateSigningDebug` → AccessDenied `C:\Users\expro\.android\debug.keystore.lock` | Gradle build5 | fixed: проектный `android/debug.keystore` + signingConfig |
| A-04 | P1 (функц.) | Network debug | Main network_security_config запрещал cleartext → приложение не могло достучаться до `10.0.2.2:8000` | конфиг/код | fixed: debug-only override для 10.0.2.2/localhost/10.0.3.2; release остаётся HTTPS-only |
| A-05 | P1 (функц.) | Навигация | MainActivity был placeholder, отсутствовали Task/Tutor/Progress/Profile и NavHost | код | fixed: реализованы экраны/VM + граф навигации; проверено на устройстве |
| A-06 | P2 (UX/педагогика) | Диагностика | При 10/10 result показывал «сильные темы: не выявлены, зоны роста: не выявлены» из-за порога 0.75 | скриншот `docs/assets/04-diagnostic-result.png`, response | fixed в backend (`strengths` fallback ≥0.6); pytest 137 passed; в запущенном процессе/скриншоте не перепроверено |
| A-07 | P3 (косметика) | Тьютор | Scripted-провайдер: «Верно! Верно! Ответ совпадает…» | скриншот `10-tutor-solved.png` | fixed в `scripted.py`; pytest 137 passed; скриншот до правки |
| A-08 | P3 (UX) | Тьютор | В сообщении несколько источников одного документа (4 строки, дубли кодификатора) | `08/09-tutor-*.png` | fixed: UI дедуплицирует по документу, ≤3; финальный APK пересобран/установлен |
| A-09 | P3 (текст) | Прогресс | «2 попыток», «темы: 7 из 3» | `11-progress.png` | fixed: плюрализация, «7 (минимум 3)»; финальная пересборка |
| A-10 | P3 (UX) | Профиль | Кнопки «Изменить цель»/«Сменить экзамен» переносятся на 2 строки на 1080px | `12-profile-light.png` | accepted (читаемо, touch targets достаточны) |

## Проверенное покрытие экранов

Splash ✓, Onboarding ✓, Auth/Register ✓, ExamSelect ✓, SubjectSelect ✓, GoalSetup ✓, DiagnosticIntro ✓, DiagnosticSession ✓, DiagnosticResult ✓, Home ✓, Plan ✓, Catalog ✓, Task ✓, Tutor ✓, Progress ✓, Profile ✓. Не проверены на устройстве: экзаменационный режим TaskScreen, logout/удаление из Profile, редактирование имени/цели, обработка 503 в UI, process death/поворот.

## Сильные стороны

- Визуал современный, светлая/тёмная темы консистентны; читаемость и контраст хорошие (скриншоты).
- KaTeX-формулы реально рендерятся в условии, диагностике и тьюторе, включая дроби/степени/корни.
- Поток тьютора понятен: прогресс, шаг, помощь, попытки, подсказки, объяснение, rewind, статусы; эталон не показан до решения; источники открываются по нажатию.
- Readiness честно заблокирован до порога: «Пока недостаточно данных… Нужно ещё 8 попыток», disclaimer виден.
- Сохранение сессии и тёмной темы после перезапуска приложения работает.

## Ограничения проверки

- Один эмулятор/разрешение; не проверялись малые экраны, landscape, большой шрифт, TalkBack, физическое устройство.
- Скриншоты сделаны до последней косметической пересборки (A-06/A-07/A-08/A-09); финальный APK установлен и запущен, home dark проверен.
- Автотесты Android: 13 domain unit-тестов; UI-автотестов/Compose instrumentation нет.
