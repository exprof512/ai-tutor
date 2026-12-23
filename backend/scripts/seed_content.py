"""Идемпотентный сид контента: ``python -m scripts.seed_content`` (cwd=backend/).

Загружает темы, задания, эталоны, источники и RAG-метаданные из backend/content.
Эмбеддинги/Qdrant не индексируются — это делает ``scripts.ingest_fipi`` (ai-rag).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Позволяет запускать как `python scripts/seed_content.py` из backend/.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.seed import ContentValidationError, seed_all  # noqa: E402
from app.db.session import async_session_factory, dispose_engine  # noqa: E402


async def run(content_dir: str | None, *, include_rag: bool = True) -> int:
    async with async_session_factory() as session:
        try:
            report = await seed_all(session, content_dir, include_rag=include_rag, commit=True)
        except (ContentValidationError, FileNotFoundError, ValueError) as exc:
            print(f"Ошибка контента: {exc}", file=sys.stderr)
            return 2
    print(
        "Сид завершён: "
        f"subjects={report.subjects}, exams={report.exams}, topics={report.topics}, "
        f"tasks={report.tasks}, task_answers={report.task_answers}, "
        f"task_sources={report.task_sources}, rag_documents={report.rag_documents}, "
        f"rag_chunks={report.rag_chunks}"
    )
    for warning in report.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    if report.skipped_rag:
        print("RAG-метаданные пропущены (файлы ещё не готовы).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Идемпотентный сид контента ExamTutor.")
    parser.add_argument("--content-dir", default=None, help="Каталог контента (по умолчанию backend/content).")
    parser.add_argument("--skip-rag", action="store_true", help="Не загружать RAG-метаданные.")
    args = parser.parse_args()

    async def _main() -> int:
        try:
            return await run(args.content_dir, include_rag=not args.skip_rag)
        finally:
            await dispose_engine()

    return asyncio.run(_main())


if __name__ == "__main__":
    raise SystemExit(main())
