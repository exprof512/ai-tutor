"""Read-only helper: current diagnostic question + correct answer for the test student.

Used only to drive the UI diagnostic quiz in the emulator smoke run. It reads the local
Docker Postgres (DATABASE_URL from .env); it never answers or mutates anything.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(r"D:\Github\exam-tutor")
load_dotenv(ROOT / ".env")


def clean(value):
    if value is None:
        return None
    s = str(value)
    try:
        s.encode("utf-8")
    except Exception:
        pass
    return s


async def main() -> None:
    email = sys.argv[1] if len(sys.argv) > 1 else "ext.student.2312@example.com"
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as c:
        row = (
            await c.execute(
                text(
                    "select ds.id, ds.current_task_id, ds.answered_count, ds.status, ds.expires_at "
                    "from diagnostic_sessions ds join users u on u.id = ds.user_id "
                    "where lower(u.email) = lower(:email) and ds.status = 'in_progress' "
                    "order by ds.started_at desc limit 1"
                ),
                {"email": email},
            )
        ).mappings().first()
        if row is None:
            print(json.dumps({"error": "no in_progress diagnostic for " + email}, ensure_ascii=False))
            await engine.dispose()
            return
        out = {
            "session": str(row["id"]),
            "answered": int(row["answered_count"]),
            "task_id": str(row["current_task_id"]) if row["current_task_id"] else None,
        }
        if row["current_task_id"]:
            t = (
                await c.execute(
                    text(
                        "select slug, statement, answer_format, task_type, correct_answer, choices, exam_number, difficulty "
                        "from tasks where id = :id"
                    ),
                    {"id": row["current_task_id"]},
                )
            ).mappings().first()
            if t:
                out.update(
                    {
                        "slug": t["slug"],
                        "answer_format": t["answer_format"],
                        "task_type": t["task_type"],
                        "correct_answer": t["correct_answer"],
                        "choices": t["choices"],
                        "exam_number": t["exam_number"],
                        "difficulty": t["difficulty"],
                    }
                )
        print(json.dumps(out, ensure_ascii=False, default=str))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
