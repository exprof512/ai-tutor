"""Безопасный CSV-экспорт для админ-панели (UTF-8 BOM, защита от formula injection)."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timezone
from typing import Any, Iterable, Sequence
from uuid import UUID

from starlette.responses import StreamingResponse

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _iso(value: datetime | date | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value.isoformat()


def safe_csv_cell(value: Any) -> str:
    """Строковое представление ячейки; строки с формульными префиксами экранируются."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime, date)):
        return _iso(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (dict, list, tuple)):
        import json

        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    elif isinstance(value, float):
        text = f"{value:.6f}".rstrip("0").rstrip(".") if value == value else ""
    else:
        text = str(value)
    # Excel/LibreOffice formula injection: не позволяем ячейке начинаться с = + - @ (и управляющих).
    if text and text[0] in _FORMULA_PREFIXES:
        text = "'" + text
    return text


def build_csv_bytes(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> bytes:
    """CSV с UTF-8 BOM (Excel корректно открывает кириллицу)."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quotechar='"', quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow([safe_csv_cell(h) for h in headers])
    for row in rows:
        writer.writerow([safe_csv_cell(cell) for cell in row])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def _safe_filename(filename: str) -> str:
    cleaned = _FILENAME_SAFE_RE.sub("_", filename.strip()) or "export.csv"
    if not cleaned.lower().endswith(".csv"):
        cleaned += ".csv"
    return cleaned[:120]


def csv_response(filename: str, headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> StreamingResponse:
    """StreamingResponse с BOM и Content-Disposition."""
    payload = build_csv_bytes(headers, rows)
    safe_name = _safe_filename(filename)
    return StreamingResponse(
        iter([payload]),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


__all__ = ["build_csv_bytes", "csv_response", "safe_csv_cell"]
