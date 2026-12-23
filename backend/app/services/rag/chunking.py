"""Нормализация и чанкинг текста (утилита для контента/ingest-проверок).

В MVP готовые чанки приходят из ``backend/content/rag_chunks.jsonl``
(контент-команда), но ingestion валидирует их, а этот модуль даёт
детерминированный sentence-aware чанкер для сырых текстов/тестов.
"""

from __future__ import annotations

import hashlib
import re

from app.services.rag.sanitize import normalize_rag_text

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…;:])\s+")
_WORD_RE = re.compile(r"\S+")


def chunk_text(
    text: str,
    *,
    max_chars: int = 1200,
    min_chars: int = 250,
) -> list[str]:
    """Режет нормализованный текст на самодостаточные чанки.

    * сохраняет границы абзацев/предложений, пока чанк помещается в ``max_chars``;
    * слишком длинное предложение режется по словам;
    * хвост короче ``min_chars`` приклеивается к предыдущему чанку, если это
      не превышает ``max_chars`` (иначе остаётся отдельным).
    """
    max_chars = max(80, int(max_chars))
    min_chars = max(0, min(int(min_chars), max_chars))
    clean = normalize_rag_text(text)
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]

    # 1) Абзацы → предложения → слова (атомарные единицы).
    units: list[str] = []
    for paragraph in re.split(r"\n\s*\n", clean):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(paragraph) if s.strip()]
        for sentence in sentences:
            if len(sentence) <= max_chars:
                units.append(sentence)
                continue
            words = _WORD_RE.findall(sentence)
            current = ""
            for word in words:
                candidate = f"{current} {word}".strip()
                if len(candidate) <= max_chars:
                    current = candidate
                else:
                    if current:
                        units.append(current)
                    current = word[:max_chars]
            if current:
                units.append(current)

    # 2) Собираем чанки из единиц.
    chunks: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current} {unit}".strip() if current else unit
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = unit
    if current:
        chunks.append(current)

    # 3) Сливаем слишком короткие чанки с соседями, если помещаются.
    merged: list[str] = []
    for chunk in chunks:
        if merged and len(chunk) < min_chars:
            candidate = f"{merged[-1]} {chunk}"
            if len(candidate) <= max_chars:
                merged[-1] = candidate
                continue
        merged.append(chunk)
    return [c for c in merged if c.strip()]


def chunk_document(
    text: str,
    *,
    document_slug: str,
    topic: str | None = None,
    max_chars: int = 1200,
    min_chars: int = 250,
) -> list[dict[str, object]]:
    """Возвращает список чанков в формате ``rag_chunks.jsonl``."""
    chunks = chunk_text(text, max_chars=max_chars, min_chars=min_chars)
    return [
        {
            "document_slug": document_slug,
            "chunk_index": index,
            "text": chunk,
            "topic": topic,
            "task_number": None,
        }
        for index, chunk in enumerate(chunks)
    ]


def content_hash(text: str) -> str:
    """Стабильный sha256 нормализованного текста чанка."""
    return hashlib.sha256(normalize_rag_text(text).encode("utf-8")).hexdigest()


def point_id(document_slug: str, chunk_index: int) -> str:
    """Детерминированный UUIDv5 для Qdrant point (идемпотентный upsert)."""
    import uuid

    namespace = uuid.UUID("e1a7a4c2-5b6f-5e4e-9c3b-2f6f7a8b9c0d")
    return str(uuid.uuid5(namespace, f"{document_slug}:{int(chunk_index)}"))


__all__ = ["chunk_document", "chunk_text", "content_hash", "point_id"]
