# =============================================================================
# ЭкзамТьютор — безопасное создание release-keystore (НЕ запускается автоматически)
# =============================================================================
# Запускать ТОЛЬКО вручную владельцем на доверенном компьютере, после согласования.
# Скрипт не коммитит ключ, не печатает пароли, не сохраняет их в файл и не отправляет
# ничего в сеть. Keystore создаётся вне репозитория (по умолчанию ~/exam-tutor-signing).
# Потеря key/keystore = невозможность обновлять приложение в магазинах — сделайте
# защищённые резервные копии (минимум в двух местах) вместе с паролями.
#
# Usage:
#   pwsh -File scripts/release/create_release_keystore.ps1
#   pwsh -File scripts/release/create_release_keystore.ps1 -OutDir C:\secure\ekzamtutor-signing -Alias ekzamtutor
# Затем задайте переменные окружения для Gradle:
#   EXAMTUTOR_RELEASE_STORE_FILE, EXAMTUTOR_RELEASE_STORE_PASSWORD,
#   EXAMTUTOR_RELEASE_KEY_ALIAS, EXAMTUTOR_RELEASE_KEY_PASSWORD
# (пароли — из менеджера паролей; не в .env/репозитории/чатах).
# =============================================================================
[CmdletBinding()]
param(
    [string]$OutDir = (Join-Path $HOME 'exam-tutor-signing'),
    [string]$Alias = 'ekzamtutor',
    [string]$Dname = 'CN=EkzamTyutor, OU=Mobile, O=EkzamTyutor, L=Moscow, C=RU',
    [int]$ValidityDays = 10000,
    [int]$KeySize = 4096
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$resolvedOut = [System.IO.Path]::GetFullPath($OutDir)
if ($resolvedOut.StartsWith($repoRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Keystore нельзя создавать внутри репозитория. Укажите -OutDir вне $repoRoot (например, C:\secure\exam-tutor-signing)."
}
$keystore = Join-Path $resolvedOut 'ekzamtutor-release.jks'
if (Test-Path $keystore) {
    throw "Файл уже существует: $keystore. Не перезаписывайте существующий ключ без согласования; используйте его или укажите новый -OutDir."
}

$keytoolCmd = Get-Command keytool -ErrorAction SilentlyContinue
if (-not $keytoolCmd) {
    $candidates = @(
        (Join-Path $env:JAVA_HOME 'bin\keytool.exe'),
        'C:\Program Files\Android\Android Studio\jbr\bin\keytool.exe',
        'C:\Program Files\Java\latest\bin\keytool.exe'
    ) | Where-Object { $_ -and (Test-Path $_) }
    if ($candidates.Count -eq 0) {
        throw 'keytool не найден. Установите JDK 17+ (или Android Studio) и повторите; путь можно добавить в PATH.'
    }
    $keytool = $candidates[0]
} else {
    $keytool = $keytoolCmd.Source
}

function Read-Password([string]$prompt) {
    $sec = Read-Host -Prompt $prompt -AsSecureString
    $b = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { return [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }
    finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

Write-Host 'ВНИМАНИЕ: создаётся НОВЫЙ release-ключ. Не заменяйте им уже используемый ключ без согласования.' -ForegroundColor Yellow
Write-Host "Keystore: $keystore" -ForegroundColor Cyan
Write-Host "Alias: $Alias; RSA $KeySize; срок $ValidityDays дней; Dname: $Dname"
$storePass = Read-Password 'Пароль keystore (мин. 12 символов)'
if ($storePass.Length -lt 12) { throw 'Пароль keystore слишком короткий (нужно ≥12 символов).' }
$keyPass = Read-Password 'Пароль ключа (можно тот же; мин. 12 символов)'
if ($keyPass.Length -lt 12) { throw 'Пароль ключа слишком короткий (нужно ≥12 символов).' }

New-Item -ItemType Directory -Force -Path $resolvedOut | Out-Null
try {
    # Пароли передаются keytool как аргументы процесса; не выводятся в консоль этим скриптом.
    & $keytool -genkeypair -v `
        -keystore $keystore -storetype PKCS12 `
        -alias $Alias -keyalg RSA -keysize $KeySize -validity $ValidityDays `
        -dname $Dname -storepass $storePass -keypass $keyPass 2>&1 |
        Where-Object { $_ -notmatch 'storepass|keypass' } | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { throw "keytool завершился с кодом $LASTEXITCODE" }
    & $keytool -list -keystore $keystore -storepass $storePass 2>&1 |
        Where-Object { $_ -notmatch 'storepass|keypass' } | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось проверить созданный keystore.' }
    Write-Host ''
    Write-Host 'ГОТОВО. Keystore создан вне репозитория.' -ForegroundColor Green
    Write-Host "  $keystore"
    Write-Host 'Сделайте защищённые резервные копии keystore и паролей (менеджер паролей + офлайн-сейф).'
    Write-Host 'Gradle-переменные (задавать в защищённой сессии, не коммитить):'
    Write-Host '  EXAMTUTOR_RELEASE_STORE_FILE=<путь к .jks>'
    Write-Host '  EXAMTUTOR_RELEASE_STORE_PASSWORD=<пароль keystore>'
    Write-Host "  EXAMTUTOR_RELEASE_KEY_ALIAS=$Alias"
    Write-Host '  EXAMTUTOR_RELEASE_KEY_PASSWORD=<пароль ключа>'
    Write-Host 'Проверка подписи: apksigner verify --verbose --print-certs <apk>; jarsigner -verify -verbose -certs <aab>.'
} catch {
    Write-Error "Ошибка создания keystore: $($_.Exception.Message)"
    exit 1
}
