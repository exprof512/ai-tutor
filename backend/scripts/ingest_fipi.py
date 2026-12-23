"""CLI ingestion RAG-корпуса ФИПИ 2027 → PostgreSQL + Qdrant.

Запуск из ``backend/`` (нужны применённые миграции и Qdrant local/remote):

    .\\.venv\\Scripts\\python.exe -m scripts.ingest_fipi --dry-run
    .\\.venv\\Scripts\\python.exe -m scripts.ingest_fipi --recreate
    .\\.venv\\Scripts\\python.exe -m scripts.ingest_fipi --skip-db          # только Qdrant
    .\\.venv\\Scripts\\python.exe -m scripts.ingest_fipi --warmup-only      # скачать/прогреть модель

Флаги:
  --content-dir PATH   каталог с rag_documents.json / rag_chunks.jsonl (default: backend/content)
  --recreate           удалить и пересоздать коллекцию Qdrant (убирает устаревшие точки)
  --dry-run            только загрузка+валидация, без записи
  --skip-db            не писать rag_documents/rag_chunks в PostgreSQL
  --skip-qdrant        не считать эмбеддинги и не писать в Qdrant (тогда только БД)
  --warmup-only        загрузить/скачать fastembed-модель и выйти
  --raw-dir PATH       каталог исходников ФИПИ для проверки sha256 (default: авто)
  --no-verify-sha      не проверять sha256 исходников
  --strict             длина чанка вне 300–1200 — ошибка (а не warning)
  --json               напечатать отчёт в JSON

Коды выхода: 0 — успех, 1 — ошибка валидации/БД/Qdrant/эмбеддингов,
2 — ошибка аргументов/запуска.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _ensure_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # pragma: no cover
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ingest_fipi",
        description="Ingestion проверенного RAG-корпуса ФИПИ 2027 (PostgreSQL + Qdrant).",
    )
    parser.add_argument("--content-dir", default=None, help="Каталог контента (default: backend/content)")
    parser.add_argument("--recreate", action="store_true", help="Пересоздать коллекцию Qdrant")
    parser.add_argument("--dry-run", action="store_true", help="Только валидация, без записи")
    parser.add_argument("--skip-db", action="store_true", help="Не писать в PostgreSQL")
    parser.add_argument("--skip-qdrant", action="store_true", help="Не писать в Qdrant/не считать эмбеддинги")
    parser.add_argument("--warmup-only", action="store_true", help="Только загрузить/прогреть модель эмбеддингов")
    parser.add_argument("--raw-dir", default=None, help="Каталог исходных PDF ФИПИ для sha256")
    parser.add_argument("--no-verify-sha", action="store_true", help="Не проверять sha256 исходников")
    parser.add_argument("--strict", action="store_true", help="Строгая проверка длин чанков (300–1200)")
    parser.add_argument("--json", action="store_true", help="Вывести отчёт в JSON")
    parser.add_argument("--verbose", action="store_true", help="Подробные логи")
    return parser


async def _run(args: argparse.Namespace) -> int:
    from app.services.rag.ingest import run_ingest, summary_lines

    log_fn = (lambda m: print(m, flush=True)) if not args.json else (lambda m: None)
    try:
        report = await run_ingest(
            content_dir=args.content_dir,
            recreate=args.recreate,
            dry_run=args.dry_run,
            skip_db=args.skip_db,
            skip_qdrant=args.skip_qdrant,
            warmup_only=args.warmup_only,
            raw_dir=args.raw_dir,
            verify_sha=not args.no_verify_sha,
            strict_chunk_lengths=args.strict,
            log=log_fn,
        )
    finally:
        # Закрываем engine backend-core, чтобы процесс завершился без warning-ов.
        try:
            from app.db.session import engine

            await engine.dispose()
        except Exception:  # noqa: BLE001
            pass
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print("\n".join(summary_lines(report)))
    return 0 if report.ok else 1


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdout()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse: --help / ошибка аргументов
        return int(exc.code or 0)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:  # pragma: no cover
        print("Прервано пользователем.", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"Критическая ошибка ingestion: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
