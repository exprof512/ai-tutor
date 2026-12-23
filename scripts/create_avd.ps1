<#
.SYNOPSIS
    Creates (idempotently) the examTutor AVD in the workspace-local AVD home.

.DESCRIPTION
    Uses the system image system-images;android-35;google_apis;x86_64 from the
    emulator SDK (D:\Android\sdk). Existing AVDs such as "foodai" are never touched.
    AVD files live in data/android/avd (gitignored), because the sandbox cannot
    write to C:\Users\<user>\.android.
#>
param(
    [string]$Avd = "examTutor",
    [string]$SdkRoot = $(if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { "D:\Android\sdk" }),
    [string]$Image = "system-images;android-35;google_apis;x86_64",
    [string]$Device = "pixel_6",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$avdHome = Join-Path $root "data\android\avd"
$emuHome = Join-Path $root "data\android"
New-Item -ItemType Directory -Force -Path $avdHome, $emuHome | Out-Null

$env:ANDROID_SDK_ROOT = $SdkRoot
$env:ANDROID_HOME = $SdkRoot
$env:ANDROID_AVD_HOME = $avdHome
$env:ANDROID_USER_HOME = $emuHome

$avdManager = Join-Path $SdkRoot "cmdline-tools\latest\bin\avdmanager.bat"
if (-not (Test-Path $avdManager)) { throw "avdmanager not found: $avdManager" }

if ((Test-Path (Join-Path $avdHome "$Avd.ini")) -and -not $Force) {
    Write-Host "AVD '$Avd' already exists in $avdHome (use -Force to recreate)."
    exit 0
}

'no' | & $avdManager create avd --name $Avd --package $Image --device $Device --force 2>&1 | Write-Host
if ($LASTEXITCODE -ne 0) { throw "avdmanager failed with exit code $LASTEXITCODE" }

$ini = Join-Path $avdHome "$Avd.ini"
if (-not (Test-Path $ini)) { throw "AVD was not created: $ini missing" }
Write-Host "Created AVD '$Avd' at $avdHome"
& $avdManager list avd
