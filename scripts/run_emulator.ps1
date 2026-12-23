<#
.SYNOPSIS
    Starts the local Android emulator for the examTutor AVD (port 5554 by default).

.DESCRIPTION
    The DSH sandbox cannot write to C:\Users\<user>\.android, so this script keeps
    AVD data and emulator settings inside the repository: data/android/avd and
    data/android. It never touches other AVDs (e.g. "foodai" or "examTutorLead").

    IMPORTANT (verified 2026-12-23, emulator 37.2.12):
      * -gpu swiftshader + -no-window works; -gpu swiftshader_indirect fails with
        "Failed to load opengl32sw".
      * Run the emulator in the FOREGROUND of a managed background job
        (e.g. DSH pwsh run_in_background). Start-Process children die when the
        parent shell exits in this sandbox. Do NOT use `*>` redirection; Tee-Object
        keeps the job alive and writes data/logs/emulator.out.log.
      * adb daemon does not survive between separate tool calls; use
        scripts/wait_emulator.py or prefix each adb call with `adb start-server`.

.EXAMPLE
    # DSH background job (recommended):
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_emulator.ps1
    # Interactive terminal / another shell:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_emulator.ps1 -Background
    # After start, in another call:
    python scripts\wait_emulator.py -p 5554
#>
param(
    [string]$Avd = "examTutor",
    [string]$SdkRoot = $(if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { "D:\Android\sdk" }),
    [int]$Port = 5554,
    [string]$Gpu = "swiftshader",
    [switch]$Windowed,
    [switch]$NoWindow,
    [switch]$Background
)

# Keep "Continue": Windows PowerShell 5 turns adb's stderr banner into a
# terminating NativeCommandError when ErrorActionPreference is "Stop".
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$avdHome = Join-Path $root "data\android\avd"
$emuHome = Join-Path $root "data\android"
$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force -Path $avdHome, $emuHome, $logDir | Out-Null

$emuExe = Join-Path $SdkRoot "emulator\emulator.exe"
$adbExe = Join-Path $SdkRoot "platform-tools\adb.exe"
if (-not (Test-Path $emuExe)) { throw "Android emulator not found: $emuExe" }
if (-not (Test-Path (Join-Path $avdHome "$Avd.ini"))) {
    throw "AVD '$Avd' not found in $avdHome. Run scripts\create_avd.ps1 first."
}

# Redirect all emulator state into the workspace (C:\Users\<user>\.android is read-only here).
$env:ANDROID_SDK_ROOT = $SdkRoot
$env:ANDROID_HOME = $SdkRoot
$env:ANDROID_AVD_HOME = $avdHome
$env:ANDROID_USER_HOME = $emuHome
$env:ANDROID_EMULATOR_HOME = $emuHome
$env:HOME = $emuHome
$env:USERPROFILE = $emuHome

$outLog = Join-Path $logDir "emulator.out.log"
$errLog = Join-Path $logDir "emulator.err.log"
$pidFile = Join-Path $logDir "emulator.pid"

$emuArgs = @(
    "-avd", $Avd,
    "-no-snapshot",
    "-no-audio",
    "-gpu", $Gpu,
    "-no-boot-anim",
    "-no-metrics",
    "-port", "$Port"
)
# Headless by default; -Windowed or -NoWindow accepted for compatibility.
$useNoWindow = -not $Windowed
if ($NoWindow) { $useNoWindow = $true }
if ($useNoWindow) { $emuArgs += "-no-window" }

Push-Location (Join-Path $SdkRoot "emulator")
try {
    $ErrorActionPreference = "SilentlyContinue"
    & $adbExe start-server *> $null
    $ErrorActionPreference = "Continue"

    if ($Background) {
        # Works only from a long-lived interactive terminal. Under DSH use a
        # managed background job with the default foreground mode instead.
        if (Test-Path $outLog) { Remove-Item $outLog -Force -ErrorAction SilentlyContinue }
        if (Test-Path $errLog) { Remove-Item $errLog -Force -ErrorAction SilentlyContinue }
        $proc = Start-Process -FilePath $emuExe -ArgumentList $emuArgs -PassThru `
            -RedirectStandardOutput $outLog -RedirectStandardError $errLog
        Set-Content -Path $pidFile -Value $proc.Id -Encoding ascii
        Write-Host "Emulator started: PID=$($proc.Id) AVD=$Avd port=$Port"
        Write-Host "Logs: $outLog ; $errLog"
        Write-Host "Wait for boot: python scripts\wait_emulator.py -p $Port"
        exit 0
    }

    Write-Host "Running emulator in foreground: AVD=$Avd port=$Port GPU=$Gpu NoWindow=$useNoWindow"
    Write-Host "Log: $outLog"
    # Tee keeps this shell attached for the whole emulator lifetime and logs output.
    & $emuExe @emuArgs 2>&1 | Tee-Object -FilePath $outLog
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
