<#
.SYNOPSIS
    Builds the ExamTutor debug APK and copies it to dist\Examtutor-debug.apk.

.DESCRIPTION
    Uses a workspace-local Gradle home on this machine (C:\Users\<user>\.gradle may be
    read-only under the DSH sandbox) and disables Gradle's native file watcher
    (--no-watch-fs), which is required in that sandbox. On a normal developer machine
    you can simply run .\gradlew.bat assembleDebug.
#>
param(
    [string]$GradleUserHome = (Join-Path (Split-Path -Parent $PSScriptRoot) "data\gradle-home"),
    [string]$AndroidSdk = $(if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { "C:\Android" }),
    [string]$ApiBaseUrl = "http://10.0.2.2:8000/api/v1/"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$android = Join-Path $root "android"
$tmp = Join-Path $root "data\tmp"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null

$env:GRADLE_USER_HOME = $GradleUserHome
$env:ANDROID_HOME = $AndroidSdk
$env:ANDROID_SDK_ROOT = $AndroidSdk
$env:TMP = $tmp
$env:TEMP = $tmp

Push-Location $android
try {
    & .\gradlew.bat --no-daemon --no-watch-fs assembleDebug "-Pexamtutor.apiBaseUrl=$ApiBaseUrl"
    if ($LASTEXITCODE -ne 0) { throw "Gradle build failed with exit code $LASTEXITCODE" }
    $apk = Join-Path $android "app\build\outputs\apk\debug\app-debug.apk"
    if (-not (Test-Path $apk)) { throw "APK not found at $apk" }
    $dist = Join-Path $root "dist"
    New-Item -ItemType Directory -Force -Path $dist | Out-Null
    Copy-Item $apk (Join-Path $dist "Examtutor-debug.apk") -Force
    Write-Host "APK: $(Join-Path $dist 'Examtutor-debug.apk')"
} finally {
    Pop-Location
}
