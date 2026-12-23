"""Эмбеддинги RAG: fastembed (production) и hash (тесты/локальный E2E).

ВАЖНО про fastembed 0.10.0 (проверено 2026-12-23):
* ``intfloat/multilingual-e5-small`` НЕ поддерживается fastembed;
* поддерживаемая multilingual ONNX-модель по умолчанию —
  ``sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`` (384 dim,
  ~0.22 GB, русский поддерживается);
* ``hash`` — НЕ семантический эмбеддер: детерминированное feature hashing
  слов/символьных n-грамм. Только unit-тесты и локальный E2E без скачивания
  модели; в production не используется.

fastembed лениво загружает/скачивает модель при первом обращении. Скачивание
идёт в ``cache_dir`` (env ``EMBEDDING_CACHE_DIR``) или в кэш fastembed по
умолчанию.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from abc import ABC, abstractmethod
from typing import Any

from app.services.rag.config import (
    DEFAULT_EMBEDDING_MODEL,
    RagSettings,
    get_rag_settings,
)

logger = logging.getLogger("app.rag.embeddings")

# Размерности известных поддерживаемых fastembed-моделей.
FASTEMBED_MODEL_DIMS: dict[str, int] = {
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": 384,
    "sentence-transformers/paraphrase-multilingual-mpnet-base-v2": 768,
    "intfloat/multilingual-e5-large": 1024,
    "minishlab/potion-multilingual-128M": 256,
}
UNSUPPORTED_MODELS = {"intfloat/multilingual-e5-small"}

_TOKEN_RE = re.compile(r"[0-9a-zа-яё]+", re.IGNORECASE)


class RagEmbeddingError(RuntimeError):
    """Эмбеддер недоступен/модель не поддерживается."""


class Embedder(ABC):
    """Асинхронный интерфейс эмбеддера (документы и запросы)."""

    name: str = "abstract"
    model_name: str = ""

    @property
    @abstractmethod
    def dimension(self) -> int: ...

    @abstractmethod
    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    @abstractmethod
    async def embed_query(self, text: str) -> list[float]: ...


class HashEmbedder(Embedder):
    """Детерминированный НЕсемантический эмбеддер для тестов/локального E2E.

    Feature hashing: слова (вес 1.0) + символьные 3-граммы слов (вес 0.35),
    знак из хеша, L2-нормализация. Одинаковый текст → одинаковый вектор
    в любом процессе (blake2b, не встроенный hash()).
    """

    name = "hash"

    def __init__(self, dimension: int = 384) -> None:
        self._dim = max(8, int(dimension))
        self.model_name = f"hash-{self._dim}"

    @property
    def dimension(self) -> int:
        return self._dim

    def _features(self, text: str) -> list[tuple[str, float]]:
        normalized = str(text or "").lower().replace("ё", "е")
        tokens = _TOKEN_RE.findall(normalized)
        features: list[tuple[str, float]] = [(f"w:{tok}", 1.0) for tok in tokens]
        for tok in tokens:
            if len(tok) < 3:
                continue
            for i in range(len(tok) - 2):
                features.append((f"g:{tok[i:i+3]}", 0.35))
        return features

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self._dim
        for feature, weight in self._features(text):
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            index = value % self._dim
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vector[index] += sign * weight
        norm = sum(v * v for v in vector) ** 0.5
        if norm > 0:
            vector = [v / norm for v in vector]
        return vector

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)


class FastEmbedEmbedder(Embedder):
    """Production-эмбеддер на fastembed (ONNX, CPU, multilingual MiniLM)."""

    name = "fastembed"

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        *,
        cache_dir: str = "",
        model_path: str = "",
        batch_size: int = 32,
        fallback_dimension: int = 384,
    ) -> None:
        self.model_name = (model_name or DEFAULT_EMBEDDING_MODEL).strip()
        self._cache_dir = cache_dir or ""
        self._model_path = model_path or ""
        self._batch_size = max(1, int(batch_size))
        self._fallback_dimension = int(fallback_dimension)
        self._model: Any | None = None
        self._dimension: int | None = FASTEMBED_MODEL_DIMS.get(self.model_name)
        self._prefixes = "e5" in self.model_name.lower()
        self._load_lock = asyncio.Lock()

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            self._load_sync()
        return int(self._dimension or self._fallback_dimension)

    def _load_sync(self) -> Any:
        if self._model is not None:
            return self._model
        if self.model_name in UNSUPPORTED_MODELS:
            raise RagEmbeddingError(
                f"Модель {self.model_name} не поддерживается fastembed 0.10.0. "
                f"Используйте поддерживаемую multilingual-модель, например {DEFAULT_EMBEDDING_MODEL}."
            )
        try:
            # Windows: huggingface_hub делает symlink-probe (touch) в snapshot-
            # каталоге, что в ограниченных окружениях даёт PermissionError.
            # Отключаем symlink-кэш и Xet ДО импорта huggingface_hub/fastembed.
            # На Linux/Docker эти env безвредны.
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS", "1")
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            from fastembed import TextEmbedding

            supported = {m["model"] for m in TextEmbedding.list_supported_models()}
            if self.model_name not in supported:
                raise RagEmbeddingError(
                    f"Модель {self.model_name} не входит в список поддерживаемых fastembed. "
                    f"Доступные multilingual-модели: "
                    + ", ".join(sorted(k for k in FASTEMBED_MODEL_DIMS if k in supported))
                )
            kwargs: dict[str, Any] = {"model_name": self.model_name}
            if self._model_path:
                # Локальный каталог с файлами модели (без обращения к HF Hub).
                kwargs["specific_model_path"] = self._model_path
                logger.info(
                    "Загрузка fastembed-модели %s из локального каталога %s",
                    self.model_name,
                    self._model_path,
                )
            elif self._cache_dir:
                kwargs["cache_dir"] = self._cache_dir
                logger.info(
                    "Загрузка fastembed-модели %s (cache_dir=%s)",
                    self.model_name,
                    self._cache_dir,
                )
            else:
                logger.info("Загрузка fastembed-модели %s (кэш по умолчанию)", self.model_name)
            self._model = TextEmbedding(**kwargs)
            if self._dimension is None:
                probe = next(iter(self._model.embed(["dimension probe"])))
                self._dimension = int(len(probe))
        except RagEmbeddingError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RagEmbeddingError(
                f"Не удалось загрузить fastembed-модель {self.model_name}: {type(exc).__name__}: {exc}"
            ) from exc
        return self._model

    def _prepare(self, texts: list[str], *, kind: str) -> list[str]:
        prefix = ""
        if self._prefixes:
            prefix = "query: " if kind == "query" else "passage: "
        return [prefix + str(t or "") for t in texts]

    def _embed_sync(self, texts: list[str], *, kind: str) -> list[list[float]]:
        model = self._load_sync()
        prepared = self._prepare(texts, kind=kind)
        if not prepared:
            return []
        vectors = list(model.embed(prepared, batch_size=self._batch_size))
        return [[float(x) for x in vector] for vector in vectors]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        # Модель грузим/скачиваем в отдельном потоке, чтобы не блокировать loop.
        return await asyncio.to_thread(self._embed_sync, list(texts), kind="passage")

    async def embed_query(self, text: str) -> list[float]:
        vectors = await asyncio.to_thread(self._embed_sync, [text], kind="query")
        return vectors[0]

    async def warmup(self) -> int:
        """Загружает модель и возвращает её размерность (для --warmup-only)."""
        await asyncio.to_thread(self._load_sync)
        return self.dimension


def get_embedder(settings: RagSettings | None = None) -> Embedder:
    settings = settings or get_rag_settings()
    provider = (settings.embedding_provider or "").strip().lower()
    if provider == "hash":
        return HashEmbedder(settings.embedding_dimension)
    if provider == "fastembed":
        return FastEmbedEmbedder(
            settings.embedding_model,
            cache_dir=settings.embedding_cache_dir,
            model_path=settings.embedding_model_path,
            batch_size=settings.embedding_batch_size,
            fallback_dimension=settings.embedding_dimension,
        )
    raise RagEmbeddingError(
        f"Неизвестный EMBEDDING_PROVIDER={provider!r}; допустимо: fastembed | hash."
    )


__all__ = [
    "Embedder",
    "FASTEMBED_MODEL_DIMS",
    "FastEmbedEmbedder",
    "HashEmbedder",
    "RagEmbeddingError",
    "UNSUPPORTED_MODELS",
    "get_embedder",
]
