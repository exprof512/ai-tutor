#!/usr/bin/env python
"""Wait for the ExamTutor Android emulator to finish booting and keep it awake.

Starts the adb server itself (the DSH sandbox reaps the adb daemon between tool
calls), waits for ``sys.boot_completed=1``, then configures stay-awake,
screen timeout, animations off and (optionally) unlocks the screen.

Usage:
    python scripts/wait_emulator.py                 # wait for emulator-5554
    python scripts/wait_emulator.py -s emulator-5556 -p 5556
    python scripts/wait_emulator.py --unlock --screenshot data/screenshots/home.png
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SDK = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME") or r"D:\Android\sdk"
DEFAULT_ADB = os.environ.get("ADB_EXE") or str(Path(DEFAULT_SDK) / "platform-tools" / "adb.exe")


def adb(adb_exe: str, serial: str | None, *args: str, timeout: int = 20) -> subprocess.CompletedProcess:
    cmd = [adb_exe]
    if serial:
        cmd += ["-s", serial]
    cmd += list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-s", "--serial", default="emulator-5554", help="adb serial (default: emulator-5554)")
    parser.add_argument("-p", "--port", type=int, default=5554, help="emulator console port (default: 5554)")
    parser.add_argument("--adb", default=DEFAULT_ADB, help="path to adb executable")
    parser.add_argument("--timeout", type=int, default=300, help="boot timeout in seconds")
    parser.add_argument("--unlock", action="store_true", help="wake + dismiss keyguard + press Home")
    parser.add_argument("--screenshot", default="", help="save a PNG screenshot to this path after boot")
    parser.add_argument("--no-tweaks", action="store_true", help="do not change animations/stay-awake settings")
    args = parser.parse_args()

    adb_exe = args.adb
    if not Path(adb_exe).exists():
        found = shutil.which("adb")
        if not found:
            print(f"FAIL: adb not found at {adb_exe}", file=sys.stderr)
            return 2
        adb_exe = found

    serial = args.serial
    # Start the daemon and register the emulator port (adb usually discovers it).
    adb(adb_exe, None, "start-server", timeout=30)
    status = adb(adb_exe, None, "devices").stdout
    if serial not in status:
        adb(adb_exe, None, "connect", f"127.0.0.1:{args.port}", timeout=10)

    deadline = time.time() + args.timeout
    last = ""
    while time.time() < deadline:
        devices = adb(adb_exe, None, "devices").stdout
        if serial not in devices:
            time.sleep(2)
            continue
        proc = adb(adb_exe, serial, "shell", "getprop", "sys.boot_completed", timeout=10)
        boot = proc.stdout.strip()
        anim = adb(adb_exe, serial, "shell", "getprop", "init.svc.bootanim", timeout=10).stdout.strip()
        state = f"boot_completed={boot!r} bootanim={anim!r}"
        if state != last:
            print(f"[{time.strftime('%H:%M:%S')}] {serial}: {state}", flush=True)
            last = state
        if boot == "1":
            break
        time.sleep(3)
    else:
        print(f"FAIL: {serial} did not finish booting in {args.timeout}s", file=sys.stderr)
        print(adb(adb_exe, None, "devices").stdout, file=sys.stderr)
        return 1

    if not args.no_tweaks:
        adb(adb_exe, serial, "shell", "svc", "power", "stayon", "true")
        adb(adb_exe, serial, "shell", "settings", "put", "system", "screen_off_timeout", "2147483647")
        for prop in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"):
            adb(adb_exe, serial, "shell", "settings", "put", "global", prop, "0")
        adb(adb_exe, serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP")

    if args.unlock:
        adb(adb_exe, serial, "shell", "wm", "dismiss-keyguard")
        adb(adb_exe, serial, "shell", "input", "keyevent", "KEYCODE_HOME")
        time.sleep(2)

    size = adb(adb_exe, serial, "shell", "wm", "size").stdout.strip().replace("\r", "").replace("\n", " ")
    release = adb(adb_exe, serial, "shell", "getprop", "ro.build.version.release").stdout.strip()
    print(f"OK: {serial} booted (Android {release}, {size})")

    if args.screenshot:
        out = Path(args.screenshot)
        out.parent.mkdir(parents=True, exist_ok=True)
        # Binary-safe capture: never use PowerShell '>' redirection for screencap.
        raw = subprocess.run(
            [adb_exe, "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=30
        ).stdout
        if not raw.startswith(b"\x89PNG"):
            print("FAIL: screencap did not return PNG data", file=sys.stderr)
            return 1
        out.write_bytes(raw)
        print(f"Screenshot: {out} ({len(raw)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
