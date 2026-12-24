# Подготовка к публикации в RuStore и Google Play (Release 1.0)

> **Статус на 2026-12-24: приложение НЕ опубликовано и НЕ отправлено на модерацию.** Аккаунты
> RuStore/Google Play не создавались, release-ключ подписи не создан, домен/HTTPS и публичные
> privacy/support/delete URL отсутствуют, юридические документы — черновики с placeholders.
> Ниже — честный чек-лист и инструкции; не считать пункт выполненным без фактического действия.
> **Не публикуйте приложение без отдельного разрешения владельца.**

> **Текущий стенд (2026-12-24):** `http://194.226.121.192/` (ВМ в РФ, Ubuntu 26.04, fastembed RAG,
> DeepSeek live, `APP_ENV=staging`, `BILLING_ENABLED=false`, backup/restore и reboot проверены).
> Внутренний staging APK: `http://194.226.121.192/admin/assets/ekzamtutor-1.0.0-staging.apk`
> (SHA-256 `88bfadf4…62a406`). Прежняя ВМ `185.37.228.128` очищена. Это по-прежнему **не
> production** и не готовый к магазинам артефакт.

## 1. Идентичность и сборка

| Параметр | Значение Release 1.0 |
|---|---|
| Пользовательское имя | «ЭкзамТьютор — подготовка к ОГЭ и ЕГЭ»; launcher label — «ЭкзамТьютор» |
| applicationId (production) | `ru.examtutor.app` — **не менялся** |
| staging applicationId | `ru.examtutor.app.staging` (только внутренний тест; не для магазинов) |
| package/namespace | `ru.examtutor.app` (внутренние class/package имена `examTutor` сохранены) |
| versionCode | `10000` (выше внутренних сборок с `1`); для следующих релизов увеличивать |
| versionName | `1.0.0` (staging: `1.0.0-staging`) |
| compileSdk / targetSdk / minSdk | 35 / 35 / 26 (Android 8.0+) |
| Permissions | `INTERNET`, `ACCESS_NETWORK_STATE` (+ служебный `…DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION` от AndroidX); геолокация/контакты/камера/фото/уведомления не запрашиваются |
| Release network | HTTPS only (`src/main/res/xml/network_security_config.xml`, cleartext=false); HTTP-IP разрешён только в `debug`/`staging` |
| Debug-настройки | `BuildConfig.DEBUG` logging — только debug; release `isDebuggable=false`, `allowBackup=false` |
| Подпись | **release-ключ ещё не создан**; `debug.keystore` — только для debug/staging, не для магазинов |
| Монетизация | платежи/подписки отключены (`BILLING_ENABLED=false`), IAP/биллинг-SDK нет |

### Артефакты

Собираются в `android/app/build/outputs/…` и копируются в `dist/` (см. `dist/SHA256SUMS`):

| Файл | Подпись | Назначение | Публиковать? |
|---|---|---|---|
| `dist/ekzamtutor-1.0.0-staging.apk` | debug-ключ | внутренний тест на ВМ по HTTP-IP; `applicationIdSuffix=.staging` | **Нет** (не для магазинов) |
| `dist/ekzamtutor-1.0.0-release-unsigned.apk` | **нет** | проверка release-сборки; URL не задан (configuration pending) | **Нет** |
| `dist/ekzamtutor-1.0.0-release-unsigned.aab` | **нет** | проверка AAB-сборки; URL не задан | **Нет** |

**Почему release-артефакты не готовы к загрузке:** без домена нельзя задать HTTPS `API_BASE_URL`
(в сборке без URL приложение показывает «Сервер приложения пока не настроен» и не обращается к
сети); без release-ключа Google Play/RuStore не примут подпись. Это осознанные блокеры, а не
«готовая публикация». После появления домена и ключа пересоберите:

```powershell
$env:EXAMTUTOR_RELEASE_STORE_FILE     = "C:\secure\ekzamtutor-release.jks"
$env:EXAMTUTOR_RELEASE_STORE_PASSWORD = "<из менеджера паролей>"
$env:EXAMTUTOR_RELEASE_KEY_ALIAS      = "ekzamtutor"
$env:EXAMTUTOR_RELEASE_KEY_PASSWORD   = "<из менеджера паролей>"
cd android
.\gradlew.bat --no-daemon --no-watch-fs :app:bundleRelease :app:assembleRelease `
  "-Pexamtutor.apiBaseUrl=https://<ВАШ_ДОМЕН>/api/v1/"
```

Gradle отклоняет `http://` для release; release-сборка без `examtutor.apiBaseUrl` — только
«configuration pending» (warning в логе). `BuildConfig.API_BASE_URL` — единый параметр для всех
вариантов; также читается `EXAMTUTOR_API_BASE_URL` из env.

## 2. Release-ключ подписи (безопасный процесс)

**Не менять существующие ключи без согласования.** В репозитории сейчас только
`android/debug.keystore` (debug/staging); release-ключ отсутствует. Не создавайте его в
автоматическом режиме и не коммитьте в git.

1. На доверенном компьютере выполните `scripts/release/create_release_keystore.ps1` (интерактивно
   запросит пароли, создаст `ekzamtutor-release.jks` **вне репозитория**, например
   `C:\secure\ekzamtutor-signing\`). Скрипт можно не запускать, если ключ уже есть.
2. Пароли и alias сохраните в корпоративном менеджере паролей/офлайн-сейфе; не отправляйте в чат,
   git, `.env`, APK, CI-логи. Сделайте ≥2 защищённые резервные копии keystore + паролей в разных
   местах. **Потеря ключа = невозможность обновлять приложение** (если не используется Play App
   Signing с восстановлением ключа загрузки).
3. Для Google Play рекомендуется **Play App Signing**: загружаемый ключ (upload key) — ваш
   release-ключ; ключ подписи приложения хранит Google. Не загружайте keystore в репозиторий или
   публичные хранилища.
4. Проверьте подпись после сборки:
   ```powershell
   & "C:\Android\build-tools\34.0.0\apksigner.bat" verify --verbose --print-certs `
       dist\ekzamtutor-1.0.0-release.apk
   jarsigner -verify -verbose -certs dist\ekzamtutor-1.0.0-release.aab
   ```
   Ожидается release-сертификат (не `Android Debug`); для AAB — не `jar is unsigned`.
5. RuStore: примите их актуальные требования к подписи APK/AAB на момент публикации (проверять в
   консоли RuStore); AAB/APK должен быть подписан release-ключом. Не загружайте debug/staging APK.
6. При смене ключа/потере — остановиться и согласовать с владельцем; не переподписывать
   опубликованные версии другим ключом.

## 3. Google Play — что подготовить в консоли

Проверять актуальные требования Play Console на дату публикации; ниже — минимальный план.

- **Аккаунт разработчика** (владелец), плата за регистрацию — не выполнялась.
- **App content:** название «ЭкзамТьютор — подготовка к ОГЭ и ЕГЭ» (лимит 30 символов проверить в
  консоли; при необходимости «ЭкзамТьютор: ОГЭ и ЕГЭ»), краткое/полное описание на русском,
  иконка, feature graphic, скриншоты (взять из `qa/android/ext/r1-*` и `docs/assets/` после
  финального прогона), категория «Образование».
- **Data safety:** заполнить по [`PRIVACY_DATA_MAP.md`](PRIVACY_DATA_MAP.md): собираются email,
  имя/ник, учебные данные, сообщения тьютору, обращения/отзывы; передача учебного контекста в
  DeepSeek (внешний провайдер); нет рекламы, нет продаж данных, нет геолокации/контактов; удаление
  аккаунта — в приложении (`Профиль → Удалить аккаунт`) и по инструкции; шифрование при передаче
  (HTTPS) — только после production; бэкапы/retention уточнить. **Не заявлять «данные не
  собираются»** — это неверно.
- **Privacy policy URL:** публичный HTTPS URL политики на домене — **нет** (домен/юрист pending).
  Черновик — [`PRIVACY_POLICY_DRAFT.md`](PRIVACY_POLICY_DRAFT.md); нельзя публиковать как
  действующую политику до заполнения реквизитов и юридической проверки.
- **Account deletion URL:** Google Play требует публичную страницу удаления (web) и in-app путь.
  In-app путь реализован (см. [`ACCOUNT_DELETION.md`](ACCOUNT_DELETION.md)); веб-страница не
  размещена (домена нет) — **блокер**.
- **Возрастная категория / target audience:** приложение для школьников 14–18 и родителей;
  содержит ИИ-контент; заполнить анкету IARC/Play age rating; отметить, что ИИ может ошибаться,
  есть жалобы на ответ ИИ и поддержка. Возрастной gate/согласие законного представителя в 1.0 не
  реализованы — юридический блокер (см. `PRIVACY_POLICY_DRAFT.md` §0).
- **AI-generated content:** описать, что тьютор использует DeepSeek; есть дисклеймеры, лимиты,
  жалоба на ответ ИИ (`AI-жалоба`→тикет), поддержка, модерация через админку; нет потоковой
  генерации/медиа. Проверить актуальные требования Play к AI-приложениям (в т.ч. отчёт об
  ошибочном/неподходящем контенте) и отразить в анкете; не заявлять 100% точность.
- **Support URL/email:** в приложении есть обращения/поддержка; публичный email/URL — placeholder
  в [`SUPPORT_CONTACTS.md`](SUPPORT_CONTACTS.md); **блокер** до заполнения реальных контактов.
- **Ads/IAP:** рекламы нет; встроенных покупок/подписок в 1.0 нет; не добавлять IAP-декларации.
- **App bundle:** загрузить подписанный AAB; включить Play App Signing; проверить pre-launch report
  (не выполнялось).
- **Контент:** возрастные ограничения, политика конфиденциальности, удаление аккаунта; не
  отправлять на модерацию без разрешения владельца.

## 4. RuStore — что подготовить

Актуальные правила RuStore проверять в консоли/документации на дату публикации. Минимум:

- Зарегистрировать аккаунт разработчика (владелец; не выполнялось), заполнить карточку приложения:
  название, описание, категория, возрастной рейтинг, иконка/скриншоты, поддерживаемые устройства.
- **APK или AAB, подписанный release-ключом**; RuStore принимает APK/AAB (проверить актуальные
  требования и минимальный targetSdk на дату публикации; сейчас targetSdk 35).
- **Политика конфиденциальности** (HTTPS URL после домена), **пользовательское соглашение**,
  **согласие на обработку ПДн** — черновики готовы, юридическая проверка/реквизиты pending.
- **Удаление аккаунта/данных**: описать in-app путь и сроки; RuStore может требовать ссылку/форму.
- **Возрастная маркировка** (0+/6+/12+/16+/18+ по правилам RuStore/РКН) и предупреждение о
  ИИ-контенте; целевая аудитория — школьники/родители.
- **Поддержка**: валидный email/URL/канал; сейчас только in-app обращения + placeholders.
- **Проверка приложения модерацией**: возраст, ПДн несовершеннолетних, AI-контент, платежи
  отсутствуют.
- Не отправлять сборку в RuStore без разрешения владельца; не покупать продвижение/сервисы.

## 5. Проверки перед загрузкой (фактические/запланированные)

Уже проверено (2026-12-24):

- staging APK устанавливается и запускается на эмуляторе Android 15 (проверено на RF-стенде 194.226.121.192: fastembed RAG, backup/restore, reboot); вход в аккаунт,
  профиль без биллинга, история, удаление диалога тьютора (backend + UI) — см. `TESTING.md §11/§12`.
- `aapt2 dump badging`: package `ru.examtutor.app` (release) / `.staging`; versionCode `10000`;
  versionName `1.0.0` / `1.0.0-staging`; label «ЭкзамТьютор»; permissions только INTERNET/
  ACCESS_NETWORK_STATE (+ AndroidX internal). `apksigner verify`: staging подписан debug-ключом;
  release APK без подписи; AAB `jar is unsigned`.
- Release network config: cleartext=false; debug/staging разрешают HTTP только для
  `194.226.121.192`/`185.37.228.128`/`10.0.2.2`/localhost (release — только HTTPS).
- Секреты: в `android/` нет DeepSeek/JWT/паролей; `local.properties` и keystore не коммитятся
  (кроме проектного debug.keystore, не секрета).

Ещё нужно сделать до магазинов:

- [ ] Домен + HTTPS + production-стенд; пересобрать release с `https://<домен>/api/v1/`.
- [ ] Создать/получить release-ключ; подписать APK/AAB; проверить `apksigner`/`jarsigner`.
- [ ] Утвердить юристом политику/оферту/согласия; заполнить реквизиты/email; разместить публичные
      URL (privacy, support, account deletion).
- [ ] Прогнать release-APK/AAB на реальном устройстве/эмуляторе (установка, вход, ИИ, удаление
      аккаунта, удаление диалога, 402-лимит, светлая/тёмная тема, поворот/фон, back).
- [ ] Проверить AAB через `bundletool`/Play pre-launch report; провести ручной сценарий модерации
      (возраст, AI-контент, жалобы).
- [ ] Заполнить Data safety/возрастные анкеты; проверить актуальные требования Play/RuStore.
- [ ] Получить явное разрешение владельца на публикацию; загрузить в консоли; не публиковать
      автоматически.
