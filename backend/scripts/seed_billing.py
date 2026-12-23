"""Идемпотентный сид тарифов: ``python -m scripts.seed_billing`` (cwd=backend/).

Читает ``backend/content/plans.json`` и добавляет отсутствующие тарифы
(FREE/PRO/FAMILY) в ``subscription_plans``. **Существующие строки не
перезаписываются** — цены/лимиты, изменённые через админку/БД, сохраняются.

* ``seed_billing(db)`` — для ``app.db.seed.seed_all``: только ``flush``, без
  ``commit`` (коммитом управляет seed_all; вызов обёрнут в savepoint).
* ``main()`` — автономный запуск: открывает сессию и коммитит.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

# Позволяет запускать как `python scripts/seed_billing.py` и `python -m scripts.seed_billing`.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.services.billing.plans import seed_plans as _seed_plans  # noqa: E402


async def seed_billing(
    db: AsyncSession, *, content_path: str | Path | None = None
) -> dict[str, Any]:
    """Добавить отсутствующие тарифы из content (insert missing only; flush, no commit)."""
    return await _seed_plans(db, content_path=content_path, commit=False)


# Алиас на случай, если seed_all ищет функцию с именем seed_plans.
seed_plans = seed_billing


async def run(content_path: str | None = None) -> int:
    from app.db.session import async_session_factory, dispose_engine

    async with async_session_factory() as session:
        try:
            report = await _seed_plans(session, content_path=content_path, commit=True)
        except (ValueError, FileNotFoundError) as exc:
            print(f"Ошибка content/plans.json: {exc}", file=sys.stderr)
            return 2
    print(
        "Сид тарифов завершён: "
        f"inserted={report['inserted']}, existing={report['existing']}, total={report['total']}"
        + (f", inserted_codes={','.join(report['inserted_codes'])}" if report["inserted_codes"] else "")
    )
    await dispose_engine()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Идемпотентный сид тарифов ExamTutor (insert missing only).")
    parser.add_argument(
        "--content",
        default=None,
        help="Путь к plans.json (по умолчанию backend/content/plans.json).",
    )
    args = parser.parse_args()
    return asyncio.run(run(args.content))


if __name__ == "__main__":
    raise SystemExit(main())
