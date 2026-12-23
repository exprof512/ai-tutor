"""Pydantic-схемы RAG-маршрутов (docs/API.md §8). Владелец — ai-rag."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class RagSearchItem(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    text: str
    document_title: str
    source: str
    source_url: str
    exam_type: Literal["oge", "ege"]
    topic: str | None = None
    task_number: int | None = None
    document_version: str
    publication_year: int | None = None


class RagSearchResponse(BaseModel):
    query: str
    items: list[RagSearchItem] = Field(default_factory=list)


__all__ = ["RagSearchItem", "RagSearchResponse"]
