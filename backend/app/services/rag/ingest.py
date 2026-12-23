"""Идемпотентный ingestion RAG-корпуса: content/ → PostgreSQL + Qdrant.

Пайплайн:
1. читает ``rag_documents.json`` + ``rag_chunks.jsonl`` (``load_corpus``);
2. валидирует метаданные/URL allowlist/ссылочную целостность/sha256
   исходников (если доступны) — при ошибках НЕ пишет ничего;
3. (опционально) прогревает fastembed-модель;
4. считает эмбеддинги чанков (батчами);
5. upsert ``rag_documents``/``rag_chunks`` в PostgreSQL (по slug и
   (document_id, chunk_index); лишние чанки документа удаляются);
6. ``ensure_collection`` (cosine, размерность эмбеддера) + идемпотентный
   upsert точек Qdrant с детерминированным UUIDv5 (``slug:chunk_index``);
7. возвращает отчёт со счётчиками.

``--recreate`` удаляет и пересоздаёт коллекцию Qdrant (чистит устаревшие
точки). Без него старые точки, чьи чанки исчезли из контента, остаются —
после изменения состава корпуса запускайте с ``--recreate``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.services.rag.chunking import content_hash, point_id
from app.services.rag.config import RagSettings, get_rag_settings
from app.services.rag.embeddings import Embedder, get_embedder
from app.services.rag.store import QdrantStore, store_from_settings
from app.services.rag.validate import (
    ValidationReport,
    default_raw_dir,
    load_corpus,
    validate_corpus,
)

logger = logging.getLogger("app.rag.ingest")


class IngestError(RuntimeError):
    """Фатальная ошибка ingestion (см. report.errors)."""


@dataclass(slots=True)
class IngestReport:
    content_dir: str = ""
    dry_run: bool = False
    documents: int = 0
    chunks: int = 0
    embedding_dimension: int = 0
    embedding_provider: str = ""
    db_documents_upserted: int = 0
    db_chunks_upserted: int = 0
    db_chunks_deleted: int = 0
    qdrant_points_upserted: int = 0
    qdrant_collection: str = ""
    qdrant_recreated: bool = False
    qdrant_points_total: int | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    validation: ValidationReport | None = None
    skipped_db: bool = False
    skipped_qdrant: bool = False
    warmup_only: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        data = {
            "content_dir": self.content_dir,
            "dry_run": self.dry_run,
            "documents": self.documents,
            "chunks": self.chunks,
            "embedding_provider": self.embedding_provider,
            "embedding_dimension": self.embedding_dimension,
            "db_documents_upserted": self.db_documents_upserted,
            "db_chunks_upserted": self.db_chunks_upserted,
            "db_chunks_deleted": self.db_chunks_deleted,
            "qdrant_points_upserted": self.qdrant_points_upserted,
            "qdrant_collection": self.qdrant_collection,
            "qdrant_recreated": self.qdrant_recreated,
            "qdrant_points_total": self.qdrant_points_total,
            "skipped_db": self.skipped_db,
            "skipped_qdrant": self.skipped_qdrant,
            "warmup_only": self.warmup_only,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "ok": self.ok,
        }
        return data


def _doc_uuid(slug: str) -> uuid.UUID:
    """Тот же детерминированный UUID, что и seed backend-core."""
    try:
        from app.db.seed import rag_document_uuid

        return rag_document_uuid(slug)
    except Exception:  # pragma: no cover
        namespace = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")
        return uuid.uuid5(namespace, slug)


def _normalize_nullable(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    return value


async def _persist_db(
    session_factory: Callable[[], Any],
    documents: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    report: IngestReport,
) -> None:
    """Upsert rag_documents/rag_chunks. Одна транзакция; ошибка → rollback."""
    from app.models import RagChunk, RagDocument

    chunks_by_slug: dict[str, list[dict[str, Any]]] = {}
    for chunk in chunks:
        chunks_by_slug.setdefault(str(chunk["document_slug"]), []).append(chunk)

    session: AsyncSession
    async with session_factory() as session:
        try:
            for doc in documents:
                slug = str(doc["slug"])
                existing = (
                    await session.execute(
                        select(RagDocument)
                        .where(RagDocument.slug == slug)
                        .options(selectinload(RagDocument.chunks))
                    )
                ).scalar_one_or_none()
                fields = {
                    "document_title": str(doc["document_title"]).strip(),
                    "source": str(doc["source"]).strip(),
                    "source_url": str(doc["source_url"]).strip(),
                    "document_version": str(doc["document_version"]).strip(),
                    "publication_year": doc.get("publication_year"),
                    "exam_type": str(doc["exam_type"]).strip().lower(),
                    "subject_code": str(doc.get("subject_code") or "math").strip(),
                    "document_kind": str(doc["document_kind"]).strip(),
                    "license_note": _normalize_nullable(doc.get("license_note")),
                    "file_name": _normalize_nullable(doc.get("file_name")),
                    "sha256": (
                        str(doc["sha256"]).strip().lower()
                        if doc.get("sha256")
                        else None
                    ),
                }
                if existing is None:
                    existing = RagDocument(id=_doc_uuid(slug), slug=slug, **fields)
                    session.add(existing)
                    await session.flush()
                else:
                    for key, value in fields.items():
                        setattr(existing, key, value)
                report.db_documents_upserted += 1

                doc_chunks = chunks_by_slug.get(slug, [])
                existing_by_index = {c.chunk_index: c for c in (existing.chunks or [])}
                wanted_indexes: set[int] = set()
                for chunk in doc_chunks:
                    index = int(chunk["chunk_index"])
                    wanted_indexes.add(index)
                    text = str(chunk["text"])
                    topic = _normalize_nullable(chunk.get("topic"))
                    task_number = chunk.get("task_number")
                    digest = content_hash(text)
                    row = existing_by_index.get(index)
                    if row is None:
                        row = RagChunk(
                            document_id=existing.id,
                            chunk_index=index,
                            text=text,
                            topic=topic,
                            task_number=task_number,
                            content_hash=digest,
                        )
                        session.add(row)
                    else:
                        row.text = text
                        row.topic = topic
                        row.task_number = task_number
                        row.content_hash = digest
                    report.db_chunks_upserted += 1
                for index, row in existing_by_index.items():
                    if index not in wanted_indexes:
                        await session.delete(row)
                        report.db_chunks_deleted += 1
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def _payload_for(doc: dict[str, Any], chunk: dict[str, Any]) -> dict[str, Any]:
    exam_type = str(doc["exam_type"]).strip().lower()
    subject_code = str(doc.get("subject_code") or "math").strip()
    return {
        "source": str(doc["source"]).strip(),
        "source_url": str(doc["source_url"]).strip(),
        "document_title": str(doc["document_title"]).strip(),
        "subject": subject_code,
        "subject_code": subject_code,
        "exam_type": exam_type,
        "topic": _normalize_nullable(chunk.get("topic")),
        "task_number": chunk.get("task_number"),
        "document_version": str(doc["document_version"]).strip(),
        "publication_year": doc.get("publication_year"),
        "document_slug": str(doc["slug"]),
        "document_kind": str(doc["document_kind"]).strip(),
        "chunk_index": int(chunk["chunk_index"]),
        "text": str(chunk["text"]),
    }


async def _build_points(
    embedder: Embedder,
    documents: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    *,
    batch_size: int,
    on_batch: Callable[[int, int], None] | None = None,
) -> list[dict[str, Any]]:
    docs_by_slug = {str(d["slug"]): d for d in documents}
    points: list[dict[str, Any]] = []
    total = len(chunks)
    for start in range(0, total, max(1, batch_size)):
        batch = chunks[start : start + batch_size]
        texts = [str(c["text"]) for c in batch]
        vectors = await embedder.embed_documents(texts)
        if len(vectors) != len(batch):
            raise IngestError(
                f"Эмбеддер вернул {len(vectors)} векторов на {len(batch)} чанков."
            )
        for chunk, vector in zip(batch, vectors):
            doc = docs_by_slug.get(str(chunk["document_slug"]))
            if doc is None:
                raise IngestError(f"Чанк ссылается на неизвестный документ {chunk['document_slug']!r}.")
            points.append(
                {
                    "id": point_id(str(chunk["document_slug"]), int(chunk["chunk_index"])),
                    "vector": vector,
                    "payload": _payload_for(doc, chunk),
                }
            )
        if on_batch is not None:
            on_batch(min(total, start + len(batch)), total)
    return points


async def run_ingest(
    *,
    content_dir: str | Path | None = None,
    recreate: bool = False,
    dry_run: bool = False,
    skip_db: bool = False,
    skip_qdrant: bool = False,
    warmup_only: bool = False,
    raw_dir: str | Path | None = None,
    verify_sha: bool = True,
    strict_chunk_lengths: bool = False,
    session_factory: Callable[[], Any] | None = None,
    settings: RagSettings | None = None,
    embedder: Embedder | None = None,
    store: QdrantStore | None = None,
    log: Callable[[str], None] | None = None,
) -> IngestReport:
    """Выполнить ingestion. Не бросает при ошибках валидации/БД/Qdrant —
    возвращает отчёт с ``errors`` (CLI печатает и выходит с кодом 1)."""
    settings = settings or get_rag_settings()
    report = IngestReport(
        content_dir=str(content_dir or ""),
        dry_run=dry_run,
        skipped_db=skip_db,
        skipped_qdrant=skip_qdrant,
        warmup_only=warmup_only,
        embedding_provider=settings.embedding_provider,
        qdrant_collection=settings.collection,
    )
    emit = log or (lambda message: None)

    # ------------------------------------------------------------ warmup only
    if warmup_only:
        try:
            emb = embedder or get_embedder(settings)
            if hasattr(emb, "warmup"):
                dim = await emb.warmup()  # type: ignore[attr-defined]
            else:
                dim = len(await emb.embed_query("прогрев модели"))
            report.embedding_dimension = int(dim)
            emit(f"Модель эмбеддингов загружена: {settings.embedding_model} (dim={dim}).")
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"Не удалось прогреть эмбеддер: {type(exc).__name__}: {exc}")
        return report

    # ---------------------------------------------------------------- corpus
    if content_dir is None:
        try:
            from app.core.config import get_settings

            content_path = get_settings().content_path()
        except Exception:  # pragma: no cover
            content_path = Path(__file__).resolve().parents[3] / "content"
        content_dir = content_path
    content_dir = Path(content_dir).expanduser()
    report.content_dir = str(content_dir)
    try:
        documents, chunks = load_corpus(content_dir)
    except Exception as exc:  # noqa: BLE001
        report.errors.append(str(exc))
        return report
    report.documents = len(documents)
    report.chunks = len(chunks)

    if raw_dir is None and verify_sha:
        raw_dir = default_raw_dir()
    validation = validate_corpus(
        documents,
        chunks,
        raw_dir=raw_dir,
        content_dir=content_dir,
        verify_sha=verify_sha,
        strict_chunk_lengths=strict_chunk_lengths,
    )
    report.validation = validation
    report.warnings.extend(validation.warnings)
    report.errors.extend(validation.errors)
    if not validation.ok:
        return report
    if dry_run:
        emit(f"Dry-run: валидация пройдена ({validation.summary()}).")
        return report

    # ------------------------------------------------------------- embeddings
    emb = embedder
    if not skip_qdrant:
        try:
            emb = emb or get_embedder(settings)
            dim = int(emb.dimension)
            report.embedding_dimension = dim
            points = await _build_points(
                emb,
                documents,
                chunks,
                batch_size=settings.ingest_batch_size,
                on_batch=lambda done, total: emit(f"Эмбеддинги: {done}/{total}"),
            )
        except Exception as exc:  # noqa: BLE001
            report.errors.append(
                f"Ошибка эмбеддингов ({settings.embedding_provider}): {type(exc).__name__}: {exc}"
            )
            return report
    else:
        points = []

    # -------------------------------------------------------------------- DB
    if not skip_db:
        try:
            factory = session_factory
            if factory is None:
                from app.db.session import async_session_factory

                factory = async_session_factory
            await _persist_db(factory, documents, chunks, report)
            emit(
                f"PostgreSQL: documents={report.db_documents_upserted}, "
                f"chunks={report.db_chunks_upserted}, deleted={report.db_chunks_deleted}"
            )
        except Exception as exc:  # noqa: BLE001
            detail = str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__
            report.errors.append(
                f"Ошибка записи в PostgreSQL: {type(exc).__name__}: {detail}. "
                "Проверьте DATABASE_URL и применённые миграции (alembic upgrade head)."
            )
            return report

    # ----------------------------------------------------------------- Qdrant
    if not skip_qdrant:
        qdrant_store = store or store_from_settings(settings)
        try:
            info = await qdrant_store.ensure_collection(
                report.embedding_dimension, recreate=recreate
            )
            report.qdrant_recreated = bool(info.get("recreated"))
            written = 0
            batch_size = max(1, settings.ingest_batch_size)
            for start in range(0, len(points), batch_size):
                batch = points[start : start + batch_size]
                written += await qdrant_store.upsert(batch)
                emit(f"Qdrant: {min(len(points), start + len(batch))}/{len(points)}")
            report.qdrant_points_upserted = written
            try:
                report.qdrant_points_total = await qdrant_store.count()
            except Exception:  # noqa: BLE001
                report.qdrant_points_total = None
            emit(
                f"Qdrant: collection={settings.collection}, upserted={written}, "
                f"total={report.qdrant_points_total}, recreated={report.qdrant_recreated}"
            )
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"Ошибка Qdrant: {type(exc).__name__}: {exc}")
            return report
        finally:
            if store is None:
                try:
                    await qdrant_store.close()
                except Exception:  # noqa: BLE001
                    pass

    return report


def summary_lines(report: IngestReport) -> list[str]:
    lines = [
        f"content_dir: {report.content_dir or '—'}",
        f"documents: {report.documents}, chunks: {report.chunks}",
        f"embedding: {report.embedding_provider} dim={report.embedding_dimension}",
        f"db: documents={report.db_documents_upserted}, chunks={report.db_chunks_upserted}, "
        f"deleted={report.db_chunks_deleted}"
        + (" (skipped)" if report.skipped_db else ""),
        f"qdrant: collection={report.qdrant_collection}, points={report.qdrant_points_upserted}, "
        f"total={report.qdrant_points_total}, recreated={report.qdrant_recreated}"
        + (" (skipped)" if report.skipped_qdrant else ""),
        f"status: {'OK' if report.ok else 'FAILED'}",
    ]
    if report.warnings:
        lines.append(f"warnings ({len(report.warnings)}):")
        lines.extend(f"  - {w}" for w in report.warnings[:20])
    if report.errors:
        lines.append(f"errors ({len(report.errors)}):")
        lines.extend(f"  - {e}" for e in report.errors[:20])
    return lines


__all__ = [
    "IngestError",
    "IngestReport",
    "run_ingest",
    "summary_lines",
]
