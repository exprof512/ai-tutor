"""Qdrant-адаптер: remote (QDRANT_URL) и embedded local (QDRANT_PATH).

Синхронный qdrant-client вызывается в ``asyncio.to_thread``; обращения
сериализуются lock-ом (локальный режим Qdrant не любит параллельные вызовы).
Фильтры: обязательные ``exam_type`` + ``subject_code``; опциональный ``topic``.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Callable, TypeVar

from app.services.rag.config import RagSettings, get_rag_settings
from app.services.rag.urls import safe_source_url

logger = logging.getLogger("app.rag.store")

T = TypeVar("T")


class RagStoreError(RuntimeError):
    """Ошибка Qdrant-хранилища (недоступен/несовместимая коллекция)."""


class QdrantStore:
    """Обёртка над QdrantClient для коллекции RAG-чанков."""

    def __init__(
        self,
        *,
        url: str = "",
        path: str = "",
        api_key: str = "",
        collection: str = "exam_tutor_knowledge",
        timeout_seconds: float = 10.0,
    ) -> None:
        self.url = (url or "").strip()
        self.path = (path or "").strip()
        self.api_key = (api_key or "").strip()
        self.collection = (collection or "exam_tutor_knowledge").strip()
        self.timeout_seconds = float(timeout_seconds)
        self._client: Any | None = None
        self._io_lock = asyncio.Lock()

    # ------------------------------------------------------------------- client
    @property
    def is_remote(self) -> bool:
        return bool(self.url)

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from qdrant_client import QdrantClient
        except Exception as exc:  # pragma: no cover
            raise RagStoreError(f"qdrant-client не установлен: {exc}") from exc
        try:
            if self.is_remote:
                self._client = QdrantClient(
                    url=self.url,
                    api_key=self.api_key or None,
                    timeout=self.timeout_seconds,
                )
            else:
                location = self.path or ".qdrant_local"
                if location == ":memory:":
                    self._client = QdrantClient(":memory:")
                else:
                    Path(location).expanduser().mkdir(parents=True, exist_ok=True)
                    self._client = QdrantClient(path=str(Path(location).expanduser()))
        except Exception as exc:  # noqa: BLE001
            raise RagStoreError(f"Не удалось инициализировать Qdrant: {type(exc).__name__}") from exc
        return self._client

    async def _call(self, fn: Callable[[Any], T]) -> T:
        async with self._io_lock:
            def runner() -> T:
                return fn(self._get_client())

            return await asyncio.to_thread(runner)

    async def close(self) -> None:
        async with self._io_lock:
            client, self._client = self._client, None
            if client is not None:
                try:
                    await asyncio.to_thread(client.close)
                except Exception:  # noqa: BLE001
                    pass

    # ------------------------------------------------------------------ schema
    async def ensure_collection(
        self, dimension: int, *, recreate: bool = False
    ) -> dict[str, Any]:
        """Создаёт коллекцию (cosine, размер = dimension) или проверяет её.

        При несовпадении размерности/метрики:
        * ``recreate=True`` → удаляет и создаёт заново;
        * иначе → ``RagStoreError`` (запустите ingest с ``--recreate``).
        """
        dimension = int(dimension)
        if dimension <= 0:
            raise RagStoreError("Некорректная размерность эмбеддингов.")

        def op(client: Any) -> dict[str, Any]:
            from qdrant_client.http import models as qm

            exists = False
            try:
                exists = bool(client.collection_exists(self.collection))
            except Exception:  # noqa: BLE001 - старые версии/edge
                try:
                    client.get_collection(self.collection)
                    exists = True
                except Exception:
                    exists = False
            recreated = False
            if exists and not recreate:
                info = client.get_collection(self.collection)
                vectors = getattr(getattr(info, "config", None), "params", None)
                vectors = getattr(vectors, "vectors", None)
                size = getattr(vectors, "size", None)
                distance = getattr(vectors, "distance", None)
                if isinstance(vectors, dict):
                    first = next(iter(vectors.values()), None)
                    size = getattr(first, "size", None)
                    distance = getattr(first, "distance", None)
                distance_name = str(getattr(distance, "value", distance) or "").lower()
                if int(size or 0) != dimension or (distance_name and "cosine" not in distance_name):
                    raise RagStoreError(
                        f"Коллекция {self.collection!r} существует с несовместимой конфигурацией "
                        f"(size={size}, distance={distance}); пересоздайте её: ingest --recreate."
                    )
            if exists and recreate:
                client.delete_collection(self.collection)
                exists = False
                recreated = True
            if not exists:
                client.create_collection(
                    collection_name=self.collection,
                    vectors_config=qm.VectorParams(
                        size=dimension, distance=qm.Distance.COSINE
                    ),
                )
                recreated = True
            # Payload-индексы ускоряют фильтры в серверном Qdrant; в local mode
            # они не работают (предупреждение qdrant-client) — пропускаем.
            if self.is_remote:
                for field in ("exam_type", "subject_code", "topic", "document_slug"):
                    try:
                        client.create_payload_index(
                            collection_name=self.collection,
                            field_name=field,
                            field_schema=qm.PayloadSchemaType.KEYWORD,
                        )
                    except Exception:  # noqa: BLE001
                        pass
            return {
                "collection": self.collection,
                "dimension": dimension,
                "recreated": recreated,
                "created": recreated,
            }

        try:
            return await self._call(op)
        except RagStoreError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RagStoreError(
                f"Qdrant: не удалось подготовить коллекцию: {type(exc).__name__}: {exc}"
            ) from exc

    # ------------------------------------------------------------------ upsert
    async def upsert(self, points: list[dict[str, Any]]) -> int:
        """Идемпотентный upsert точек ``{id, vector, payload}``."""
        if not points:
            return 0

        def op(client: Any) -> int:
            from qdrant_client.http import models as qm

            structs = [
                qm.PointStruct(
                    id=str(p["id"]),
                    vector=[float(x) for x in p["vector"]],
                    payload=dict(p.get("payload") or {}),
                )
                for p in points
            ]
            client.upsert(
                collection_name=self.collection, points=structs, wait=True
            )
            return len(structs)

        try:
            return await self._call(op)
        except Exception as exc:  # noqa: BLE001
            raise RagStoreError(
                f"Qdrant: ошибка upsert: {type(exc).__name__}: {exc}"
            ) from exc

    # ------------------------------------------------------------------ search
    async def search(
        self,
        vector: list[float],
        *,
        exam_type: str,
        subject_code: str,
        topic: str | None = None,
        limit: int = 4,
        score_threshold: float = 0.35,
    ) -> list[tuple[str, float, dict[str, Any]]]:
        """Векторный поиск с жёсткими фильтрами exam_type+subject_code (+topic)."""

        def op(client: Any) -> list[tuple[str, float, dict[str, Any]]]:
            from qdrant_client.http import models as qm

            # Коллекции ещё нет (ingest не запускался) — это не ошибка поиска.
            try:
                if not client.collection_exists(self.collection):
                    return []
            except Exception:  # noqa: BLE001 - старые версии/edge
                pass
            must = [
                qm.FieldCondition(
                    key="exam_type", match=qm.MatchValue(value=str(exam_type))
                ),
                qm.FieldCondition(
                    key="subject_code", match=qm.MatchValue(value=str(subject_code))
                ),
            ]
            if topic:
                must.append(
                    qm.FieldCondition(key="topic", match=qm.MatchValue(value=str(topic)))
                )
            flt = qm.Filter(must=must)
            points: list[Any] = []
            if hasattr(client, "query_points"):
                response = client.query_points(
                    collection_name=self.collection,
                    query=[float(x) for x in vector],
                    query_filter=flt,
                    limit=int(limit),
                    score_threshold=float(score_threshold),
                    with_payload=True,
                    with_vectors=False,
                )
                points = list(getattr(response, "points", None) or [])
            else:  # pragma: no cover - старые qdrant-client
                points = list(
                    client.search(
                        collection_name=self.collection,
                        query_vector=[float(x) for x in vector],
                        query_filter=flt,
                        limit=int(limit),
                        score_threshold=float(score_threshold),
                        with_payload=True,
                        with_vectors=False,
                    )
                )
            result: list[tuple[str, float, dict[str, Any]]] = []
            for point in points:
                payload = getattr(point, "payload", None) or {}
                # Defense in depth: an untrusted Qdrant payload must never leak
                # a non-allowlisted URL into API responses or LLM prompts.
                if safe_source_url(payload.get("source_url")) is None:
                    logger.warning(
                        "RAG: пропущен чанк с недопустимым source_url (id=%s)",
                        getattr(point, "id", "?"),
                    )
                    continue
                result.append(
                    (str(getattr(point, "id", "")), float(getattr(point, "score", 0.0)), dict(payload))
                )
            return result

        return await self._call(op)

    # ------------------------------------------------------------------- misc
    async def count(self) -> int:
        def op(client: Any) -> int:
            result = client.count(collection_name=self.collection, exact=True)
            return int(getattr(result, "count", 0) or 0)

        return await self._call(op)

    async def health(self) -> bool | None:
        """True — Qdrant отвечает; False — недоступен; None — не настроен."""
        if not self.is_remote and not self.path:
            return None

        def op(client: Any) -> bool:
            client.get_collections()
            return True

        try:
            return await self._call(op)
        except Exception:  # noqa: BLE001
            return False


def store_from_settings(settings: RagSettings | None = None) -> QdrantStore:
    settings = settings or get_rag_settings()
    return QdrantStore(
        url=settings.qdrant_url,
        path=settings.qdrant_path,
        api_key=settings.qdrant_api_key,
        collection=settings.collection,
    )


__all__ = ["QdrantStore", "RagStoreError", "store_from_settings"]
