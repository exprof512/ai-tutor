"""Сверка подписок: ``python -m scripts.billing_reconcile`` (cwd=backend/).

Вызывает ``reconcile_due_subscriptions``:
* истёкшие active/trialing/past_due → ``expired`` (права пересчитываются);
* mock active/trialing с ``auto_renew=True`` и ``cancel_at_period_end=False`` —
  продлеваются: новый succeeded-платёж (mock, сумма из тарифа; placeholder → 0)
  и новый период;
* google_play/manual не продлеваются локально (источник истины — Play/webhook).

Запускается при старте/по расписанию/вручную; админ-эндпоинт
``POST /admin/billing/reconcile`` вызывает ту же функцию.

Примеры:
    python -m scripts.billing_reconcile
    python -m scripts.billing_reconcile --no-mock-renew
    python -m scripts.billing_reconcile --now 2026-12-31T00:00:00Z
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.billing.service import reconcile_due_subscriptions  # noqa: E402


def _parse_now(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


async def run(*, now: datetime | None = None, mock_renew: bool = True) -> int:
    from app.db.session import async_session_factory, dispose_engine

    async with async_session_factory() as session:
        result = await reconcile_due_subscriptions(session, now=now, mock_renew=mock_renew)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    await dispose_engine()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Сверка подписок ExamTutor: продления (mock) и истечения.")
    parser.add_argument("--now", default=None, help="Момент сверки, ISO 8601 UTC (по умолчанию — сейчас).")
    parser.add_argument(
        "--no-mock-renew",
        action="store_true",
        help="Не продлевать mock-подписки (только истечение).",
    )
    args = parser.parse_args()
    try:
        now = _parse_now(args.now)
    except ValueError as exc:
        print(f"Некорректный --now: {exc}", file=sys.stderr)
        return 2
    return asyncio.run(run(now=now, mock_renew=not args.no_mock_renew))


if __name__ == "__main__":
    raise SystemExit(main())
