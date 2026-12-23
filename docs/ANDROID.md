# Android-приложение ExamTutor

Статус: MVP-сборка. Стек: Kotlin 2.0.21, Jetpack Compose, Material 3, AGP 8.7.3, Gradle 8.11.1, Hilt 2.52, Retrofit 2.11 + kotlinx.serialization, OkHttp 4.12, Coroutines, DataStore, Navigation Compose. minSdk 26, compile/target 35, JDK 17.

## 1. Модули

```text
android/
├── app/         MainActivity, AppViewModel, навигационный граф, Hilt network DI, BuildConfig API_BASE_URL
├── core/        тема (light/dark), цвета/типографика/компоненты, логотип, MathText/KaTeX WebView, MarkdownLite
├── domain/      модели/enum, AppResult/AppError, интерфейсы репозиториев, правила и форматтеры (Rules.kt)
├── data/        Retrofit API + DTO + мапперы, реализации репозиториев, TokenStore (DataStore+Keystore), SettingsStore, TokenAuthenticator
└── feature/     экраны и ViewModel: splash, auth, onboarding, home, diagnostic, plan, catalog, task, tutor, progress, profile, components, navigation
```

Зависимости направлены `feature → core/domain`, `app → feature/data/domain/core`, `data → domain`; `domain` не зависит от Android/Compose. Hilt-биндинги: `DataModule` (репозитории, TokenStorage, UserPreferencesRepository), `AppModule` (Retrofit/OkHttp/Json/AuthApi). ViewModel'и — `@HiltViewModel` + `@Inject`.

## 2. Навигация

`MainActivity` → `ExamTutorRoot` (тема из `AppViewModel.themeMode` + system) → `ExamTutorNavigation` (`NavHost`, старт `splash`).

Маршруты (`AppRoutes`): `splash`, `onboarding`, `auth`, `exam_select`, `subject_select?exam=`, `goal_setup?exam=&edit=`, `diagnostic_intro`, `diagnostic/{sessionId}`, `diagnostic_result/{sessionId}`, `home`, `plan`, `catalog`, `progress`, `profile`, `task/{taskId}`, `tutor/{sessionId}`.

- Splash: `AppViewModel.resolveStartup()` проверяет токен → `/users/me`; нет токена → `onboarding` (если ещё не пройден) или `auth`; профиль не заполнен → `exam_select`; иначе `home`.
- Онбординг-pre-auth (`OnboardingScreen`, 3 слайда) → Auth. Регистрация/вход → `exam_select` (если профиля нет) или `home`.
- Цель/предмет/экзамен → `PUT /users/me/profile` → диагностика intro → session → result → план/каталог/главная. При редактировании цели из профиля (`edit=true`) экран возвращается назад; при смене экзамена — новая диагностика.
- Корневые вкладки: `openTab()` сбрасывает стек к `home` и открывает выбранную вкладку; системный Back с вкладки → home. Bottom nav — `MainScaffold` (5 вкладок, подписи/иконки, большие шрифты → иконки).
- Тьютор открывается из `TaskScreen` после `POST /tutor/sessions` (создание сессии в ViewModel, затем навигация по id) или из Home (продолжить/последняя сессия).
- При `TokenAuthenticator` → `expiredEvents` app-shell сбрасывает стек на `auth`. Logout/удаление аккаунта → `auth`.
- Splash/Onboarding/Auth/диагностика/Task/Tutor/результат — без bottom nav.

## 3. Экраны MVP

| Экран | Файл | Основное |
|---|---|---|
| Splash | `feature/splash/SplashScreen.kt` | Бренд-анимация, градиент, ожидание target |
| Auth | `feature/auth/AuthScreen.kt` | Вход/регистрация, валидация, показ пароля, ошибки API |
| Onboarding | `feature/onboarding/OnboardingScreen.kt` | 3 слайда, пропустить/далее, сохраняет флаг |
| Экзамен | `onboarding/ExamSelectScreen.kt` | Карточки ОГЭ / ЕГЭ профиль |
| Предмет | `onboarding/SubjectSelectScreen.kt` | Математика; профиль/цели |
| Цель | `onboarding/GoalSetupScreen.kt` | Целевой балл, дата (DatePicker), минуты/день; preservation при ошибке |
| Главная | `feature/home/HomeScreen.kt` | Приветствие, готовность, CTA, слабые темы, активная диагностика, последние сессии; pull-to-refresh |
| Диагностика intro | `feature/diagnostic/DiagnosticIntroScreen.kt` | Правила, resume/restart, старт |
| Диагностика вопрос | `DiagnosticSessionScreen.kt` | Таймер, прогресс, условие KaTeX, варианты/поле, без показа правильности до конца |
| Результат | `DiagnosticResultScreen.kt` | Readiness, сильные/слабые, пробелы, CTA к плану/каталогу |
| План | `feature/plan/PlanScreen.kt` | Прогресс, rationale, элементы, рекомендации, refresh |
| Каталог | `feature/catalog/CatalogScreen.kt` | Поиск, фильтры (тема/сложность/номер/тип), пагинация, карточки |
| Задание | `feature/task/TaskScreen.kt` | Условие, источник, режимы, ответ/варианты, сдача, разбор, эталон, критерии; запуск тьютора |
| AI-тьютор | `feature/tutor/TutorScreen.kt` | Условие, история, KaTeX, источники, прогресс, шаг, попытки, подсказка/объяснение/шаг назад, статусы solved/solution_shown, 503/409/сеть |
| Прогресс | `feature/progress/ProgressScreen.kt` | Сводка, readiness (gating/basis/disclaimer), график динамики Canvas, темы, зоны роста, последние попытки, план |
| Профиль | `feature/profile/ProfileScreen.kt` | Имя/email, цель, смена темы, редактирование имени/цели/экзамена, logout, удаление аккаунта, приватность |

Полные UX-спецификации и микрокопии — [SCREENS.md](SCREENS.md); дизайн-токены — [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md). Реализация может отличаться в деталях (например, имя редактируется через диалог с полем); фактические имена маршрутов/экранов — в коде.

## 4. Сеть и сессия

- `API_BASE_URL` из BuildConfig: default `http://10.0.2.2:8000/api/v1/` (эмулятор → хост). Переопределение: `-Pexamtutor.apiBaseUrl=...`; для физического устройства — LAN IP или `adb reverse tcp:8000 tcp:8000` + `http://127.0.0.1:8000/api/v1/` (debug).
- Debug cleartext: `src/debug/res/xml/network_security_config.xml` разрешает HTTP только `10.0.2.2`, `127.0.0.1`, `localhost`, `10.0.3.2`; main/release — HTTPS-only.
- `AuthInterceptor` добавляет `Authorization` из `TokenStorage`. `TokenAuthenticator`: на 401 один раз вызывает `/auth/refresh` (отдельный plain client без interceptor/authenticator, чтобы не было циклов), сохраняет новую пару, повторяет запрос; при неудаче очищает токены и сигналит `sessionExpired`. Защита от параллельных refresh — single-flight в `TokenAuthenticator` (см. код).
- Ошибки: `AppError` (Api с code/httpStatus/serverMessage/details, Network, Timeout, Unexpected, Unauthorized) → русские сообщения `ErrorMessages`; UI показывает `AppErrorView`/`AppInlineError`, известные коды (включая `hint_limit_reached`, `explain_limit_reached`, `ai_not_configured`, `plan_not_found`, `rate_limited`) имеют понятные тексты. 401 на refresh → выход на Auth.
- Токены не логируются; OkHttp logging только DEBUG BASIC, без тел/заголовков; `allowBackup=false`.
- Таймауты OkHttp: connect 15 s, read 75 s (AI), write 30 s, call 100 s.

## 5. Формулы (KaTeX)

- `core/src/main/assets/katex/`: `katex.min.js`, `auto-render.min.js`, `katex.min.css`, шрифты (woff2/woff), офлайн.
- `MathText` (core): если в тексте есть `$…$`/`$$…$$`/`\(...\)`/`\[...\]` → WebView (`AndroidView`) с локальным HTML и auto-render; текст экранируется; тема (light/dark) передаётся в CSS; прозрачный фон; JS-мост только для динамической высоты; внешние загрузки не используются; без math — обычный `Text` (MarkdownLite упрощает разметку). Для математики в сообщениях тьютора, условии, решении, вариантах ответа используется `MathText`.
- Ограничение: WebView-рендер может иметь задержку/высоту при очень длинных формулах; KaTeX-команды ограничены поддерживаемым набором (контент проверен). Просмотр скриншотов — `docs/assets/`/`qa/android/screens/`.

## 6. Тестирование и сборка

```powershell
$env:GRADLE_USER_HOME = "D:\Github\exam-tutor\data\gradle-home"  # на этой машине; см. ENVIRONMENT
cd android
.\gradlew.bat --no-daemon --no-watch-fs assembleDebug
# APK: app\build\outputs\apk\debug\app-debug.apk
```

- Unit-тесты: `.\gradlew.bat --no-daemon --no-watch-fs testDebugUnitTest` (data/domain coverage: DTO/mappers, token authenticator, rules; см. TESTING). В этой сессии APK собран/установлен на эмулятор; см. итоговый статус в [TESTING.md](TESTING.md).
- Эмулятор: AVD `examTutor` (Android 15, x86_64). На этой машине из-за прав на `C:\Users\expro\.android` требуется `ANDROID_EMULATOR_HOME/ANDROID_USER_HOME/ANDROID_AVD_HOME`, см. ENVIRONMENT. Запуск headless: `-no-window -gpu swiftshader`; для GUI — без `-no-window`.
- Установка: `adb -s emulator-5554 install -r dist\Examtutor-debug.apk`; backend должен быть на `:8000` (см. RUNBOOK).
- Сборка на этой машине требует `--no-watch-fs` (иначе Gradle падает на native file watcher из-за ограничений песочницы) и `GRADLE_USER_HOME` во writable-пути.

## 7. Известные ограничения

- Live DeepSeek не проверялся; в локальном E2E используется `AI_PROVIDER=scripted`. При `deepseek` без ключа создание сессии тьютора вернёт 503; UI показывает сообщение.
- Нет push, deep links, offline-режима, полноценного пробного экзамена; «Экзамен» — режим одного задания (ответ + разбор). См. ROADMAP.
- Нет release-подписи/Play-сборки; debug APK.
- На эмуляторе UI проверялся на AVD 1080×2400; малые экраны/очень большие шрифты требуют отдельного прогона.
- Скриншоты/результаты UI-приёмки — в `docs/TESTING.md` и `docs/assets/` (светлая/тёмная темы, тьютор, формулы, dashboard). Если какой-то экран не удалось пройти на эмуляторе — это отмечено в отчёте, а не скрыто.
