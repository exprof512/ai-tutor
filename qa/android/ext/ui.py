"""Tiny adb/uiautomator helper for the Android extension smoke run.

Usage (from D:\\Github\\exam-tutor):
  python qa/android/ext/ui.py dump
  python qa/android/ext/ui.py tap "Регистрация"
  python qa/android/ext/ui.py tap "Профиль" --index 1
  python qa/android/ext/ui.py text "ext.student@example.com"
  python qa/android/ext/ui.py key back
  python qa/android/ext/ui.py shot v2-01-auth
  python qa/android/ext/ui.py swipe up
  python qa/android/ext/ui.py scroll "Подписка и тарифы"
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import os
from pathlib import Path

ADB = r"D:\Android\sdk\platform-tools\adb.exe"
SERIAL = os.environ.get("EXAMTUTOR_ADB_SERIAL", "emulator-5556")
DIR = Path(r"D:\Github\exam-tutor\qa\android\ext")


def adb(*args: str, capture: bool = True) -> str:
    cmd = [ADB, "-s", SERIAL, *args]
    if capture:
        p = subprocess.run(cmd, capture_output=True)
        return p.stdout.decode("utf-8", "replace")
    subprocess.run(cmd)
    return ""


def dump() -> ET.Element:
    adb("shell", "uiautomator", "dump", "/sdcard/ext_ui.xml")
    adb("pull", "/sdcard/ext_ui.xml", str(DIR / "ui.xml"))
    for _ in range(3):
        try:
            return ET.parse(DIR / "ui.xml").getroot()
        except Exception:
            time.sleep(0.5)
            adb("shell", "uiautomator", "dump", "/sdcard/ext_ui.xml")
            adb("pull", "/sdcard/ext_ui.xml", str(DIR / "ui.xml"))
    raise SystemExit("cannot parse ui dump")


def all_nodes(root: ET.Element) -> list[ET.Element]:
    return list(root.iter("node"))


def node_text(n: ET.Element) -> str:
    return ((n.get("text") or "") + " " + (n.get("content-desc") or "")).strip()


def visible_texts(root: ET.Element) -> list[str]:
    out = []
    for n in all_nodes(root):
        t = (n.get("text") or "").strip()
        d = (n.get("content-desc") or "").strip()
        if t:
            out.append(t)
        if d and d != t:
            out.append("[" + d + "]")
    return out


def bounds_center(n: ET.Element) -> tuple[int, int]:
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
    if not m:
        return 540, 1200
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def cmd_dump() -> None:
    root = dump()
    for line in visible_texts(root):
        print(line)


def cmd_tap(pattern: str, index: int = 0) -> None:
    root = dump()
    rx = re.compile(pattern)
    matches = [n for n in all_nodes(root) if rx.search(node_text(n))]
    if not matches:
        print("NOT FOUND:", pattern)
        print("\n".join(visible_texts(root)[:60]))
        sys.exit(2)
    matches = sorted(matches, key=lambda n: (bounds_center(n)[1], bounds_center(n)[0]))
    pick = matches[min(index, len(matches) - 1)]
    x, y = bounds_center(pick)
    print(f"tap {pattern!r} -> {node_text(pick).strip()!r} at {x},{y} (of {len(matches)})")
    adb("shell", "input", "tap", str(x), str(y))


def cmd_tapxy(x: int, y: int) -> None:
    adb("shell", "input", "tap", str(x), str(y))


def cmd_text(value: str) -> None:
    escaped = value.replace(" ", "%s")
    adb("shell", "input", "text", escaped)


def cmd_key(key: str) -> None:
    adb("shell", "input", "keyevent", key)


def cmd_shot(name: str) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    adb("shell", "screencap", "-p", "/sdcard/ext_shot.png")
    dest = DIR / (name if name.endswith(".png") else name + ".png")
    adb("pull", "/sdcard/ext_shot.png", str(dest))
    print("shot:", dest)


def cmd_swipe(direction: str, distance: int = 1200) -> None:
    if direction == "up":
        adb("shell", "input", "swipe", "540", "1800", "540", str(1800 - distance), "350")
    elif direction == "down":
        adb("shell", "input", "swipe", "540", "700", "540", str(700 + distance), "350")
    elif direction == "refresh":
        adb("shell", "input", "swipe", "540", "600", "540", "1900", "300")


def cmd_scroll(pattern: str, max_steps: int = 8) -> None:
    rx = re.compile(pattern)
    for step in range(max_steps):
        root = dump()
        if any(rx.search(node_text(n)) for n in all_nodes(root)):
            print("found at step", step)
            return
        adb("shell", "input", "swipe", "540", "1800", "540", "700", "350")
        time.sleep(0.8)
    print("NOT FOUND after scroll:", pattern)
    print("\n".join(visible_texts(dump())[:50]))


def cmd_clear() -> None:
    """Clear focused text field: select all + delete (KEYCODE_MOVE_END, 30 deletes is slow)."""
    adb("shell", "input", "keycombination", "113", "29")  # CTRL+A
    adb("shell", "input", "keyevent", "67")


def cmd_wait(pattern: str, timeout: float = 30.0) -> None:
    rx = re.compile(pattern)
    deadline = time.time() + timeout
    while time.time() < deadline:
        root = dump()
        if any(rx.search(node_text(n)) for n in all_nodes(root)):
            print("appeared:", pattern)
            return
        time.sleep(1.5)
    print("TIMEOUT waiting for:", pattern)
    print("\n".join(visible_texts(dump())[:60]))
    sys.exit(3)


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    args = [a for a in sys.argv[2:] if not a.startswith("--")]
    index = 0
    if "--index" in sys.argv:
        index = int(sys.argv[sys.argv.index("--index") + 1])
    if cmd == "dump":
        cmd_dump()
    elif cmd == "tap":
        cmd_tap(args[0], index)
    elif cmd == "tapxy":
        cmd_tapxy(int(args[0]), int(args[1]))
    elif cmd == "text":
        cmd_text(args[0])
    elif cmd == "key":
        cmd_key(args[0])
    elif cmd == "shot":
        cmd_shot(args[0])
    elif cmd == "swipe":
        cmd_swipe(args[0])
    elif cmd == "scroll":
        cmd_scroll(args[0])
    elif cmd == "clear":
        cmd_clear()
    elif cmd == "wait":
        cmd_wait(args[0])
    else:
        raise SystemExit("unknown command: " + cmd)


if __name__ == "__main__":
    main()
