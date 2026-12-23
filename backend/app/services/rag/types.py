"""Типы RAG-слоя."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class RetrievedChunk:
    id: str
    score: float
    text: str
    document_title: str
    source: str
    source_url: str
    exam_type: str
    subject_code: str
    topic: str | None
    task_number: int | None
    document_version: str
    publication_year: int | None
    document_slug: str
    chunk_index: int
    document_kind: str
    topic_match: bool = False

    def payload(self) -> dict[str, Any]:
        return {
            "document_title": self.document_title,
            "source": self.source,
            "source_url": self.source_url,
            "exam_type": self.exam_type,
            "subject_code": self.subject_code,
            "topic": self.topic,
            "task_number": self.task_number,
            "document_version": self.document_version,
            "publication_year": self.publication_year,
            "document_slug": self.document_slug,
            "chunk_index": self.chunk_index,
            "document_kind": self.document_kind,
            "text": self.text,
        }


__all__ = ["RetrievedChunk"]
