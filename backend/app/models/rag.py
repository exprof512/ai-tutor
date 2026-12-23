"""RAG-документы и чанки (метаданные; эмбеддинги хранит Qdrant / ai-rag)."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base, TimestampMixin


class RagDocument(Base, TimestampMixin):
    __tablename__ = "rag_documents"
    __table_args__ = (
        CheckConstraint("exam_type IN ('oge', 'ege')", name="exam_type_valid"),
        CheckConstraint(
            "document_kind IN ('official_demo', 'official_specification', 'official_codifier', "
            "'official_criteria', 'methodical_recommendation')",
            name="document_kind_valid",
        ),
        Index("ix_rag_documents_exam", "exam_type", "subject_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    document_title: Mapped[str] = mapped_column(String(500), nullable=False)
    source: Mapped[str] = mapped_column(String(255), nullable=False)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    document_version: Mapped[str] = mapped_column(String(100), nullable=False)
    publication_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    exam_type: Mapped[str] = mapped_column(String(8), nullable=False)
    subject_code: Mapped[str] = mapped_column(String(32), nullable=False, default="math")
    document_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    license_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    file_name: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    chunks: Mapped[list["RagChunk"]] = relationship(
        back_populates="document",
        order_by="RagChunk.chunk_index",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class RagChunk(Base, TimestampMixin):
    __tablename__ = "rag_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_rag_chunks_document_chunk"),
        CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        Index("ix_rag_chunks_document_id", "document_id"),
        Index("ix_rag_chunks_topic", "topic"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("rag_documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    task_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    content_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    document: Mapped["RagDocument"] = relationship(back_populates="chunks")


__all__ = ["RagChunk", "RagDocument"]
