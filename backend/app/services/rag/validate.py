"""Валидация корпуса RAG (``rag_documents.json`` + ``rag_chunks.jsonl``).

Проверяем:
* обязательные поля документов/чанков, уникальность slug и (document_slug, chunk_index);
* allowlist URL источников (https + официальные домены);
* ``sha256`` исходников, если файлы доступны (raw_dir) — mismatch это ошибка;
* ссылочную целостность чанков и документов;
* длины чанков (300–1200 по CONTENT.md — warning либо error при strict).

Ingest НЕ запускается при ошибках; warnings печатаются.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from app.services.rag.config import ALLOWED_SOURCE_DOMAINS, BACKEND_DIR
from app.services.rag.urls import is_allowed_source_url

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_EXAM_TYPES = {"oge", "ege"}
_DOCUMENT_KINDS = {
    "official_demo",
    "official_specification",
    "official_codifier",
    "official_criteria",
    "methodical_recommendation",
}


class CorpusLoadError(RuntimeError):
    """Не удалось прочитать файлы корпуса."""


@dataclass(slots=True)
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    documents_count: int = 0
    chunks_count: int = 0
    raw_sha_checked: int = 0
    raw_sha_missing: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        return (
            f"documents={self.documents_count}, chunks={self.chunks_count}, "
            f"errors={len(self.errors)}, warnings={len(self.warnings)}, "
            f"sha_checked={self.raw_sha_checked}, sha_missing={self.raw_sha_missing}"
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_corpus(content_dir: str | Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Читает ``rag_documents.json`` и ``rag_chunks.jsonl`` из каталога контента."""
    base = Path(content_dir).expanduser()
    docs_path = base / "rag_documents.json"
    chunks_path = base / "rag_chunks.jsonl"
    if not docs_path.is_file():
        raise CorpusLoadError(f"Не найден файл {docs_path}")
    if not chunks_path.is_file():
        raise CorpusLoadError(f"Не найден файл {chunks_path}")
    try:
        documents = json.loads(docs_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CorpusLoadError(f"Не удалось прочитать {docs_path}: {exc}") from exc
    if not isinstance(documents, list):
        raise CorpusLoadError("rag_documents.json должен содержать массив объектов.")
    chunks: list[dict[str, Any]] = []
    try:
        with chunks_path.open("r", encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                if not isinstance(item, dict):
                    raise CorpusLoadError(
                        f"rag_chunks.jsonl:{line_no}: ожидается JSON-объект."
                    )
                item["_line"] = line_no
                chunks.append(item)
    except CorpusLoadError:
        raise
    except (OSError, ValueError) as exc:
        raise CorpusLoadError(f"Не удалось прочитать {chunks_path}: {exc}") from exc
    return documents, chunks


def _find_raw_file(raw_dir: Path | None, file_name: str) -> Path | None:
    if not raw_dir or not file_name:
        return None
    direct = raw_dir / file_name
    if direct.is_file():
        return direct
    try:
        for candidate in raw_dir.rglob(Path(file_name).name):
            if candidate.is_file():
                return candidate
    except OSError:
        return None
    return None


def validate_corpus(
    documents: Iterable[dict[str, Any]],
    chunks: Iterable[dict[str, Any]],
    *,
    raw_dir: str | Path | None = None,
    content_dir: str | Path | None = None,
    verify_sha: bool = True,
    strict_chunk_lengths: bool = False,
    allowed_domains: tuple[str, ...] = ALLOWED_SOURCE_DOMAINS,
) -> ValidationReport:
    docs = list(documents)
    items = list(chunks)
    report = ValidationReport(documents_count=len(docs), chunks_count=len(items))
    errors, warnings = report.errors, report.warnings

    if not docs:
        errors.append("rag_documents.json пуст: нет ни одного документа.")
    if not items:
        errors.append("rag_chunks.jsonl пуст: нет ни одного чанка.")

    slugs: set[str] = set()
    for idx, doc in enumerate(docs):
        prefix = f"documents[{idx}]"
        if not isinstance(doc, dict):
            errors.append(f"{prefix}: ожидается объект.")
            continue
        slug = str(doc.get("slug") or "").strip()
        label = f"{prefix}({slug or '?'})"
        if not slug:
            errors.append(f"{label}: пустой slug.")
        elif not _SLUG_RE.match(slug):
            errors.append(f"{label}: slug не соответствует ^[a-z0-9]+(?:-[a-z0-9]+)*$.")
        elif slug in slugs:
            errors.append(f"{label}: дублирующийся slug.")
        slugs.add(slug)
        for field_name in (
            "document_title",
            "source",
            "source_url",
            "document_version",
            "exam_type",
            "subject_code",
            "document_kind",
        ):
            if not str(doc.get(field_name) or "").strip():
                errors.append(f"{label}: отсутствует обязательное поле {field_name}.")
        url = str(doc.get("source_url") or "").strip()
        if url and not is_allowed_source_url(url, allowed_domains=allowed_domains):
            errors.append(
                f"{label}: source_url не проходит allowlist официальных https-доменов: {url!r}"
            )
        exam_type = str(doc.get("exam_type") or "").strip().lower()
        if exam_type and exam_type not in _EXAM_TYPES:
            errors.append(f"{label}: exam_type должен быть oge|ege, получено {exam_type!r}.")
        kind = str(doc.get("document_kind") or "").strip()
        if kind and kind not in _DOCUMENT_KINDS:
            errors.append(f"{label}: недопустимый document_kind {kind!r}.")
        year = doc.get("publication_year")
        if not isinstance(year, int) or not (2000 <= year <= 2100):
            errors.append(f"{label}: publication_year должен быть целым 2000..2100.")
        sha = doc.get("sha256")
        if sha is not None:
            sha = str(sha).strip().lower()
            if not _SHA_RE.match(sha):
                errors.append(f"{label}: sha256 должен быть 64 hex-символа.")
        if verify_sha:
            raw_path = _find_raw_file(
                Path(raw_dir).expanduser() if raw_dir else None,
                str(doc.get("file_name") or ""),
            )
            if raw_path is not None and sha and _SHA_RE.match(sha):
                try:
                    actual = _sha256_file(raw_path)
                except OSError as exc:
                    warnings.append(f"{label}: не удалось прочитать {raw_path.name}: {exc}")
                else:
                    report.raw_sha_checked += 1
                    if actual != sha:
                        errors.append(
                            f"{label}: sha256 исходника {raw_path.name} не совпадает "
                            f"(ожидалось {sha[:12]}…, получено {actual[:12]}…)."
                        )
            else:
                report.raw_sha_missing += 1

    seen_chunks: set[tuple[str, int]] = set()
    counts_by_slug: dict[str, int] = {}
    for idx, chunk in enumerate(items):
        if not isinstance(chunk, dict):
            errors.append(f"chunks[{idx}]: ожидается объект.")
            continue
        line = chunk.get("_line")
        prefix = f"chunks[{idx}]" + (f"(line {line})" if line else "")
        slug = str(chunk.get("document_slug") or "").strip()
        if not slug:
            errors.append(f"{prefix}: пустой document_slug.")
        elif slug not in slugs:
            errors.append(f"{prefix}: document_slug {slug!r} отсутствует в rag_documents.json.")
        raw_index = chunk.get("chunk_index")
        if isinstance(raw_index, bool) or not isinstance(raw_index, int) or raw_index < 0:
            errors.append(f"{prefix}: chunk_index должен быть целым >= 0.")
            chunk_index = -1
        else:
            chunk_index = raw_index
        key = (slug, chunk_index)
        if chunk_index >= 0 and key in seen_chunks:
            errors.append(f"{prefix}: дублирующийся (document_slug, chunk_index) = {key}.")
        if chunk_index >= 0:
            seen_chunks.add(key)
            counts_by_slug[slug] = counts_by_slug.get(slug, 0) + 1
        text = chunk.get("text")
        if not isinstance(text, str) or not text.strip():
            errors.append(f"{prefix}: пустой text.")
            continue
        length = len(text)
        if length < 300 or length > 1200:
            message = (
                f"{prefix}: длина чанка {length} вне рекомендуемого диапазона 300–1200 "
                "(CONTENT.md)."
            )
            if strict_chunk_lengths:
                errors.append(message)
            else:
                warnings.append(message)
        if length > 8000:
            errors.append(f"{prefix}: чанк слишком длинный ({length} > 8000).")
        topic = chunk.get("topic")
        if topic is not None and not isinstance(topic, str):
            errors.append(f"{prefix}: topic должен быть строкой или null.")
        task_number = chunk.get("task_number")
        if task_number is not None and (
            isinstance(task_number, bool) or not isinstance(task_number, int)
        ):
            errors.append(f"{prefix}: task_number должен быть целым или null.")

    for slug in sorted(slugs):
        count = counts_by_slug.get(slug, 0)
        if count == 0:
            errors.append(f"Документ {slug}: нет ни одного чанка.")
        elif count < 3:
            warnings.append(f"Документ {slug}: всего {count} чанк(ов) (рекомендуется >= 3).")
    if 0 < len(items) < 30:
        warnings.append(f"Всего {len(items)} чанков (рекомендуется 30–60 по CONTENT.md).")

    # Дополнительно: sha256 из rag_manifest.json, если он есть рядом.
    if content_dir:
        manifest_path = Path(content_dir) / "rag_manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                archive_urls = {
                    str(a.get("url"))
                    for a in (manifest.get("archives") or [])
                    if isinstance(a, dict)
                }
                for doc in docs:
                    if not isinstance(doc, dict):
                        continue
                    url = str(doc.get("source_url") or "")
                    if archive_urls and url and url not in archive_urls:
                        warnings.append(
                            f"Документ {doc.get('slug')}: source_url отсутствует в rag_manifest.archives."
                        )
            except (OSError, ValueError) as exc:
                warnings.append(f"rag_manifest.json не прочитан: {exc}")
    return report


def default_raw_dir() -> Path | None:
    """Автоопределение каталога исходников ФИПИ (вне репозитория)."""
    import os

    candidates = []
    env_dir = os.environ.get("FIPI_RAW_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    # Реальный путь вне репозитория: D:\Github\exam-tutor-data\fipi_raw.
    candidates.append(BACKEND_DIR.parent.parent / "exam-tutor-data" / "fipi_raw")
    candidates.append(BACKEND_DIR.parent / "exam-tutor-data" / "fipi_raw")
    candidates.append(BACKEND_DIR / "content" / "fipi_raw")
    for path in candidates:
        try:
            if path.is_dir():
                return path
        except OSError:
            continue
    return None


__all__ = [
    "CorpusLoadError",
    "ValidationReport",
    "default_raw_dir",
    "load_corpus",
    "validate_corpus",
]
