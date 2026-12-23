"""Drive the Android diagnostic UI for QA: reads current question from local DB,
enters the correct answer via adb, taps «Ответить», repeats until completion.

Test-only helper: it does not change app code. Run with backend venv python while
emulator-5556 is booted and the test user has an active diagnostic session.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
ADB = r"D:\Android\sdk\platform-tools\adb.exe"
SERIAL = "emulator-5556"
PG = json.loads((ROOT / "data/pg_server.json").read_text(encoding="utf-8"))
EMAIL = sys.argv[1] if len(sys.argv) > 1 else "anna2612@example.com"
SHOTS = ROOT / "qa/android/screens"


def adb(*args: str, binary: bool = False):
    proc = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"adb {args}: {proc.stderr.decode('utf-8', 'replace')[:500]}")
    return proc.stdout if binary else proc.stdout.decode("utf-8", "replace")


async def current_question(conn):
    row = await conn.fetchrow(
        """
        SELECT ds.id AS session_id, ds.answered_count, ds.total_questions,
               t.id AS task_id, t.slug, t.answer_format, ta.correct_answer,
               t.choices, t.statement, t.exam_number
        FROM diagnostic_sessions ds
        JOIN users u ON u.id = ds.user_id
        JOIN tasks t ON t.id = ds.current_task_id
        JOIN task_answers ta ON ta.task_id = t.id
        WHERE u.email = $1 AND ds.status = 'in_progress'
        ORDER BY ds.started_at DESC LIMIT 1
        """,
        EMAIL,
    )
    return row


def ui_nodes() -> list[dict]:
    adb("shell", "uiautomator", "dump", "/sdcard/window.xml")
    raw = adb("exec-out", "cat", "/sdcard/window.xml", binary=True)
    if raw[:2] == b"\xff\xfe":
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8", "replace").lstrip("\ufeff")
    text = re.sub(r"^<\?xml[^>]*\?>", "", text).strip()
    root = ET.fromstring(text)
    nodes = []
    for n in root.iter("node"):
        b = n.attrib.get("bounds", "")
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append(
            {
                "text": n.attrib.get("text", ""),
                "cd": n.attrib.get("content-desc", ""),
                "cls": n.attrib.get("class", ""),
                "clickable": n.attrib.get("clickable") == "true",
                "cx": (x1 + x2) // 2,
                "cy": (y1 + y2) // 2,
                "bounds": b,
            }
        )
    return nodes


def tap_node(n: dict):
    adb("shell", "input", "tap", str(n["cx"]), str(n["cy"]))


def find_clickable_text(nodes, text):
    matches = [n for n in nodes if n["text"].strip() == text]
    return matches[0] if matches else None


async def main():
    import asyncpg

    conn = await asyncpg.connect(host="127.0.0.1", port=PG["port"], user="postgres", database="postgres")
    shots = 0
    try:
        for step in range(1, 15):
            q = await current_question(conn)
            if q is None:
                print("No active diagnostic in DB — probably completed. Dumping screen.")
                break
            q = dict(q)
            print(f"Q{q['answered_count'] + 1}/{q['total_questions']} slug={q['slug']} format={q['answer_format']} answer={q['correct_answer']!r}")
            nodes = ui_nodes()
            choices = json.loads(q["choices"]) if isinstance(q["choices"], str) else q["choices"]
            # Verify the UI is showing the expected question number.
            qtext = next((n["text"] for n in nodes if n["text"].startswith("Вопрос ")), "")
            if not qtext or f"Вопрос {q['answered_count'] + 1} из" not in qtext:
                print("  UI not on expected question; waiting/syncing:", qtext or "(no question header)")
                await asyncio.sleep(2)
                nodes = ui_nodes()
                qtext = next((n["text"] for n in nodes if n["text"].startswith("Вопрос ")), "")
                if f"Вопрос {q['answered_count'] + 1} из" not in qtext:
                    print("  still not synced; aborting")
                    break

            if choices:
                target_key = str(q["correct_answer"])
                choice_text = next((c["text"] for c in choices if str(c["key"]) == target_key), "")
                # Tap the option row: locate the short key or the option text and tap nearest clickable ancestor via coordinates.
                opt = find_clickable_text(nodes, target_key) or find_clickable_text(nodes, choice_text)
                # Node text may contain full option text; match startswith.
                if opt is None:
                    opt = next((n for n in nodes if n["text"].strip().startswith(str(choice_text).replace("$", "").strip()[:12])), None)
                if opt is None:
                    print("  choice node not found; nodes:", [(n["text"][:30], n["bounds"]) for n in nodes if n["text"]][:20])
                    break
                tap_node(opt)
                print(f"  tapped choice {target_key}: {opt['text']!r} at {opt['cx']},{opt['cy']}")
                await asyncio.sleep(0.5)
                nodes = ui_nodes()
            else:
                field = next((n for n in nodes if "EditText" in n["cls"]), None)
                if field is None:
                    print("  EditText not found")
                    break
                tap_node(field)
                await asyncio.sleep(0.4)
                answer = str(q["correct_answer"])
                adb("shell", "input", "text", answer)
                await asyncio.sleep(0.6)
                nodes = ui_nodes()
                # Keyboard may resize the screen: re-find the submit button.
            btn = find_clickable_text(nodes, "Ответить")
            if btn is None:
                print("  submit button not found; nodes:", [(n["text"], n["bounds"]) for n in nodes if n["text"]][-12:])
                break
            tap_node(btn)
            print(f"  tapped Ответить at {btn['cx']},{btn['cy']}")
            shots += 1
            await asyncio.sleep(2.5)
            # After the 10th answer the UI moves to the result screen automatically.
            if q["answered_count"] + 1 >= q["total_questions"]:
                break
        # final screen
        await asyncio.sleep(2)
        adb("exec-out", "screencap", "-p", binary=True)
        img = adb("exec-out", "screencap", "-p", binary=True)
        (SHOTS / "11-diagnostic-final.png").write_bytes(img)
        nodes = ui_nodes()
        print("FINAL SCREEN TEXTS:")
        for n in nodes:
            if n["text"]:
                print(" ", n["text"][:100], n["bounds"])
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
