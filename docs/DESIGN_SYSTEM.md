# ExamTutor — дизайн-система

Статус: **дизайн-контракт для MVP**, зафиксирован 2026-12-23. Документ описывает целевое состояние визуального языка и компонентов; фактическая реализация в `android/` на момент фиксации находится в работе. Источник истины по поведению и данным — [`API.md`](API.md), по экранам — [`SCREENS.md`](SCREENS.md), по безопасности — [`SECURITY.md`](SECURITY.md). Если код расходится с документом, расхождение нужно либо исправить, либо осознанно зафиксировать в ADR; молчаливое расхождение недопустимо.

Платформа MVP: **Android, телефон, портрет**, Jetpack Compose + Material 3. Токены названы так, чтобы их можно было перенести в `:core` без переименований. Всё, что помечено «требование», обязательно к проверке на UI-QA.

---

## 1. Бренд

### 1.1 Позиционирование

**ExamTutor** — AI-репетитор по математике для подготовки к ОГЭ и ЕГЭ (профиль). Начинаем с математики; первый экзаменационный набор — ОГЭ и ЕГЭ профиль 2027 по официальным демоверсиям/спецификациям/кодификаторам ФИПИ.

Обещание продукта: **«Не ответ, а умение решать»**. ExamTutor не выдаёт готовое решение по первому запросу, а ведёт ученика к нему: наводящий вопрос → попытка → подсказка → разбор. Ценность — в изменении собственного способа думать, а не в готовом ответе и не в «прогнозе балла».

Короткое описание для стора/экрана «О приложении»:

> ExamTutor — AI-репетитор по математике для ОГЭ и ЕГЭ. Диагностика, личный план и тьютор, который задаёт вопросы и объясняет шаги. Ответы тьютора могут содержать ошибки — проверяй разбор. Мы не прогнозируем экзаменационный балл.

### 1.2 Характер бренда

| Мы — | Мы не — |
|---|---|
| Спокойный старший наставник, который рядом и не решает за тебя | Строгий учитель, который оценивает и стыдит |
| Равный разговор с подростком 14–18 лет, без сюсюканья и сленга | «Школьный дневник», «электронный журнал», канцелярит |
| Честный о границах: AI может ошибаться, балл не обещаем | Продавец «гарантированных 100 баллов» и «секретных методик» |
| Практичный: конкретный шаг, формула, следующий вопрос | Мотивационный коуч с плакатами и давлением |
| Тёплый и человечный, но не изображающий человека | «Я твой друг-робот», эмодзи-спам, инфантильность |

Визуально: **тёплая бумага, чернила, индиго, мята и тёплый акцент**. Ощущение — чистый рабочий стол для математики, а не игровая витрина. Никаких «достижений», конфетти за каждый клик, рейтингов и соревнований в MVP.

### 1.3 Логотип и знак

- **Идея знака «Маршрут».** В скруглённом квадрате (радиус ≈ 22% стороны) — ломаная из трёх восходящих отрезков с узлами; последний узел — четырёхлучевая искра. Читается одновременно как маршрут «шаг за шагом» и как график роста. Смысл: «не ответ, а путь к умению».
- **Цвета знака:** фон — `primary` (#4A42D4 в light; в dark-варианте — `primaryContainer` #3A33B0), линия и узлы — белый/`onPrimary`; искра — `accent` (в dark — `accent` #FFB27A). Монохромная версия — один цвет. Тёмная тема использует отдельную версию знака, не инверсию через фильтр.
- **Wordmark:** «ExamTutor», латиница, weight 700, tracking −0.5sp. В русском тексте — «ExamTutor» без перевода и склонения в кавычках не требуется.
- **Tagline:** «Не ответ, а умение решать». Слоган-подпись: «AI-репетитор по математике для ОГЭ и ЕГЭ».
- **Иконка приложения:** adaptive icon, foreground — знак «Маршрут», background — `primary`; monochrome-слой для themed icons. Без текста и без мелких деталей: знак должен читаться на 48dp.
- **Охранное поле:** не менее 25% высоты знака со всех сторон. Минимальный размер знака — 24dp (в интерфейсе), 48dp (иконка приложения).
- **Запрещено:** использовать как знак `∑`, `√`, `π`, сову, робота-учителя, портфель, школьную доску; добавлять градиенты, тени и обводки; наклонять/растягивать; ставить знак на пёстрый фон.

### 1.4 Визуальный язык

- **Плоско и слоями, не «стеклянно».** Глубина — за счёт тональных поверхностей (`bg` → `surface` → `surfaceVariant` → `surfaceHigh`) и тонких границ `outlineVariant`. Тяжёлые тени и неон запрещены.
- **Один акцент действия на экран.** Primary-кнопка одна на смысловой блок; остальные действия — secondary/text. Индиго = действие и выбранное состояние; мята = прогресс/обучение; тёплый акцент = цель, серия, зона роста, внимание (не ошибка).
- **Воздух важнее украшений.** 16dp полей экрана, 24dp между секциями. Иллюстрации — геометрические, 1–2 на пустые состояния, не на каждом экране.
- **Текст — главный носитель.** Формулы рендерятся KaTeX (раздел 9), математика не заменяется картинками.
- **Без эмодзи в системных сообщениях и CTA.** Эмодзи зависят от шрифта и удешевляют тон; допустимы только в пользовательских сообщениях (тьютор их не генерирует) и в иллюстрациях.

---

## 2. Цвет

### 2.1 Принципы

1. Семантические роли важнее конкретных HEX: в коде используются токены, не «зелёный для верного».
2. Light — тёплая «бумажная» тема; dark — глубокий графит (не чёрный) с приглушёнными поверхностями. Тёмная тема — не механическая инверсия.
3. **Dynamic color не используется** (Material You): бренд и контраст должны быть предсказуемы на всех устройствах. Тема выбирается пользователем: «Системная» / «Светлая» / «Тёмная», хранится локально в DataStore.
4. Контраст проверен для WCAG 2.1 AA: обычный текст ≥ 4.5:1, крупный (≥ 18sp regular или ≥ 14sp bold) и элементы управления/границы ≥ 3:1. Disabled-состояния исключены из требований WCAG, но у нас всё равно ≥ 3.9:1.
5. Статус никогда не передаётся только цветом: всегда есть иконка/форма/текст (см. раздел 8.5).

### 2.2 Токены

#### Light

| Токен | HEX | Где используется |
|---|---|---|
| `bg` | `#FAF8F3` | Фон экрана (тёплая бумага) |
| `surface` | `#FFFFFF` | Карточки, листы, поля ввода, bottom sheet |
| `surfaceVariant` | `#F2EFE7` | Чипы, второстепенные плашки, пузырь тьютора, skeleton |
| `surfaceHigh` | `#E9E5DA` | Нажатые/приподнятые поверхности, заливка solution-блока, disabled-контейнер |
| `onSurface` | `#1B1A17` | Основной текст, формулы, заголовки |
| `onSurfaceVariant` | `#524E47` | Вторичный текст, подписи, невыбранные иконки |
| `muted` | `#6F6A61` | Третичный текст: мета, счётчики, подсказки (не на `bg` мельче 14sp — см. 2.3) |
| `outline` | `#807A70` | Границы полей, разделители-акценты, focus-обводка вторичных элементов |
| `outlineVariant` | `#DDD8CC` | Декоративные разделители, обводки карточек, треки |
| `primary` | `#4A42D4` | Primary-кнопки, ссылки, выбранная вкладка, фокус, графики |
| `onPrimary` | `#FFFFFF` | Текст на `primary` |
| `primaryContainer` | `#E8E6FF` | Выбранные чипы, пузырь пользователя, плашка «ты» |
| `onPrimaryContainer` | `#211A78` | Текст на `primaryContainer` |
| `secondary` | `#0C7A66` | Мята: прогресс обучения, иконки тьютора, акценты «в процессе» |
| `onSecondary` | `#FFFFFF` | Текст на `secondary` |
| `secondaryContainer` | `#D7F3EC` | Плашки «Обучение», «Практика», прогресс-чипы |
| `onSecondaryContainer` | `#063D34` | Текст на `secondaryContainer` |
| `accent` | `#B4490F` | Тёплый акцент: цель, серия, зона роста, «внимание» таймера, readiness low |
| `onAccent` | `#FFFFFF` | Текст на `accent` |
| `accentContainer` | `#FFE8D6` | Плашка зоны роста, подсветка цели |
| `onAccentContainer` | `#4F1D00` | Текст на `accentContainer` |
| `success` | `#0A7A50` | Верный ответ, тема `strong`, readiness high |
| `onSuccess` | `#FFFFFF` | Текст на `success` |
| `successContainer` | `#DBF5E9` | Плашка «Верно», strong-чип |
| `onSuccessContainer` | `#043D27` | Текст на `successContainer` |
| `warning` | `#8A5B00` | Таймер ≤ 60 c, предупреждения |
| `onWarning` | `#FFFFFF` | Текст на `warning` |
| `warningContainer` | `#FFF1CF` | Плашка предупреждения |
| `onWarningContainer` | `#3A2700` | Текст на `warningContainer` |
| `error` | `#BF2436` | Ошибки, неверный ответ, деструктивные действия |
| `onError` | `#FFFFFF` | Текст на `error` |
| `errorContainer` | `#FFE3E6` | Плашка ошибки, inline-error |
| `onErrorContainer` | `#5C0A14` | Текст на `errorContainer` |
| `disabledContainer` | `#E9E5DA` | Фон disabled-кнопок/полей |
| `onDisabled` | `#6F6A61` | Текст/иконки disabled |
| `scrim` | `#1B1A17` 40% | Затемнение под диалогом/шитом |

#### Dark

| Токен | HEX | Где используется |
|---|---|---|
| `bg` | `#0B0D12` | Фон экрана |
| `surface` | `#13161D` | Карточки, листы, поля |
| `surfaceVariant` | `#1C2029` | Чипы, второстепенные плашки, пузырь тьютора |
| `surfaceHigh` | `#262B36` | Приподнятые поверхности, solution-блок, disabled-контейнер |
| `onSurface` | `#F1EFE9` | Основной текст |
| `onSurfaceVariant` | `#B8B5AD` | Вторичный текст |
| `muted` | `#8F8C84` | Третичный текст |
| `outline` | `#8A867D` | Границы, акценты |
| `outlineVariant` | `#343842` | Декоративные разделители, треки |
| `primary` | `#B8B2FF` | Кнопки, ссылки, выбранное, фокус |
| `onPrimary` | `#1A1560` | Текст на `primary` |
| `primaryContainer` | `#3A33B0` | Выбранные чипы, пузырь пользователя |
| `onPrimaryContainer` | `#E7E5FF` | Текст на `primaryContainer` |
| `secondary` | `#6FDDC8` | Мята |
| `onSecondary` | `#00382F` | Текст на `secondary` |
| `secondaryContainer` | `#0F4A41` | Плашки обучения/практики |
| `onSecondaryContainer` | `#BDF5EB` | Текст на `secondaryContainer` |
| `accent` | `#FFB27A` | Тёплый акцент |
| `onAccent` | `#4A1E00` | Текст на `accent` |
| `accentContainer` | `#5B2D0B` | Плашка зоны роста |
| `onAccentContainer` | `#FFE0C7` | Текст на `accentContainer` |
| `success` | `#61D8A8` | Верно, strong, readiness high |
| `onSuccess` | `#003824` | Текст на `success` |
| `successContainer` | `#0E4B35` | Плашка «Верно» |
| `onSuccessContainer` | `#B9F4DA` | Текст на `successContainer` |
| `warning` | `#F2C45C` | Таймер ≤ 60 c, предупреждения |
| `onWarning` | `#3D2B00` | Текст на `warning` |
| `warningContainer` | `#4C3606` | Плашка предупреждения |
| `onWarningContainer` | `#FFE7AA` | Текст на `warningContainer` |
| `error` | `#FFB3B8` | Ошибки, неверный ответ |
| `onError` | `#5F0A16` | Текст на `error` |
| `errorContainer` | `#6B1220` | Плашка ошибки |
| `onErrorContainer` | `#FFDADC` | Текст на `errorContainer` |
| `disabledContainer` | `#262B36` | Фон disabled |
| `onDisabled` | `#8A867D` | Текст/иконки disabled |
| `scrim` | `#000000` 60% | Затемнение |

### 2.3 Проверенная контрастность

Расчёт: WCAG 2.1, относительная яркость sRGB, отношение (L1 + 0.05) / (L2 + 0.05). Значения округлены до сотых; проверено 2026-12-23. Порог для обычного текста — 4.5:1, для крупного текста и элементов управления — 3:1.

**Light**

| Пара (текст/элемент на фоне) | Ratio | Вывод |
|---|---:|---|
| `onSurface` на `surface` / `bg` | 17.40 / 16.40 | AA, AAA |
| `onSurfaceVariant` на `surface` / `bg` / `surfaceVariant` | 8.27 / 7.79 / 7.20 | AA |
| `muted` на `surface` / `bg` / `surfaceVariant` | 5.37 / 5.06 / 4.67 | AA (на `bg` — только 14sp+; для мелкого текста на `bg` использовать `onSurfaceVariant`) |
| `primary` на `surface` / `bg` / `surfaceVariant` | 6.95 / 6.55 / 6.05 | AA |
| `onPrimary` на `primary` | 6.95 | AA |
| `onPrimaryContainer` на `primaryContainer` | 11.59 | AAA |
| `secondary` на `surface` | 5.26 | AA |
| `onSecondary` на `secondary` | 5.26 | AA |
| `onSecondaryContainer` на `secondaryContainer` | 10.39 | AAA |
| `accent` на `surface` | 5.38 | AA |
| `onAccent` на `accent` | 5.38 | AA |
| `onAccentContainer` на `accentContainer` | 11.78 | AAA |
| `success` на `surface` | 5.37 | AA |
| `onSuccess` на `success` | 5.37 | AA |
| `onSuccessContainer` на `successContainer` | 10.72 | AAA |
| `warning` на `surface` | 5.87 | AA |
| `onWarningContainer` на `warningContainer` | 12.74 | AAA |
| `error` на `surface` | 5.96 | AA |
| `onError` на `error` | 5.96 | AA |
| `onErrorContainer` на `errorContainer` | 11.52 | AAA |
| `outline` на `surface` / `bg` / `surfaceVariant` | 4.25 / 4.01 / 3.70 | ≥3:1 — границы и UI-элементы |
| `onDisabled` на `disabledContainer` | 4.27 | достаточно для disabled |

Исключения: `secondary` на `secondaryContainer` = **4.49:1** — не использовать как текст (чуть ниже 4.5); для текста на `secondaryContainer` только `onSecondaryContainer` (10.39). `outlineVariant` (1.37–1.5:1) — только декоративные разделители и треки, не несущие смысла границы.

**Dark**

| Пара | Ratio | Вывод |
|---|---:|---|
| `onSurface` на `surface` / `bg` | 15.74 / 16.90 | AA, AAA |
| `onSurfaceVariant` на `surface` / `bg` / `surfaceVariant` / `surfaceHigh` | 8.84 / 9.49 / 7.96 / 6.92 | AA |
| `muted` на `surface` / `bg` / `surfaceVariant` | 5.39 / 5.79 / 4.85 | AA |
| `primary` на `surface` / `bg` / `surfaceVariant` | 9.35 / 10.04 / 8.42 | AA, AAA |
| `onPrimary` на `primary` | 8.22 | AAA |
| `onPrimaryContainer` на `primaryContainer` | 7.48 | AAA |
| `secondary` на `surface` | 11.08 | AAA |
| `onSecondary` на `secondary` | 8.00 | AAA |
| `onSecondaryContainer` на `secondaryContainer` | 8.39 | AAA |
| `accent` на `surface` | 10.26 | AAA |
| `onAccent` на `accent` | 8.06 | AAA |
| `onAccentContainer` на `accentContainer` | 9.17 | AAA |
| `success` на `surface` | 10.25 | AAA |
| `onSuccess` на `success` | 7.48 | AAA |
| `onSuccessContainer` на `successContainer` | 8.19 | AAA |
| `warning` на `surface` | 11.06 | AAA |
| `onWarning` на `warning` | 8.31 | AAA |
| `onWarningContainer` на `warningContainer` | 9.39 | AAA |
| `error` на `surface` | 10.68 | AAA |
| `onError` на `error` | 8.04 | AAA |
| `onErrorContainer` на `errorContainer` | 9.42 | AAA |
| `outline` на `surface` / `bg` / `surfaceVariant` / `surfaceHigh` | 4.99 / 5.36 / 4.49 / 3.91 | ≥3:1 — границы и UI |
| `onDisabled` на `disabledContainer` | 3.91 | приемлемо для disabled |

Не использовать `primary` как текст на `primaryContainer` в dark (4.76 — формально проходит, но семантически там `onPrimaryContainer`).

### 2.4 Семантические статусы

| Смысл | Текст/иконка | Плашка | Подпись (не только цвет) |
|---|---|---|---|
| strong / high | `success` | `successContainer` | «Уверенно», «Высокая готовность» |
| developing / medium | `primary` (в light; в dark — `primary`) | `primaryContainer` | «В процессе», «Средняя готовность» |
| weak / low | `accent` | `accentContainer` | «Нужно повторить», «Пока рано оценивать» |
| not_assessed | `muted` | `surfaceVariant` | «Ещё не проверяли» |
| correct | `success` + иконка check | `successContainer` | «Верно» |
| incorrect | `error` + иконка close | `errorContainer` | «Пока не верно» |
| hint | `secondary` + иконка lightbulb | `secondaryContainer` | «Подсказка» |
| explanation | `primary` + иконка school | `primaryContainer` | «Объяснение» |
| solution | `accent` + иконка list | `accentContainer` | «Разбор решения» |
| source | `onSurfaceVariant` + иконка doc | `surfaceVariant` | «Источник» / название документа |

Важно: **weak/low — это не `error`**. Ошибка (красный) зарезервирована для неверного ответа, сбоев и деструктивных действий. Зона роста — тёплый акцент; это приглашение, а не приговор. Красный на учебных статусах запрещён.

### 2.5 Цвета графиков

- Столбцы точности (`dynamics`): `primary`; трек — `outlineVariant`; подписи осей — `muted`.
- Полосы mastery: цвет по статусу темы (см. 2.4), трек — `outlineVariant`.
- Readiness-кольцо/полоса: `accent` (low), `primary` (medium), `success` (high); при `insufficient_data` — `outline`-пунктир/`surfaceVariant`-трек, **без числа и без «0%»**.
- График всегда сопровождается текстовым резюме и доступным описанием (см. 8.3); цвет не единственный канал.

### 2.6 Маппинг в Compose

`MaterialTheme.colorScheme` (M3): `background→bg`, `onBackground→onSurface`, `surface→surface`, `onSurface→onSurface`, `surfaceVariant→surfaceVariant`, `onSurfaceVariant→onSurfaceVariant`, `primary→primary`, `onPrimary→onPrimary`, `primaryContainer→primaryContainer`, `onPrimaryContainer→onPrimaryContainer`, `secondary/secondaryContainer/...` — одноимённо, `tertiary*` → `accent*`, `error*` → `error*`, `outline→outline`, `outlineVariant→outlineVariant`, `surfaceContainer*` → `surfaceVariant`/`surfaceHigh` (для карточек/шитов — `surface`/`surfaceHigh`), `inverseSurface→onSurface`, `inverseOnSurface→surface`, `inversePrimary→primaryContainer`, `scrim→scrim`. Отдельные токены (`success*`, `warning*`, `muted`, `onDisabled`, `disabledContainer`, `surfaceHigh`) положить в собственный `ExamColors` и отдавать через `CompositionLocal` (`ExamTheme.colors`): в M3 нет success/warning, а подменять их `tertiary`/`error` нельзя.

Файлы (рекомендуемые, имена не обязательны): `core/designsystem/theme/Color.kt`, `Theme.kt`, `Type.kt`, `Shape.kt`, `ExamColors.kt`, `Motion.kt`, `Dimens.kt`. В `:core` не должно быть бизнес-логики; тема не зависит от `:data`.

---

## 3. Типографика

### 3.1 Семейство

- **База — системный Roboto** (`FontFamily.SansSerif`), без встраивания шрифтов. Это осознанный выбор: меньший APK, корректная кириллица и лучшее поведение при системном масштабе. **Manrope/Inter не обязательны**; если команда решит встроить Manrope для заголовков, это должны быть только weight 600/700 с fallback на системный и проверкой кириллицы/масштаба, а базовый текст остаётся системным. Дизайн не должен «рассыпаться» без Manrope.
- Цифры в статистике, таймере, счётчиках — с табличными цифрами (`fontFeatureSettings = "tnum"`), чтобы значения не «прыгали».
- Формулы — KaTeX (раздел 9), не системный шрифт.

### 3.2 Шкала

| Токен | Размер / line-height | Вес | Tracking | Применение |
|---|---|---|---|---|
| `displayLarge` | 36sp / 44sp | 700 | −0.6sp | Splash, крупные хиро-заголовки (не более 1 строки смысла) |
| `displayMedium` | 32sp / 40sp | 700 | −0.4sp | Крупное число готовности, «100%» в результате, крупные акценты |
| `headlineSmall` | 24sp / 32sp | 700 | −0.2sp | Заголовок результата диагностики/попытки, экран удаления |
| `titleLarge` | 20sp / 28sp | 600 | 0 | Заголовок TopBar, заголовок диалога |
| `titleMedium` | 18sp / 24sp | 600 | 0 | Заголовок секции/карточки, вопрос тьютора в пузыре |
| `bodyLarge` | 16sp / 24sp | 400 | 0 | Условие задания, основной текст, сообщения тьютора, поле ввода |
| `bodyMedium` | 14sp / 20sp | 400 | 0 | Описания, пояснения, вторичный текст, текст в диалогах |
| `labelLarge` | 14sp / 20sp | 600 | 0 | Кнопки, чипы, вкладки, пункты bottom sheet |
| `labelMedium` | 12sp / 16sp | 500 | 0.1sp | Мета: номер задания, сложность, счётчики, бейджи |
| `labelSmall` | 11sp / 16sp | 600 | 0.5sp | Overline-секции (uppercase), не для длинного текста |
| `statNumber` | 28sp / 32sp | 700 | −0.2sp, tnum | Значение в `StatTile` |
| `timer` | 20sp / 24sp | 700 | 0.2sp, tnum | `ExamTimer` |

Кнопки — `labelLarge` (16sp/20sp 600 для крупных CTA — допустимо использовать `button` = 16/20/600; главное — единообразие: Primary/Secondary 16sp, компактные TextButton 14sp). Чат: сообщения тьютора и пользователя — `bodyLarge`.

### 3.3 Правила

- Заголовок экрана — одна строка с ellipsis; длинный заголовок не переносится в TopBar (суть — в подзаголовке/теле).
- Длина строки — 45–75 знаков; на телефоне текст занимает всю ширину минус поля; не центрировать длинные абзацы.
- Не использовать прописные буквы для целых фраз (кроме overline и аббревиатур ОГЭ/ЕГЭ/ФИПИ).
- Числа и единицы: «45 мин», «3 из 10», «54%» — с неразрывным пробелом перед единицей/знаком процента (`54 %` не пишем; пишем `54%`). Диапазоны — через en dash: «14–18 лет».
- Не использовать `fontWeight` ниже 400 для текста; не делать текст серым на сером.
- Не дублировать заголовок экрана и заголовок первой карточки.
- Ошибки и подсказки — `bodyMedium`; ошибка поля — `labelMedium`/`bodyMedium` под полем, не только красная рамка.

### 3.4 Масштаб шрифта до 200%

Требование: интерфейс остаётся читаемым и функциональным при системном `fontScale = 2.0` (и при 1.3–1.5 как основном сценарии).

- Все размеры — в `sp`; никаких фиксированных `height` у текстовых контейнеров; кнопки, чипы, строки списков растут по контенту (`heightIn(min = 48.dp)`), текст переносится.
- `Row` с иконкой и текстом не должен обрезать текст: текст `Modifier.weight(1f)`, иконка фиксированная; при нехватке — перенос через `FlowRow`.
- Чипы-фильтры — `FlowRow`, не горизонтальная лента с обрезанием; горизонтальные ленты (`LazyRow`) допустимы только для чипов с явным `contentDescription` и без обрезания текста.
- TopBar: заголовок `maxLines = 1`, ellipsis; при 200% допускается уменьшение количества действий (в overflow-меню), но не обрезание названия экрана без возможности узнать полное (TalkBack читает полное).
- BottomNav: 5 коротких подписей; при `fontScale >= 1.5` переходим на режим «иконка + полное имя в contentDescription» (подпись выбранной вкладки можно оставить), чтобы не было обрезанных слов; на экранах верхний заголовок дублирует контекст. Это требование к `BottomNav`.
- Таймер: цифры не обрезать; контейнер растягивается; при 200% `timer` может перейти на 18sp? Нет — не уменьшать; позволить перенос/расширение, иначе использовать только `mm:ss` без подписи в одной строке.
- Проверка: скриншоты ключевых экранов при `fontScale = 2.0` без обрезанных CTA, без наложений, без горизонтального скролла всей страницы. Допустим горизонтальный скролл только внутри display-формул и длинных URL/исходников.

---

## 4. Пространство, сетка, форма

### 4.1 Spacing

База — 4dp, ритм — 8dp. Токены: `space1=4`, `space2=8`, `space3=12`, `space4=16`, `space5=20`, `space6=24`, `space8=32`, `space10=40`, `space12=48`.

| Контекст | Значение |
|---|---|
| Поля экрана (горизонталь) | 16dp; на широких окнах > 600dp — контент по центру, max width 600dp |
| Между секциями | 24dp (иногда 32 перед крупным блоком) |
| Между карточками в списке | 12dp |
| Внутри карточки | 16dp (компактная), 20dp (крупная/хиро) |
| Между заголовком и телом | 8dp |
| Между иконкой и текстом | 8dp; в чипе — 6dp |
| Между текстом и CTA | 16dp |
| Bottom padding под bottom nav | 16dp + nav insets; список не должен заканчиваться под баром |
| IME в тьюторе | `imePadding()`; поле ввода поднимается над клавиатурой, лента прокручивается к последнему сообщению |

### 4.2 Сетка и края

- Телефон: 4 колонки, поля 16dp, gutter 12dp. Контент — вертикальный стек; 2-колоночная сетка только для `StatTile` (2×2) и парных кнопок.
- Edge-to-edge: фон под статус-баром/навигацией; `WindowInsets` через `Scaffold`/`WindowInsets.systemBars`; TopBar учитывает status bar, нижние CTA — navigation bar/IME.
- MVP — портрет; ландшафт не обязан иметь отдельный layout, но не должен падать/терять контент: всё скроллится, поля ввода не перекрываются клавиатурой.
- Планшеты/складные — вне MVP; max width 600dp и центрирование — достаточная деградация.

### 4.3 Радиусы

| Токен | Значение | Применение |
|---|---|---|
| `radiusXs` | 8dp | Skeleton, мини-плашки, бейджи |
| `radiusSm` | 12dp | Snackbar, небольшие вложенные блоки |
| `radiusMd` | 14dp | Кнопки, поля ввода, чипы-карточки режимов |
| `radiusLg` | 20dp | Карточки, пузыри сообщений (большой радиус), вложенные solution-блоки |
| `radiusXl` | 24dp | Диалоги, крупные хиро-карточки |
| `radiusSheet` | 28dp | Bottom sheet (верхние углы) |
| `radiusPill` | 999dp | Chip, бейджи-пилюли, прогресс-треки |

Пузыри: пользователь — 20dp со скруглением 6dp у нижнего правого угла; тьютор — 20dp с 6dp у нижнего левого. Вложенные блоки внутри пузыря — 14dp.

### 4.4 Elevation и границы

| Уровень | Применение | Light | Dark |
|---|---|---|---|
| 0 | Фон, карточки в списке, поля | 0dp; граница 1dp `outlineVariant` при необходимости | 0dp; `surfaceVariant`/`surfaceHigh` вместо тени |
| 1 | Поднятая карточка (readiness, активный plan item) | shadow 1dp + `outlineVariant` 1dp | 0dp + фон `surfaceHigh` или граница `outline` 30% |
| 2 | Диалог, меню | shadow 6dp; scrim | shadow 0; scrim, `surfaceHigh` |
| 3 | Bottom sheet | shadow 8dp сверху | 0; `surfaceHigh` + scrim |

Запрещены цветные тени, glow, неоновые обводки. В светлой теме карточка на `bg` — `surface` + 1dp `outlineVariant` (без тени) либо лёгкая тень 1dp; не одновременно тяжёлая тень и жирная рамка. В тёмной теме — не полагаться на тень: разделять тоном и границей.

---

## 5. Иконки и иллюстрации

- **Набор:** Material Symbols Rounded / Material Icons Rounded (по наличию в подключённом наборе: `material-icons-extended` или собственные vector drawable для перечисленных ниже). Размеры: 16dp (inline-мета), 20dp (в кнопках/полях), 24dp (стандарт, TopBar, bottom nav), 28dp (крупные действия), 40–64dp (empty/error state). Толщина визуально 2dp; не смешивать Filled и Outlined в одном смысле.
- **Ключевые иконки:** `home`, `map`/`route` (План), `library_books`/`menu_book` (Каталог), `insights`/`bar_chart` (Прогресс), `person` (Профиль), `arrow_back`, `close`, `expand_more`/`expand_less`, `lightbulb` (подсказка), `school` (объясни), `undo`/`replay` (шаг назад), `send`, `check_circle`, `cancel`/`error`, `schedule` (таймер), `description` (источник/условие), `flag` (цель), `calendar_today` (дата), `refresh`, `wifi_off` (офлайн), `delete_outline`, `logout`, `dark_mode`/`light_mode`, `edit` (изменить цель), `open_in_new` (внешняя ссылка), `lock` (приватность).
- **Иконка тьютора:** знак «Маршрут»/монограмма в мятом (`secondaryContainer`) круге 28dp; не использовать робота, сову или «AI-мозг». Тьютор подписан как «Тьютор», в «О приложении» — «AI-тьютор».
- **Иллюстрации:** геометрические композиции из тех же форм (точки маршрута, дуги, сетка), 1–2 цвета + акцент, без 3D-персонажей и стоковых фото. Допустимы только в EmptyState/Onboarding/Welcome; не в каждом экране.
- **Декоративные иконки** — `contentDescription = null`; смысловые — с подписью (см. 8.3). Эмодзи как иконки запрещены.

---

## 6. Компоненты

Ниже — состав, размеры, состояния и правила. Имена в скобках — рекомендуемые Composable-имена; параметры можно расширять, поведение и токены — нет. Общие требования для всех интерактивных элементов: минимальная область нажатия **48×48dp** (визуально может быть меньше, но `minimumInteractiveComponentSize`/padding до 48dp обязателен), видимый focus, корректный `Role`, ripple/overlay в пределах элемента, отключение повторного нажатия во время loading.

### 6.1 Кнопки (`PrimaryButton`, `SecondaryButton`, `TextButton`, `IconButton`)

- **PrimaryButton:** заливка `primary`/`onPrimary`; высота 52dp; радиус 14dp; горизонтальный padding 20dp; текст `labelLarge`/16sp 600; опциональная иконка 20dp слева/справа; на всю ширину в нижних CTA и формах; 1 на смысловой блок.
  - pressed: overlay 10% `onPrimary`/лёгкое затемнение; disabled: `disabledContainer`/`onDisabled`; loading: `CircularProgressIndicator` 18dp цветом `onPrimary`, текст остаётся (или «Загружаем…»), клики игнорируются, размер не меняется; error-состояния у кнопки нет (ошибка — у формы).
- **SecondaryButton:** прозрачный/`surface` фон, граница 1dp `outline`, текст `primary`; те же размеры; pressed — `primaryContainer` 40%; disabled — `onDisabled` + граница `outlineVariant`. Для второго действия в паре; не ставить две primary рядом.
- **TextButton:** без фона, текст `primary`, высота 48dp, padding 12dp; для «Позже», «Пропустить», «Изменить», «Повторить» в snackbar; destructive-вариант — `error`.
- **IconButton (TopBar):** 48×48dp, иконка 24dp, `onSurfaceVariant`; обязательный `contentDescription`; для «назад», «закрыть», «шаг назад» — с подсказкой (tooltip/long-press) не обязательна, если есть подпись в TopBar/диалоге.
- **Destructive:** Primary-стиль с `error`/`onError` только в финальном подтверждении удаления; на экране настроек — текстовая/outline-кнопка `error`.

### 6.2 Карточка (`ExamCard`)

`surface`, радиус 20dp, padding 16–20dp, граница 1dp `outlineVariant` (light) / без границы либо `outline` 30% (dark); уровень 1 при необходимости. Варианты: `plain` (без клика), `interactive` (кликабельная строка/карточка с ripple, semantics `Role.Button`), `highlighted` (readiness/продолжение — `primaryContainer` или поверх `surface` с акцентом слева/сверху), `muted` (завершённый пункт плана, `surfaceVariant`), `error` (только inline-ошибки — `errorContainer`). Не вкладывать карточку в карточку глубже одного уровня; внутри — `surfaceHigh`/`surfaceVariant` блоки.

### 6.3 Чипы (`ExamChip`, `FilterChip`, `StatusChip`)

- Высота 32dp (область нажатия 48dp по вертикали через padding/`minimumInteractiveComponentSize`), радиус pill, padding 12dp по горизонтали, иконка 16dp + текст `labelMedium`/14sp 600 (FilterChip — 14sp 600).
- **FilterChip:** unselected — `surface` + 1dp `outline`, текст `onSurfaceVariant`; selected — `primaryContainer` + `onPrimaryContainer`, иконка check 16dp, без рамки; pressed — overlay. Disabled — `onDisabled`. В `FlowRow`; счётчик выбранных фильтров — в кнопке «Фильтры (2)».
- **StatusChip:** не кликабельный; фон/текст по таблице 2.4 + иконка; текст всегда есть. Не использовать как кнопку.
- **SourceChip:** см. 6.14. **ModeChip:** «Обучение» / «Практика» / «Экзамен» — `secondaryContainer`/`onSecondaryContainer` или `primaryContainer`; переключение режима в тьюторе недоступно (только отображение).
- Не больше 3–4 чипов в строке; длинные подписи — `FlowRow` и перенос.

### 6.4 Поле ввода (`ExamTextField`)

- Outlined TextField: фон `surface`, радиус 14dp, минимальная высота 56dp (multiline растёт до 5 строк), padding 16dp; label (`bodyMedium`) на рамке/сверху; placeholder `muted`; текст `bodyLarge`; рамка 1dp `outline`, focused — 2dp `primary`; error — 2dp `error` + supporting text `error` с иконкой `error` 16dp; disabled — `disabledContainer`/`onDisabled`; read-only — без изменения текста.
- Поддерживающие тексты: helper (`muted`), error (`error`, `Role`/`liveRegion`), счётчик символов (`muted`, показывается при > 800 из 1000 в тьюторе; `12/1000`).
- Клавиатура: для диагностики и практики с `answer_format`: `integer` → `KeyboardType.Number` (знак минус доступен), `decimal` → `KeyboardType.Decimal`, `text` → `KeyboardType.Text`, `open_response` → multiline + `ImeAction.Default`; в тьюторе — multiline 1–5 строк, `ImeAction.Send` (или кнопка отправки; клавиатурный Send не должен создавать новый POST при loading). Единицы (`unit`) — суффикс/подпись справа, не часть ввода; ответ с единицей сервер принимает, но UI не требует.
- IME: `imePadding()`; поле не должно уходить под клавиатуру; после отправки фокус сохраняется (тьютор) / скрывается (диагностика — следующий вопрос).
- Ошибки: не сбрасывать введённый текст; показывать сообщение под полем и `error`-рамку; после исправления — снять.

### 6.5 Прогресс (`LinearProgress`, `ProgressRing`)

- Линейный: высота 6dp (толстый — 8dp для readiness), трек `outlineVariant`, индикатор `primary` (статусные — см. 2.4), скругления pill. Determinate: `progress` 0..1; indeterminate — только для загрузки, не для «неизвестного прогресса».
- Доступность: `progressBarRangeInfo`/`stateDescription` «3 из 10», «45%»; текст-дубль рядом («Вопрос 3 из 10»), не только полоса.
- Ring (readiness): 120–140dp, толщина 10dp, трек `outlineVariant`, цвет по уровню; в центре — `displayMedium` + подпись `labelMedium` «готовность». При `insufficient_data` — без числа, пунктирный/пустой трек и отдельный текст; не «0%».
- Не анимировать бесконечно (кроме indeterminate-загрузки); при reduced motion — без анимации заполнения.

### 6.6 `TopicMasteryBar`

Строка темы: слева `titleMedium`/`bodyLarge` название (2 строки max), справа `percent` + `StatusChip`; ниже `LinearProgress` с цветом статуса; опционально `bodyMedium`/`muted`: «3 попытки · 2 верно». Данные: `mastery_percent`/`mastery`, `attempts`, `correct`, `status`. Для `not_assessed` — трек пустой, подпись «Ещё не проверяли», без процента. Нажатие (если задан обработчик) ведёт в каталог с фильтром по теме; semantics — `Role.Button` и объединённое описание «Тема. Освоено 72%, в процессе, 3 попытки, 2 верно». Показывать mastery только как «освоено по текущим ответам», не как «оценку».

### 6.7 `StatTile`

2×2 сетка. Карточка `surface`, 20dp, padding 16dp, min-height 96dp (растёт при 200%). Сверху иконка 20dp (`secondary`/`primary`) + подпись `labelMedium`/`bodyMedium` (`onSurfaceVariant`), снизу `statNumber` + опциональная единица `bodyMedium`. Значения: `tasks_solved` → «Решено заданий», `accuracy_percent` → «Точность» (если попыток 0 — «—»), `study_minutes` → «Минут учёбы», `streak_days` → «Дней подряд». Не кликабельны (если появится переход — сделать interactive и semantics). Не выдумывать дельты («+12%») — API не отдаёт сравнение периодов. При `—` не показывать «0» вместо отсутствия данных.

### 6.8 `BottomNav`

Material 3 `NavigationBar`: 5 пунктов — **Главная** (`home`), **План** (`route`/`map`), **Каталог** (`menu_book`/`library_books`), **Прогресс** (`insights`), **Профиль** (`person`). Фон `surface`, верхняя граница 1dp `outlineVariant`, высота 80dp (без insets), иконка 24dp, подпись `labelMedium`/12sp 500; active — `primary` + индикатор-пилюля `primaryContainer`; inactive — `onSurfaceVariant`. Состояния pressed/disabled (disabled не используется). Выбранный пункт — `selected = true`; `contentDescription` пункта — полное название; выбранный озвучивается как selected. Бейджи в MVP не нужны. Скрыта на экранах из SCREENS.md §1.3. Переход между вкладками — `popUpTo(startDestination) { saveState = true }`, `launchSingleTop = true`, `restoreState = true`; повторное нажатие на активную вкладку скроллит список вверх (если применимо). При `fontScale >= 1.5` — адаптивный режим: показываем иконки, подпись выбранной вкладки/`contentDescription`, без обрезанных слов.

### 6.9 `TopBar`

`TopAppBar` (small/center-aligned по экрану): фон `bg` (или `surface` при скролле), высота 64dp + status bar; слева back 48dp (`arrow_back`, contentDescription «Назад»), title `titleLarge`/20sp 600 `onSurface`, `maxLines=1`, ellipsis; 1–2 действия 48dp справа (иконки `onSurfaceVariant`). На корневых вкладках — крупный заголовок экрана в контенте (не в TopBar) или TopBar с названием вкладки; не дублировать. Для экранов с bottom nav TopBar остаётся. При 200% — заголовок не обрезает смысл (ellipsis), действия уходят в overflow. Back: системный back и кнопка ведут себя одинаково; на Tutor — подтверждение выхода при активной сессии (см. SCREENS.md).

### 6.10 `ExamDialog`

`AlertDialog`/`BasicAlertDialog`: `surface` (или `surfaceHigh`), радиус 24dp, padding 24dp, ширина 280–360dp; заголовок `titleLarge`/20sp 600, тело `bodyMedium` 14/20 `onSurfaceVariant`; кнопки: подтверждающая — PrimaryButton/TextButton `primary` (destructive — `error`), отмена — TextButton `onSurfaceVariant`; в узких местах кнопки вертикально, основная — сверху? Для деструктивных — отмена сверху/слева, destructive справа/снизу. Scrim `scrim`; клик вне — закрывает, кроме loading/деструктивного подтверждения; back — закрывает, если не loading. Заголовок получает фокус TalkBack; фокус удерживается в диалоге. Не использовать диалог для критичных ошибок — для них inline ErrorState.
Примеры: выход из тьютора, rewind, смена экзамена, выход из аккаунта, удаление аккаунта (финальный шаг — на экране).

### 6.11 `ExamSnackbar`

`Snackbar`: низ экрана, над bottom nav/IME, отступ 16dp, радиус 12dp, фон `onSurface` (light) / `surfaceHigh` (dark), текст `onSurface`/`inverse`-цвет `surface` (в light — `surface` текст на `onSurface`), `bodyMedium`; действие — TextButton 14sp 600 `primary` (в light на тёмном фоне — `primaryContainer`/светлый оттенок; проверить контраст: использовать `surface`/`onSurface`-инверсию, как в M3 `inverseSurface`/`inverseOnSurface` + `inversePrimary`). Длительность: short 4 c, long 7 c (если есть действие), не перекрывает CTA; одновременно один snackbar (новый заменяет старый). Для критичных ошибок — inline ErrorState/баннер, не snackbar. `liveRegion = polite`. Не использовать для успеха, если результат уже виден на экране; допустимо для «План обновлён», «Скопировано», «Ссылка открыта». Не писать «Ошибка!» без объяснения.

### 6.12 `Skeleton`

Для первичной загрузки экранов: каркас из блоков с радиусом 8dp, цвет `surfaceVariant` (light) / `surfaceVariant` (dark), пульсация alpha 0.45→0.9, 1200ms, `LinearEasing`/reverse; **при reduced motion — статичный**. Форма повторяет будущий layout (карточка readiness, 2×2 stats, 3 темы, список). Не заменять спиннером весь экран; спиннер — только для кнопок/локальных действий. Во время refresh (pull-to-refresh) — сохранять старые данные, показывать индикатор обновления, не мигать skeleton. Skeleton не получает фокус; контейнер `contentDescription = "Загрузка…"` + `liveRegion` один раз.

### 6.13 `EmptyState` и `ErrorState`

**EmptyState:** иконка/иллюстрация 64dp, заголовок `titleMedium`, тело `bodyMedium` `onSurfaceVariant`, 1–2 CTA; по центру, max width 320dp, вертикальные отступы 32dp. Тон — приглашение, не упрёк. Примеры: «Пока нет данных для графика», «Ты ещё не решал задания», «План появится после диагностики».

**ErrorState:** иконка 48dp (`wifi_off` для сети, `error`/`cloud_off` для сервера, `search_off` для 404, `smart_toy`/`lightbulb` для AI), заголовок `titleMedium`, тело `bodyMedium` (что случилось + данные не потеряны), primary «Повторить» (если retry возможен), secondary/TextButton «На главную»/«К каталогу»; inline-вариант — компактный блок в `errorContainer` с иконкой и текстом, без огромной иллюстрации. Не показывать пользователю `code`, stack trace, `request_id`/внутренние детали; код (`ai_unavailable`) — только в логах. Для 401 — не ErrorState, а переход на вход; для 404 сущности — отдельный текст и кнопка «Назад».

### 6.14 `SourceChip` + источник

Компактный чип под сообщением тьютора: иконка `description` 16dp + название документа (до 1 строки, ellipsis; в чипе — короткая подпись, полное название в bottom sheet) + `chevron_right`; фон `surfaceVariant`, текст `onSurfaceVariant`, 32dp, pill. Показывать только при непустом `sources`; не показывать «источник» без URL/названия. Нажатие → bottom sheet: `document_title`, `title`, `excerpt` (до 300 символов, `bodyMedium`), кнопка «Открыть первоисточник» (иконка `open_in_new`) → Custom Tabs/браузер, только если URL прошёл серверную валидацию и начинается с разрешённого домена (`fipi.ru`, `doc.fipi.ru`, `oge.fipi.ru`, `ege.fipi.ru`, `obrnadzor.gov.ru`); иначе кнопку не показывать. Заголовок блока — «Источники»/«По материалам ФИПИ». Если `sources=[]` — блока нет, тьютор не упоминает ФИПИ. `contentDescription`: «Источник: {document_title}. Открыть подробнее». Не открывать ссылки внутри WebView с формулами.

### 6.15 `AiMessageBubble` и `UserBubble`

- **UserBubble:** выравнивание по правому краю, max width 85%, фон `primaryContainer`, текст `onPrimaryContainer`, `bodyLarge`, padding 12–14dp, радиус 20dp (угол 6dp снизу справа); без аватара. Для action=hint/explain показываем компактную метку действия: «Подсказка» (иконка lightbulb) / «Объясни тему» (school) — как user-сообщение, но визуально отличаемо (плашка/иконка, `labelMedium`); текст действия не придумываем.
- **AiMessageBubble:** слева, max width 92%, фон `surfaceVariant` (light) / `surface` с границей (dark) — чтобы не сливаться; текст `onSurface`, `bodyLarge`, padding 14dp, радиус 20dp (угол 6dp снизу слева); аватар 28dp (знак/`secondaryContainer`) слева сверху, только у первого сообщения серии; имя «Тьютор» и метка вида:
  - `welcome` — обычный пузырь (тон: приветствие + первый вопрос), без метки или с «Тьютор»;
  - `hint` — метка «Подсказка» (`secondaryContainer`/`onSecondaryContainer`, lightbulb);
  - `explanation` — метка «Объяснение» (`primaryContainer`/`onPrimaryContainer`, school);
  - `solution` — отдельный блок внутри пузыря: заголовок «Разбор решения» (иконка list, `accentContainer`/`onAccentContainer`), затем контент; визуально заметно, но не красное;
  - `text` — без метки (обычный шаг тьютора).
- **Оценка (`evaluation`):** если у сообщения ассистента есть `evaluation` — показываем над текстом компактную «проверку»: иконка check/cancel + «Верно» / «Пока не верно» + `error_type`-чип (для ошибки) + `feedback` (`bodyMedium`). Не дублировать `feedback` в тексте. Цвета — success/error по смыслу; всегда текст+иконка.
- **Источники:** под пузырём — строка `SourceChip` (если непусто); перед пузырём/после — не более 3–4 чипов (RAG top-4), перенос `FlowRow`; если источников много — «Ещё N».
- **Формулы:** `FormulaText` внутри пузыря (раздел 9); inline — в строку текста, display — отдельным блоком с горизонтальным скроллом при необходимости; WebView не ломает измерение высоты пузыря.
- **Анимация:** новый пузырь — `animateItem`/`AnimatedVisibility` (fade + 8dp снизу), не «печатает» посимвольно (API не стримит). Пока идёт запрос — «Тьютор думает…» (три точки/пульс) как отдельный bubble; при reduced motion — статичный текст.
- **Длинные сообщения:** не обрезать; пузырь растёт; `LazyColumn` автоскроллит к низу при добавлении, но не выдёргивает пользователя, если он читает историю (показывать кнопку «К последнему сообщению» при отдалении).
- **Действия с сообщением:** долгое нажатие/иконка «копировать» — опционально (в MVP не обязателено); для solution допускается «Скопировать разбор». Никаких «лайков/дизлайков» в MVP.
- **Ограничения:** тьютор не раскрывает ответ до попытки; `sources` не выдумываются; никаких ссылок, кроме источников; длинные формулы не обрезаются.

### 6.16 `DiagnosticOption`

Строка варианта ответа для `single_choice` (2–6 вариантов). Минимальная высота 56dp, ширина на всю карточку; фон `surface`, граница 1dp `outline`, радиус 14dp; слева radio-индикатор 20dp (unselected — 2dp `outline`; selected — `primary` точка/заливка); текст `bodyLarge`, key-бейдж `labelMedium` (`1`, `2`, …), padding 12–16dp. Selected: фон `primaryContainer`, рамка 2dp `primary`, текст `onPrimaryContainer`; pressed — overlay; disabled — `onDisabled`/`surfaceHigh`. Семантика: `selectableGroup`, каждый — `Role.RadioButton`, `selected`; клик по всей строке; повторный клик не снимает выбор. Никакого автоперехода после выбора — только по CTA «Ответить». На 200% высота растёт, текст переносится. Если варианты с формулами — `FormulaText` внутри строки. Неверный/верный цвет до завершения диагностики не показывать.

### 6.17 `PlanItem`

Карточка пункта плана: слева номер/иконка статуса (круг 28dp; `in_progress` — primary, `completed` — success check, `not_started` — outline), справа:
`title` (`titleMedium`, 2 строки), `description` (`bodyMedium`, 2–3 строки, опционально свернуть?), мета-строка: тема, `estimated_minutes` («45 мин»), `mastery_at_plan` → компактный `TopicMasteryBar`/«Освоено 25% на старте»; статус-чип: «Не начато»/«В процессе»/«Готово»; CTA: «Начать»/«Продолжить» (PrimaryButton/Small) → `recommended_task_id`; completed — без CTA, muted-фон, check, «Готово»; `priority=1` — пометка «Приоритет» тёплым акцентом (не красным). Нажатие на карточку — к `recommended_task_id` (если есть). Выполненный пункт не удаляется, а сворачивается вниз списка (серверный порядок сохраняем; можно визуально группировать «Сделано»). При 200% CTA переносится под текст. Данных `kind` в MVP нет — не показывать тип «review»; если поле появится в будущем, клиент устойчив к неизвестным полям и может отрисовать бейдж «Работа над ошибками».

### 6.18 `ExamTimer`

Два режима:
- **Обратный отсчёт (диагностика).** Источник — `remaining_seconds` из сервера; локально тикает по `elapsedRealtime()` от момента получения; каждые 15–30 c или при resume — синхронизация `GET /diagnostics/{id}`. Формат `mm:ss`. Состояния: `normal` (`onSurface`, иконка schedule), `warning` ≤ 60 c (`warning` + иконка schedule + подпись «Осталось меньше минуты»), `expired` (`error` + «Время вышло»). При 0 — блокируем ввод, `GET`/ожидание результата. Семантика: `liveRegion = Polite`, обновление `contentDescription` раз в 30 c, а не каждую секунду; при `warning` — один раз объявить. Пульсация (alpha 0.7–1.0, 900ms) только при ≤ 30 c и только при отсутствии reduced motion. Не показывать отрицательное время.
- **Прямой отсчёт (режим «Экзамен» на задании).** Источник — `elapsedRealtime()` с момента старта; формат `mm:ss` (при ≥ 60 мин — `h:mm:ss`). Подпись «Время»/«Таймер идёт»; нейтральный цвет; по истечении нет автопроверки (серверное время не ограничено в контракте) — просто продолжаем, пользователь отправляет ответ сам. `response_time_ms` = прошедшее время (0–3 600 000), отправляется в `POST /attempts`. Если приложение ушло в фон, таймер продолжает идти (по `elapsedRealtime`).
- Во всех режимах таймер не является единственным носителем информации: рядом текст/иконка; при 200% не обрезается.

### 6.19 `OfflineBanner` и глобальные состояния

- **OfflineBanner:** тонкая полоса под TopBar: фон `warningContainer`, текст `onWarningContainer` `bodyMedium` + иконка `wifi_off`; «Нет соединения. Проверь интернет — данные не потеряны.» Не блокирует экран; исчезает при восстановлении (AnimatedVisibility). Показывать при отсутствии сети (если приложение умеет детектировать) и/или после сетевой ошибки. Для AI-запроса — дополнительно inline-ошибка с retry.
- **Глобальные состояния загрузки:** Splash (знак + индикатор), первичная загрузка экрана — Skeleton; pull-to-refresh — индикатор без очистки данных; отправка формы — loading на кнопке; ошибка — inline/ErrorState.
- **Сессия истекла:** access 401 → одна попытка refresh → повтор исходного запроса; если refresh не удался (401 `invalid_refresh_token`) → очистка токенов, переход на Welcome/Login с сообщением «Войди снова — сессия истекла». Не показывать это как «ошибку сервера».
- **Snackbar vs inline:** краткие подтверждения/409-лимиты — snackbar; ошибки загрузки экрана — ErrorState; ошибки полей — под полем; ошибки AI-сообщения — inline в ленте/над полем ввода с retry.

### 6.20 Состояния компонентов (сводно)

| Компонент | default | pressed | disabled | loading | error |
|---|---|---|---|---|---|
| PrimaryButton | `primary` | overlay 10% | `disabledContainer`/`onDisabled` | спиннер 18dp + текст, disabled | — (ошибка у формы) |
| SecondaryButton | `surface` + `outline` | `primaryContainer` 40% | `onDisabled`/`outlineVariant` | спиннер + текст | — |
| TextField | `outline` 1dp | — | `disabledContainer` | — | `error` 2dp + текст |
| FilterChip | `outline` | overlay | `onDisabled` | — | — |
| Card | `surface` + outline | overlay (если interactive) | — | Skeleton на месте | inline `errorContainer` |
| DiagnosticOption | radio unselected | overlay | `onDisabled` | — | — (в диагностике неверный не показываем) |
| Snackbar | — | — | — | — | информационный/действие |
| SourceChip | `surfaceVariant` | overlay | — | — | скрыт, если источников нет |
| PlanItem | `surface` | overlay | completed = muted | — | — |
| Send/IconButton | `primary`/`onSurfaceVariant` | overlay | `onDisabled` | спиннер/замена иконки | — |
| Skeleton | pulse | — | — | статичный при reduced motion | — |

---

## 7. Motion

Движение — функциональное: объясняет переход, не развлекает. Все длительности ≤ 400ms; никаких параллаксов, конфетти и «пружинных» отскоков.

| Токен | Длительность | Easing | Где |
|---|---|---|---|
| `motionInstant` | 80ms | Linear | смена ripple/нажатия, цвет чипа |
| `motionFast` | 120ms | FastOutSlowIn | pressed overlay, иконка, focus |
| `motionShort` | 180ms | FastOutSlowIn | чипы, раскрытие условия, inline-ошибка |
| `motionMedium` | 260ms | FastOutSlowIn (enter), LinearOutSlowIn (exit) | AnimatedVisibility баннеров, AnimatedContent вопроса диагностики, появление пузыря |
| `motionLong` | 360–400ms | FastOutSlowIn | Crossfade readiness-состояния, экран результата, прогресс-кольцо (один раз) |
| `pulse` | 900–1200ms, reverse | LinearEasing | Skeleton, таймер ≤ 30 c (только без reduced motion) |

- **AnimatedVisibility:** offline-баннер, раскрытие условия в тьюторе (`expandVertically + fadeIn`), inline-ошибка, баннер результата (`solved`/`solution_shown`), чипы-подсказки. Enter — fadeIn+expand, exit — fadeOut+shrink.
- **Crossfade / AnimatedContent:** переход между вопросами диагностики (по `index`), переключение readiness-состояния (`insufficient_data` → `available`), смена статуса сессии. Не анимировать весь экран при каждом обновлении списка.
- **animateContentSize:** рост пузыря при добавлении текста/источников; не анимировать `LazyColumn` элементы, кроме появления нового (`animateItem`).
- **AnimatedContent для чисел:** допускается только для readiness/прогресса; при каждом обновлении не «прыгать».
- **LazyColumn:** автоскролл к последнему сообщению после успешного ответа тьютора; при ручной прокрутке вверх — не тащить вниз, показать кнопку «Вниз»/«К последнему».
- **Typing indicator:** появляется сразу после отправки (запрос нестриминговый), исчезает при ответе/ошибке; без фейковой задержки. Reduced motion — статичные точки/надпись «Тьютор думает…».
- **Reduced motion:** если системный масштаб анимаций = 0 (`LocalMotionDurationScale.current.scaleFactor == 0f` / `Settings.Global.ANIMATOR_DURATION_SCALE == 0`), отключаем все необязательные анимации: pulse → статичный, Crossfade → мгновенная смена, AnimatedVisibility → без expand, прогресс-кольцо без анимации. Функциональные изменения (появление контента) остаются мгновенными, а не пропадают.
- **Haptics/звук:** не обязательны; звуков нет. Лёгкая вибрация при «Верно» допустима, но не обязательна и не должна быть единственным сигналом.
- **Не анимировать:** ввод текста, таймер (только пульс цвета/alpha при warning), стоимость/числа без причины, появление ошибок с задержкой.

---

## 8. Доступность

Цель — **WCAG 2.1 AA** для мобильного приложения и пригодность для 14–18 лет с разным зрением, вниманием и моторикой. Доступность — часть определения готовности экрана (Definition of Done), а не пост-обработка.

### 8.1 Контраст
- Соблюдены пары из 2.3; при добавлении новых цветов — пересчитать и внести в таблицу. Не использовать `outlineVariant` для границ полей/кнопок; не класть `muted` на `bg` шрифтом < 14sp; не использовать `secondary` текстом на `secondaryContainer`.
- UI-границы (рамка поля, чекбокс, radio, границы кнопок) — ≥ 3:1. Focus-индикатор — 2dp `primary` + при необходимости светлый ореол, контраст ≥ 3:1 к соседним цветам.

### 8.2 Touch targets
- Все интерактивные элементы — ≥ 48×48dp: IconButton 48, строки списка ≥ 56, чипы 48 по высоте области нажатия (визуально 32), bottom nav item — 64×80, radio-строки — 56, SourceChip — область 48 по высоте, кнопки 52.
- Между соседними целями — ≥ 8dp (в списках — 12dp). Не делать кликабельным только текст/иконку размером меньше 48dp. Свайпы не обязательны; rewind/удаление не только свайпом.

### 8.3 TalkBack
- Семантика: заголовки экранов/секций — `heading()`; кнопки/ссылки — `Role.Button`/`Role.Link` (или `onClick` + role), вкладки — selected; radio-группа — `selectableGroup` + `Role.RadioButton`; прогресс — `progressBarRangeInfo` + текст; таймер — `liveRegion = Polite` (не каждую секунду); ошибки — объявляются (`liveRegion = Assertive` для критичных, Polite для inline), фокус на первое поле/баннер при ошибке формы.
- `contentDescription`: у иконочных кнопок — действие («Назад», «Шаг назад», «Отправить ответ», «Показать условие», «Открыть источник»); у декоративных — `null`; у карточек с несколькими элементами — объединять в одну понятную фразу или давать отдельные действия осмысленно. Не писать «Кнопка» в описании.
- Пузыри тьютора: озвучивается «Тьютор: …» / «Ты: …»; после ответа тьютора — фокус/объявление «Тьютор ответил» (не перебивать длинным чтением всего сообщения; пользователь читает свайпом). `evaluation` — «Проверка: верно» / «Проверка: пока не верно, вычислительная ошибка».
- Графики: `contentDescription` с текстовым резюме (например, «Точность по дням: 21 декабря — 67%, 22 декабря — 50%»); рядом — текстовый список/сводка; таблица недоступна — не полагаться только на Canvas.
- Формулы: см. 9.5. Условие задания должно быть доступно на слух; WebView-формулы не должны быть единственным носителем смысла.
- Диалоги: фокус перемещается в диалог, озвучивается заголовок; после закрытия — возврат на элемент-инициатор. Snackbar — `liveRegion = Polite`. Skeleton — «Загрузка…» один раз, не бесконечно.
- Тест: TalkBack-проход по сценариям A–E (онбординг+диагностика, тьютор с ответом/подсказкой/rewind, экзамен, прогресс, удаление аккаунта) без «ловушек фокуса» и неподписанных иконок.

### 8.4 Масштаб шрифта 200% и reflow
- Требования из 3.4. Дополнительно: при 200% кнопки в нижней панели могут стать выше — контент скроллится; `Snackbar` переносится; `BottomNav` переходит в адаптивный режим; таймер и сетка `StatTile` не обрезают цифры (2 колонки → при нехватке 1 колонка, если реализовано; минимум — перенос значения/единицы).
- Никакого текста, вшитого в изображение; все строки — ресурсы `strings.xml` (русский), с plural-формами для «попытка/попытки/попыток», «день/дня/дней», «минута/минуты/минут».

### 8.5 Не только цвет
- Статусы — иконка + текст: верно/неверно, strong/developing/weak, ошибка, предупреждение таймера, выбранный вариант (radio + рамка + фон), выбранная вкладка (индикатор + подпись + selected), фокус (обводка + при необходимости тень).
- Ссылки — подчёркивание или иконка `open_in_new` + текст (не только цвет).
- Ошибки полей — иконка + текст + рамка; `error_type` — текстовая подпись.
- Слабые темы — не только красным/оранжевым: подпись «Нужно повторить» и рекомендация.

### 8.6 Reduced motion
- См. раздел 7. Проверка: включить «Удалить анимацию» в настройках Android / `animator_duration_scale = 0`; пульсации нет, переходы мгновенные, контент не исчезает; таймер остаётся читаемым.

### 8.7 Клавиатура, переключатели, альтернативный ввод
- Все действия доступны с внешней клавиатуры/switch access: focus order сверху вниз, видимый фокус, Enter активирует; `ImeAction` корректен; поле ответа не перекрывается IME.
- Не требовать сложных жестов: rewind, удаление, смена темы, отправка — кнопками. Свайп-удаление не используется.
- Длительность нажатий не критична; таймеры не должны быть единственным способом успеть (диагностика: 15 минут — разумно; при истечении результат по данным ответам, а не «провал»).

### 8.8 Чек-лист доступности экрана (DoD)
- [ ] Все пары текста/фона из 2.3; новые цвета — проверены.
- [ ] Все цели ≥ 48dp; соседние — ≥ 8dp.
- [ ] TalkBack: заголовки, кнопки, поля, ошибки, прогресс, таймер, график, формулы.
- [ ] 200% шрифта: нет обрезаний/наложений; CTA доступны; проверено на 360dp ширине.
- [ ] Статусы не только цветом.
- [ ] Reduced motion: нет пульса/анимаций; контент на месте.
- [ ] Ошибки объявляются и связаны с полями; фокус после ошибки — на проблеме.
- [ ] Нет ловушек фокуса; диалоги возвращают фокус.
- [ ] Контраст focus-индикатора; поле ввода и кнопки имеют видимое состояние фокуса.

---

## 9. Формулы: LaTeX и KaTeX

### 9.1 Контентный контракт
- Источник: `docs/CONTENT.md`. Формулы — в LaTeX: inline `$...$`, display `$$...$$`; экранирование JSON (`\\cdot`, `\\frac`, `\\sqrt`, `\\angle`, `\\triangle`, `\\le`, `\\ge`). Русские десятичные дроби в тексте — `16,12`; в формулах — `16{,}12`. HTML в тексте запрещён.
- Делители `\(...\)` и `\[...\]` контрактом не предусмотрены; если встретятся — считать частью текста (не парсить) либо поддержать в рендерере как опциональное расширение, но не полагаться на них.
- Непарные/битые `$` или неизвестная команда не должны ломать экран: рендер деградирует до читаемого текста (см. 9.3). Валидатор контента проверяет ограничители (CONTENT.md), но клиент всё равно устойчив.

### 9.2 Рендеринг
- **KaTeX offline WebView**, ассеты в `assets/katex/` (katex.min.js, katex.min.css, auto-render.min.js, шрифты woff2), без CDN и сетевых запросов. База — `file:///android_asset/katex/`. JavaScript включён только для локального рендера; загрузка внешних URL запрещена (`shouldInterceptRequest` блокирует всё, кроме `file:///android_asset/...`; `allowFileAccessFromFileURLs=false`; `allowContentAccess=false`; `javaScriptCanOpenWindowsAutomatically=false`; без `addJavascriptInterface` с доступом к файлам/токенам; JS-мост — только передача высоты/ошибки рендера).
- **Гигиена:** пользовательский и модельный текст перед вставкой в HTML экранируется (`&`, `<`, `>`, `"`); математические сегменты передаются в KaTeX как данные в JSON/`textContent`, а не конкатенируются в HTML; `trust: false`, `strict: "ignore"` (или `"warn"` в debug), `throwOnError: false`, `output: "html"`; макросы не подключаются; `\href`/`\url`/`\includegraphics` запрещены (не рендерить ссылки из формул).
- **Разбиение:** сегментатор ищет display `$$...$$` (в приоритете), затем inline `$...$`; содержимое внутри `$` не должно содержать неэкранированный `$`; пустые `$$` — текст. Внутри пузыря тьютора и условия — inline в строку, display — отдельным блоком на всю ширину пузыря/карточки; длинные display-формулы — горизонтальный скролл внутри блока (не скролл всей страницы), с запасом 16dp.
- **Размеры:** базовый размер формул — 16sp (условие/чат), 18sp (крупное условие на Task), 14sp (мета/подписи, если формула в чипе — не рекомендуется). Внутри WebView CSS: `html { font-size: 16px }`, масштаб через `WebSettings.textZoom` с учётом `fontScale` (или CSS `font-size`), но не уменьшать ниже системного; line-height формул — 1.5. KaTeX display-формулы не должны обрезаться по высоте (измерять `scrollHeight` после рендера, обновлять при изменении ширины/шрифта; fallback — фиксированная оценка высоты).
- **Тема:** цвета KaTeX задаются CSS-переменными из токенов (`onSurface` для текста, `primary`/`onSurface` для акцентов; фон прозрачный/`surface`/`surfaceVariant` по контейнеру). При смене темы/конфигурации — перерендер (recreate WebView или обновление CSS + `renderMathInElement` заново). Не инвертировать цвета CSS-фильтром. Тёмная тема: формулы `onSurface` на `surface`/`surfaceVariant` — контраст ≥ 15:1.
- **Кэш:** одна WebView-инстанция на экран/ячейку с переиспользованием; не создавать WebView на каждую строку списка. В каталоге формулы не рендерим (см. SCREENS.md: мета-карточки; при `has_formula=true` — чип «С формулами»). Для чата — WebView на пузырь с формулами; если формул нет — обычный `Text` (не создавать WebView). Измерение высоты асинхронное: до готовности — placeholder высоты/скелетон, без скачка ленты; после — `animateContentSize` (или мгновенно при reduced motion).
- **Unicode-фолбэк:** если KaTeX-ассеты недоступны/ошибка загрузки — показать сегмент как обычный текст: удалить `$`-делители и, по возможности, заменить частые команды (`\cdot` → `·`, `\times` → `×`, `\le` → `≤`, `\ge` → `≥`, `\sqrt{}` → `√(…)`, `\frac{a}{b}` → `a/b`), иначе — исходный LaTeX. Никогда не показывать пустое место/`[ошибка формулы]` без текста.

### 9.3 Fallback и ошибки
- Ошибка парсинга одного сегмента не должна ронять остальной текст: рендерим валидные сегменты, проблемный — как plain text (с удалёнными делителями) и логируем в debug (без пользовательского текста в release-логах).
- Если WebView не успел/упал — plain-text fallback через 1.5 c; повторный рендер по кнопке «Показать формулу» не обязателен, но допустим.
- Проверка: набор тестовых строк из контента (дроби, корни, степени, `\angle`, `\triangle`, `\le`, `\ge`, `\cdot`, `\times`, `16{,}12`), пустой/битый LaTeX, очень длинная display-формула, 200% шрифта, тёмная тема, поворот/изменение ширины.

### 9.4 Тёмная тема
- Отдельная CSS-палитра, не автоинверсия; формулы — `onSurface`; фон — прозрачный (родитель: `surfaceVariant` у тьютора, `surface` у задания, `accentContainer`/`surfaceHigh` у разбора); ссылки/акценты формул — `primary`. Проверить, что дроби и sqrt не «сливаются» с фоном; horizontal scrollbar не виден поверх текста.

### 9.5 Доступность формул
- WebView формул исключается из TalkBack-обхода (`importantForAccessibility = NO`), а контейнер/сегмент получает `contentDescription`:
  - для условия задания и сообщений тьютора — «озвучиваемая» версия текста: LaTeX-команды заменяются на слова/символы (`\frac{a}{b}` → «a делить на b», `\sqrt{x}` → «корень из x», `\cdot` → «умножить на», `\le` → «меньше или равно», `\ge` → «больше или равно», `\times` → «умножить на», `\angle` → «угол», `\triangle` → «треугольник», степени — «в степени»); при невозможности — исходный LaTeX без `$`;
  - для формул в вариантах ответа — та же озвучка в `contentDescription` строки `DiagnosticOption`;
  - если условие целиком содержит формулы, TalkBack читает `contentDescription` всего блока условия, а не отдельные символы.
- Это требование уровня «должно быть»; минимально допустимый fallback — озвучивать текст с удалёнными `$` и заменами из 9.3, чтобы пользователь мог переспросить тьютора. Тест: TalkBack на Task, Diagnostic question, Tutor (условие + hint + solution).
- Дублировать формулу текстом в интерфейсе не нужно (это шум), но для display-разбора допустима кнопка «Скопировать разбор» (сырой LaTeX/текст) — опционально.

### 9.6 Безопасность WebView
- Только локальные ассеты; запрет сети/внешних URL; без `addJavascriptInterface` для чувствительных данных; `setSupportZoom(false)`/`builtInZoomControls=false` (зум — системным масштабом); `allowFileAccess=true` только для asset-базы (по требованиям SECURITY.md), без доступа к произвольным файлам; очистка/уничтожение WebView при уходе с экрана; без кэширования пользовательского контента на диск; в release — без логирования содержимого сообщений.
- Контент из RAG/модели — недоверенный: экранирование до вставки; никакие HTML-теги из текста не исполняются; формулы не могут содержать ссылки/скрипты.

### 9.7 Производительность
- Рендер условия и последних сообщений — не блокировать главный поток; измерение высоты — через JS-мост/`postMessage`; ограничение числа одновременно живых WebView (например, переиспользовать один на экран; в чате — только для сообщений с формулами, при длинной истории — держать ≤ 8–10 WebView или виртуализировать).
- При вводе/скролле не перерендеривать формулы; кэш по строке (хеш текста + тема + ширина + fontScale).

---

## 10. Тон микрокопий

### 10.1 Принципы
1. **О человеке — не о его способностях.** Говорим о шаге/ответе/решении, а не «ты не понял», «ты ошибся», «ты слабый».
2. **Ошибка — часть маршрута.** Ошибка не наказывается, не драматизируется и не обнуляет прогресс: «Пока не сходится — разберём, где сбились».
3. **Обещаем процесс, не балл.** «Будем тренироваться», «план подстроится», но не «ты сдашь на 5», «гарантируем 80+», «прогноз 72 балла».
4. **Честность о границах.** AI может ошибаться; источники — только реальные; пустые состояния означают «пока нет данных», а не «ты плохо старался».
5. **Без давления и стыда.** Никаких «ты должен», «все уже…», «серия потеряна!», обратного отсчёта-угрозы, «последний шанс». Дедлайн показываем как факт, а не как упрёк.
6. **Конкретика вместо мотивационных лозунгов.** «Давай проверим первый шаг», а не «Верь в себя!».
7. **Уважение к 14–18.** Без сленга, сюсюканья, «деточка», «дружок», без обращения «малыш». Допустимо «ты»; официальные цитаты ФИПИ сохраняют «вы».
8. **Коротко.** Одна мысль — одно предложение; кнопка — глагол («Решить с тьютором», «Проверить себя», «Показать план»), а не «ОК».
9. **Без обвинения пользователя в ошибке приложения.** «Не удалось загрузить», а не «Вы ввели что-то не так» / «Ошибка сети!». Не «повторите попытку позже» без причины, если можно сказать, что случилось.
10. **Согласованность терминов.** «Задание», «тема», «план», «диагностика», «разбор», «подсказка», «тьютор»; одно понятие — одно слово. «Решено заданий» — по API. «Готовность» — индикатор, не «балл».

### 10.2 Таблица «пишем / не пишем»

| Ситуация | Пишем | Не пишем |
|---|---|---|
| Неверный ответ | «Пока не верно. Давай посмотрим на первый шаг.» | «Ты ошибся.», «Неправильно!», «Ты тупой», «Ты не умеешь» |
| Неверный ответ (3-й раз) | «Давай разберём решение целиком — а потом попробуешь похожее задание.» | «Ты не справился.», «Всё, сдавайся.» |
| Подсказка | «Подсказка: вспомни, как умножать десятичные дроби.» | «Это же легко, ты должен знать.» |
| После ошибки в практике | «Пока не верно. Хочешь — разберём решение или возьмём другое задание?» | «Ну, ещё раз попробуй, может, получится.» (без пути) |
| Ошибка сервера | «Не удалось загрузить. Проверь соединение и попробуй ещё раз.» | «Произошла ошибка. Код 500.», «Сбой системы!» |
| Нет интернета | «Нет соединения. Проверь интернет — то, что ты уже сделал, сохранено.» (если правда) | «Ошибка сети!», «Подключитесь к интернету!» |
| AI недоступен | «Тьютор сейчас недоступен. Твой ответ не отправлен. Можно проверить себя без тьютора или попробовать ещё раз.» | «AI сломался.», «Сервис недоступен.» |
| 503 при создании сессии | «Тьютор сейчас недоступен. Можно проверить себя самостоятельно — разбор будет после ответа.» | «Ошибка 503.», «Попробуйте позже.» |
| Таймаут тьютора | «Ответ не пришёл. Проверь соединение и попробуй ещё раз — ответ не отправлен.» (если сервер не подтвердил) | «Ошибка», «Таймаут» |
| Лимит подсказок в практике | «В практике доступна одна подсказка. После ответа покажу разбор.» | «Лимит исчерпан.», «Нельзя.» |
| Rewind недоступен | «Это первый шаг — возвращаться некуда.» | «Ошибка 409.» |
| Нет данных для графика | «Пока нет данных для графика. Реши первое задание — здесь появится динамика.» | «Недостаточно данных.» (холодно) |
| Недостаточно данных готовности | «Пока рано оценивать готовность. Нужно ещё 4 попытки и 1 тема — и здесь появится ориентир.» | «0%», «Вы не готовы.», «Плохой результат.» |
| Диагностика не пройдена (план) | «План появится после диагностики. Она занимает около 15 минут и помогает выбрать, с чего начать.» | «Нет плана.», «Ошибка 404.» |
| Смена экзамена | «Смена экзамена сбросит диагностику и архивный план. Придётся пройти диагностику заново. Продолжить?» | «Вы уверены? Все данные будут удалены.» (неясно, какие) |
| Удаление аккаунта | «Аккаунт и все данные удалятся навсегда. Это необратимо: профиль, диагностики, план, занятия и прогресс.» | «Удалить?», «Восстановить будет нельзя… наверное» |
| Успех диагностики | «Диагностика пройдена. Вот с чего начнём.» | «Поздравляем с блестящим результатом!» (если результат средний) |
| Серия дней | «3 дня подряд — хороший ритм.» | «Ты потерял серию!», «Не разрывай серию!» |
| Цель по баллу | «Цель — ориентир, а не обещание балла. Её можно изменить в профиле.» | «Ты точно сдашь на 80+!» |
| AI-дисклеймер | «Тьютор — AI: он может ошибаться. Проверяй разбор и сообщай, если что-то не сходится.» | «Искусственный интеллект всегда прав.», «Точность 100%.» |
| Источники | «По материалам ФИПИ» (только если sources непустой) | «По официальным материалам ФИПИ» при пустых sources |
| Приватность | «Не указывай в чате ФИО, школу и контакты — тьютору они не нужны.» | «Мы не собираем никаких данных» (неправда: email, имя, ответы) |

### 10.3 Формула сообщения об ошибке
1. **Что случилось** (без кодов и обвинений): «Не удалось загрузить план».
2. **Что с данными/прогрессом** (если важно): «Твои ответы сохранены», «Сообщение не отправлено».
3. **Что делать**: «Проверь соединение и попробуй ещё раз» + кнопка «Повторить»; альтернативный путь, если есть («Проверить себя без тьютора», «На главную»).

Не использовать восклицательные знаки в ошибках; не смешивать ошибку и шутку. Не показывать HTTP-код/`code` в UI (кроме debug-сборки). 401 обрабатываем переходом на вход, а не сообщением об ошибке.

### 10.4 Запрещённые формулировки и приёмы
- Оценочные суждения о личности и способностях: «тупой», «неспособный», «безнадёжный», «слабый», «ты не стараешься», «лентяй», «позор», «разочарование».
- Давление и стыд: «Ты должен заниматься каждый день», «Все уже прошли», «Ты отстаёшь», «Последний шанс», «Серия потеряна», «Мама расстроится», «Без этого ты не сдашь».
- Ложные обещания: «Гарантируем балл», «Ты сдашь на 5», «100% точность», «Прогноз 72 балла», «Наши задания будут на экзамене».
- Преувеличения о ФИПИ: «Официальные задания ФИПИ» для авторских задач; «по материалам ФИПИ» без источников.
- Инфантильность/панибратство: «деточка», «дружок», «малыш», «бро», «чувак», сленг, эмодзи-спам, CAPS.
- Технический жаргон в UI: «endpoint», «токен», «кэш», «exception», «payload», «429». Пользователю — «слишком много сообщений, попробуй через минуту».
- Обман о природе AI: «Я — Анна, ваш репетитор», «Я помню тебя» (если нет памяти вне сессии), «Я проверю за тебя экзамен».
- Внушение вины за ошибку AI: «Ты неправильно написал вопрос»; если тьютор не справился — «Тьютор не смог ответить. Попробуй переформулировать или перейти к разбору».

### 10.5 Обращение и гендер
- «Ты» — в интерфейсе и в чате тьютора; «вы» — в официальных цитатах ФИПИ и, если цитата приведена дословно.
- Не использовать гендерные обращения («умница», «молодец» — гендерно-нейтрально, но лучше «верно» / «хороший шаг»). Не предполагать пол, имя, возраст; не обращаться по имени в чате, если оно может быть вымышленным (можно в приветствии на Home: «Привет, Аня» — по согласию пользователя). В тьюторе — без имени, если не задано явно.
- Не спрашивать «ты мальчик или девочка?», не собирать возраст/класс/школу. Класс выводится из выбранного экзамена (ОГЭ/ЕГЭ), а не спрашивается отдельно.

### 10.6 AI-честность в интерфейсе
- На экране тьютора — постоянная доступная подпись: «Тьютор — AI и может ошибаться. Проверяй разбор.» (в TopBar/под заголовком или в первом сообщении).
- При `sources=[]` — никаких упоминаний ФИПИ и ссылок.
- «Разбор» — это `solution` из проверенной базы/тьютора; при `solution_shown` явно «Разбор открыт» и «Попробуй разобрать шаги». Не называть разбор «правильным ответом, который тьютор дал».
- В «О приложении»: «AI-репетитор. Не заменяет учителя и не гарантирует экзаменационный балл. Ответы тьютора могут содержать ошибки.»
- Приватность: в онбординге/подсказке в чате — «Не указывай ФИО, школу, телефон и другие личные данные в чате». Индикатор «AI думает» — не изображать человека.

---

## 11. Handoff, токены и QA

### 11.1 Что должен получить Android-разработчик
1. Палитра (2.2) и маппинг (2.6) → `Color.kt`/`ExamColors.kt`, light/dark `ColorScheme`.
2. Типографика (3.2) → `Type.kt`; `tnum` для чисел.
3. Spacing/радиусы/elevation (4) → `Dimens.kt`/`Shape.kt`.
4. Компоненты (6) → `:core` UI-пакет; экраны (SCREENS.md) собирают их без собственных цветов/размеров.
5. Тексты — в `strings.xml`; плюрализация; единый глоссарий (10.1); экранные тексты — в SCREENS.md, финальные формулировки могут уточняться редактором без изменения смысла.
6. Требования доступности (8) и KaTeX (9) — в DoD экрана.

### 11.2 Токены-имена (сводно)
`bg`, `surface`, `surfaceVariant`, `surfaceHigh`, `onSurface`, `onSurfaceVariant`, `muted`, `outline`, `outlineVariant`, `primary`, `onPrimary`, `primaryContainer`, `onPrimaryContainer`, `secondary`, `onSecondary`, `secondaryContainer`, `onSecondaryContainer`, `accent`, `onAccent`, `accentContainer`, `onAccentContainer`, `success`, `onSuccess`, `successContainer`, `onSuccessContainer`, `warning`, `onWarning`, `warningContainer`, `onWarningContainer`, `error`, `onError`, `errorContainer`, `onErrorContainer`, `disabledContainer`, `onDisabled`, `scrim`; `space1…space12`; `radiusXs/Sm/Md/Lg/Xl/Sheet/Pill`; `motionInstant/Fast/Short/Medium/Long/Pulse`.

### 11.3 Дизайн-QA: Definition of Done экрана
- [ ] Экран соответствует анатомии и состояниям из SCREENS.md (loading / empty / error / offline / success / disabled).
- [ ] Нет «голых» системных цветов и размеров вне токенов; light и dark проверены.
- [ ] Все тексты — из SCREENS.md/strings, без lorem ipsum, без англицизмов в UI, без обрезаний.
- [ ] Состояния ошибок: что случилось + что с данными + что делать; retry работает; коды не показаны.
- [ ] Пустые состояния не обвиняют пользователя; есть следующий шаг.
- [ ] Доступность (8.8) и 200% шрифта; TalkBack-проход.
- [ ] Формулы: KaTeX offline, fallback, dark, 200%, длинные display; нет битых `$`.
- [ ] Motion: нет анимаций дольше 400ms, reduced motion уважается, пульс только по делу.
- [ ] Сценарии из USER_FLOWS.md проходят без тупиков; back ведёт себя предсказуемо; токены не утекают в логи.
- [ ] Скриншоты light/dark ключевых экранов приложены к отчёту (в `docs/assets/` — зона android).

### 11.4 Известные ограничения дизайна MVP
- Нет планшетного/ландшафтного layout, нет iOS, нет кастомного шрифта, нет звуков/голоса, нет офлайн-режима (только локальные токены/тема; контент — с сервера), нет push-уведомлений, нет тёмной темы «по расписанию» (только системная/светлая/тёмная), нет полноценного пробного экзамена на 25 заданий (режим «Экзамен» — на одно задание), нет родительского кабинета, оплаты и рейтингов.
- Каталог сознательно не рендерит формулы в списке (производительность); условие с формулами — на экране задания.
- Шрифт Manrope не обязателен; если он не встроен, типографика полностью работоспособна на системном Roboto.
