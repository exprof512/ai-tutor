"""RAG-слой ЭкзамТьютор: эмбеддинги, Qdrant, валидация корпуса, citations."""

from app.services.rag.config import RagSettings, get_rag_settings
from app.services.rag.service import (
    RAGService,
    get_rag_service,
    reset_rag_service,
    set_rag_service,
)
from app.services.rag.types import RetrievedChunk

__all__ = [
    "RAGService",
    "RagSettings",
    "RetrievedChunk",
    "get_rag_service",
    "get_rag_settings",
    "reset_rag_service",
    "set_rag_service",
]
