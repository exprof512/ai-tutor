"""RAGService: поиск по Qdrant, фильтры, citations, безопасный контекст."""

from __future__ import annotations

import logging
from typing import Any

from app.services.rag.config import RagSettings, get_rag_settings
from app.services.rag.embeddings import Embedder, get_embedder
from app.services.rag.sanitize import (
    build_rag_context,
    make_search_item,
    normalize_rag_text,
    sources_from_chunks,
)
from app.services.rag.store import QdrantStore, store_from_settings
from app.services.rag.types import RetrievedChunk
from app.services.rag.urls import safe_source_url

logger = logging.getLogger("app.rag.service")

MAX_QUERY_CHARS = 1500


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class RAGService:
    """Поиск релевантных чанков + формирование sources/контекста.

    * фильтры: ``exam_type`` + ``subject_code`` обязательны, ``topic`` —
      приоритетный (сначала чанки темы, затем добор общих чанков без
      topic-фильтра);
    * чанки с URL вне allowlist отбрасываются (в sources не попадут);
    * недоступность Qdrant/эмбеддера не роняет тьютора: warning + ``[]``.
    """

    def __init__(
        self,
        settings: RagSettings | None = None,
        *,
        embedder: Embedder | None = None,
        store: QdrantStore | None = None,
    ) -> None:
        self.settings = settings or get_rag_settings()
        self._embedder = embedder
        self._store = store

    @property
    def _embedder_obj(self) -> Embedder:
        if self._embedder is None:
            self._embedder = get_embedder(self.settings)
        return self._embedder

    @property
    def _store_obj(self) -> QdrantStore:
        if self._store is None:
            self._store = store_from_settings(self.settings)
        return self._store

    # ------------------------------------------------------------------ mapping
    @staticmethod
    def _to_chunk(
        point_id: str, score: float, payload: dict[str, Any], *, topic: str | None
    ) -> RetrievedChunk | None:
        url = safe_source_url(payload.get("source_url"))
        if not url:
            return None
        text = normalize_rag_text(payload.get("text"))
        if not text:
            return None
        chunk_topic = payload.get("topic")
        if chunk_topic is not None:
            chunk_topic = str(chunk_topic).strip() or None
        return RetrievedChunk(
            id=str(point_id),
            score=float(score),
            text=text,
            document_title=str(payload.get("document_title") or "").strip(),
            source=str(payload.get("source") or "").strip(),
            source_url=url,
            exam_type=str(payload.get("exam_type") or "").strip(),
            subject_code=str(payload.get("subject_code") or "").strip(),
            topic=chunk_topic,
            task_number=_as_int(payload.get("task_number")),
            document_version=str(payload.get("document_version") or "").strip(),
            publication_year=_as_int(payload.get("publication_year")),
            document_slug=str(payload.get("document_slug") or "").strip(),
            chunk_index=_as_int(payload.get("chunk_index")) or 0,
            document_kind=str(payload.get("document_kind") or "").strip(),
            topic_match=bool(topic and chunk_topic == topic),
        )

    # ------------------------------------------------------------------- search
    async def search(
        self,
        query: str,
        *,
        exam_type: str | None = None,
        subject_code: str | None = None,
        topic: str | None = None,
        limit: int | None = None,
        score_threshold: float | None = None,
    ) -> list[RetrievedChunk]:
        """Векторный поиск с фильтрами. Никогда не бросает (graceful [])."""
        q = str(query or "").strip()
        if not q:
            return []
        q = q[:MAX_QUERY_CHARS]
        exam_type = (exam_type or "").strip().lower()
        subject_code = (subject_code or "").strip().lower()
        topic = (topic or "").strip() or None
        if not exam_type or not subject_code:
            return []
        limit = int(limit if limit is not None else self.settings.rag_top_k)
        limit = max(1, min(limit, 20))
        threshold = float(
            self.settings.score_threshold if score_threshold is None else score_threshold
        )

        try:
            vector = await self._embedder_obj.embed_query(q)
        except Exception as exc:  # noqa: BLE001 - graceful degradation
            logger.warning(
                "RAG: эмбеддер недоступен (%s); поиск пропущен", type(exc).__name__
            )
            return []
        if not vector:
            return []

        store = self._store_obj
        results: list[RetrievedChunk] = []
        seen: set[str] = set()

        async def _run(
            topic_filter: str | None,
            take: int,
            threshold_override: float | None = None,
        ) -> list[tuple[str, float, dict[str, Any]]]:
            return await store.search(
                vector,
                exam_type=exam_type,
                subject_code=subject_code,
                topic=topic_filter,
                limit=take,
                score_threshold=threshold if threshold_override is None else threshold_override,
            )

        if topic:
            try:
                rows = await _run(topic, limit)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "RAG: Qdrant недоступен (%s); поиск пропущен", type(exc).__name__
                )
                return []
            for point_id, score, payload in rows:
                if point_id in seen:
                    continue
                chunk = self._to_chunk(point_id, score, payload, topic=topic)
                if chunk is None:
                    continue
                seen.add(point_id)
                results.append(chunk)
                if len(results) >= limit:
                    break

        if len(results) < limit:
            # Добор общих/других чанков без topic-фильтра (но с обязательными
            # exam_type + subject_code): тематические идут первыми.
            try:
                # Добор общих чанков (структура экзамена, критерии) — это
                # вспомогательный контекст, а не ответ на узкий запрос. Для
                # него допустим более мягкий порог, иначе общие фрагменты с
                # небольшой семантической близостью никогда не попадут в
                # top-k при высоком основном пороге.
                rows = await _run(
                    None,
                    max(limit, 4) * 2,
                    threshold_override=min(threshold, 0.03),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "RAG: добор без topic-фильтра не удался (%s)", type(exc).__name__
                )
                rows = []
            for point_id, score, payload in rows:
                if point_id in seen:
                    continue
                chunk = self._to_chunk(point_id, score, payload, topic=topic)
                if chunk is None:
                    continue
                seen.add(point_id)
                results.append(chunk)
                if len(results) >= limit:
                    break
        return results[:limit]

    # ----------------------------------------------------------- presentation
    def build_context(self, chunks: list[RetrievedChunk], *, max_chars: int | None = None) -> str:
        """Безопасный RAG-блок для промпта (недоверенные данные в разделителях)."""
        return build_rag_context(
            chunks,
            max_chars=int(max_chars if max_chars is not None else self.settings.max_context_chars),
        )

    def sources(self, chunks: list[RetrievedChunk], *, limit: int = 8) -> list[dict[str, str]]:
        """``TutorMessageOut.sources``: только проверенные URL из метаданных."""
        return sources_from_chunks(chunks, limit=limit)

    def search_items(self, chunks: list[RetrievedChunk]) -> list[dict[str, Any]]:
        """``GET /rag/search`` items."""
        return [make_search_item(chunk) for chunk in chunks]


# --------------------------------------------------------------------- singleton
_rag_service: RAGService | None = None


def get_rag_service() -> RAGService:
    """FastAPI dependency (ленивая инициализация Qdrant/эмбеддера)."""
    global _rag_service
    if _rag_service is None:
        _rag_service = RAGService()
    return _rag_service


def set_rag_service(service: RAGService | None) -> None:
    global _rag_service
    _rag_service = service


def reset_rag_service() -> None:
    global _rag_service
    _rag_service = None


__all__ = [
    "RAGService",
    "get_rag_service",
    "reset_rag_service",
    "set_rag_service",
]
